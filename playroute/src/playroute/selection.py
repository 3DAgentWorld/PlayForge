"""Redundancy suppression, centered dynamic stopping, and chronological frame delivery."""
from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .config import PlayRouteConfig, VALID_VIEWS


def _sigmoid(values: np.ndarray) -> np.ndarray:
    clipped = np.clip(values, -20.0, 20.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def select_overview_strata(
    scores: Sequence[float],
    block_diff: Sequence[float],
    *,
    k_ov: int,
    relevance_weight: float = 0.65,
    change_weight: float = 0.35,
) -> list[int]:
    """Divide candidates into ``k_ov`` temporal strata and pick the top frame in each stratum."""
    n = len(scores)
    if n == 0:
        return []
    k = min(max(1, int(k_ov)), n)
    probs = _sigmoid(np.asarray(scores, dtype=np.float64))
    changes = np.asarray(block_diff, dtype=np.float64)

    p_norm = (probs - probs.min()) / max(float(probs.max() - probs.min()), 1e-6)
    b_norm = (changes - changes.min()) / max(float(changes.max() - changes.min()), 1e-6)
    combined = float(relevance_weight) * p_norm + float(change_weight) * b_norm

    chosen: list[int] = []
    for stratum in range(k):
        lo = (stratum * n) // k
        hi = max(lo + 1, ((stratum + 1) * n) // k)
        chosen.append(max(range(lo, hi), key=lambda idx: float(combined[idx])))
    return sorted(set(chosen))


def select_marginal_gain(
    scores: Sequence[float],
    sim_mat: np.ndarray,
    *,
    k_min: int = 1,
    k_max: int = 6,
    mmr_lambda: float = 0.45,
    dup_sim_threshold: float = 0.97,
    stop_threshold: float = 0.55,
) -> list[int]:
    """Select detail/transition candidates using centered marginal utility and early stopping.

    Implements Equations (2) and (3) of PlayRoute:
    1. Subtract pool mean s_bar before logistic mapping and pool-maximum normalization:
       p_hat_i = sigmoid(s_i - s_bar) / max_m sigmoid(s_m - s_bar)
    2. Greedily add argmax_{i not in A} u(i | A), where
       u(i | A) = 0 if |A| >= k_min and max_{j in A} sim(i, j) >= kappa,
       else p_hat_i * (1 - lambda * max_{j in A} sim(i, j)).
    3. Halt once |A| >= k_min and u(i* | A) < tau, or at |A| = k_max.
    """
    n = len(scores)
    if n == 0:
        return []
    cap = min(max(1, int(k_max)), n)
    floor = min(max(1, int(k_min)), cap)

    arr = np.asarray(scores, dtype=np.float64)
    centered = arr - float(np.mean(arr))
    probs = _sigmoid(centered)
    p_hat = probs / max(float(probs.max()), 1e-6)

    selected: list[int] = []
    remaining = list(range(n))

    for step in range(cap):
        best_idx: int | None = None
        best_val = -1e9
        for idx in remaining:
            if not selected:
                val = float(p_hat[idx])
            else:
                max_sim = max(float(sim_mat[idx, chosen]) for chosen in selected)
                if step >= floor and max_sim >= dup_sim_threshold:
                    val = 0.0
                else:
                    val = float(p_hat[idx]) * (1.0 - float(mmr_lambda) * max_sim)
            if val > best_val:
                best_val = val
                best_idx = idx
        if best_idx is None or (step >= floor and best_val < stop_threshold):
            break
        selected.append(best_idx)
        remaining.remove(best_idx)

    return sorted(selected)


def select_candidate_indices(
    view: str,
    scores: Sequence[float],
    sim_mat: np.ndarray,
    block_diff: Sequence[float],
    *,
    config: PlayRouteConfig | None = None,
    k_min: int | None = None,
    k_max: int | None = None,
) -> list[int]:
    """Select candidate indices for the requested view within [k_min, k_max]."""
    if view not in VALID_VIEWS:
        raise ValueError(f"view must be one of {VALID_VIEWS}")
    n = len(scores)
    if n == 0:
        return []

    cfg = config or PlayRouteConfig()
    cap = min(max(1, int(cfg.k_max if k_max is None else k_max)), n)
    floor = min(max(1, int(cfg.k_min if k_min is None else k_min)), cap)

    if view == "overview":
        k_ov = min(cap, max(3, floor))
        return select_overview_strata(
            scores,
            block_diff,
            k_ov=k_ov,
            relevance_weight=cfg.overview_relevance_weight,
            change_weight=cfg.overview_change_weight,
        )

    return select_marginal_gain(
        scores,
        sim_mat,
        k_min=floor,
        k_max=cap,
        mmr_lambda=cfg.mmr_lambda,
        dup_sim_threshold=cfg.dup_sim_threshold,
        stop_threshold=cfg.stop_threshold,
    )


def _unseen_immediate_neighbors(
    dense_frames: Sequence[dict[str, Any]],
    anchors: Sequence[dict[str, Any]],
    seen_times: Sequence[float],
    *,
    time_tolerance: float = 1e-4,
) -> list[dict[str, Any]]:
    anchor_ids = {f["id"] for f in anchors}
    positions = [idx for idx, frame in enumerate(dense_frames) if frame["id"] in anchor_ids]
    chosen_indices: set[int] = set()
    for pos in positions:
        for neighbor in (pos - 1, pos + 1):
            if 0 <= neighbor < len(dense_frames) and dense_frames[neighbor]["id"] not in anchor_ids:
                ntime = float(dense_frames[neighbor]["time"])
                if all(abs(ntime - float(t)) > time_tolerance for t in seen_times):
                    chosen_indices.add(neighbor)
    return [dense_frames[idx] for idx in sorted(chosen_indices)]


def deliver_frames(
    *,
    view: str,
    candidate_frames: Sequence[dict[str, Any]],
    selected_indices: Sequence[int],
    dense_frames: Sequence[dict[str, Any]],
    seen_times: Sequence[float] = (),
    k_max: int = 6,
    companion_change_floor: float = 0.015,
    time_tolerance: float = 1e-4,
) -> list[dict[str, Any]]:
    """Map selected candidate indices to chronologically ordered frames within ``k_max``.

    In transition view, prioritizes selected target frames and fills only remaining
    slots ``k_max - |A|`` with unseen immediate dense neighbors of motion-active
    selected frames, ordered by time proximity.
    """
    anchors: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    for idx in selected_indices:
        frame = candidate_frames[idx]
        key = (frame["id"], frame["sha256"])
        if key not in seen_keys:
            anchors.append(frame)
            seen_keys.add(key)

    max_deliver = min(max(1, int(k_max)), len(candidate_frames)) if candidate_frames else 0
    if len(anchors) > max_deliver:
        anchors = anchors[:max_deliver]
        seen_keys = {(f["id"], f["sha256"]) for f in anchors}

    companions: list[dict[str, Any]] = []
    remaining = max(0, max_deliver - len(anchors))
    if view == "transition" and remaining > 0 and anchors:
        active_anchors = [
            frame for frame in anchors if float(frame.get("block_diff", 0.0)) >= companion_change_floor
        ]
        if active_anchors:
            raw_neighbors = _unseen_immediate_neighbors(
                dense_frames,
                active_anchors,
                seen_times,
                time_tolerance=time_tolerance,
            )
            anchor_times = [float(frame["time"]) for frame in active_anchors]
            dedup_neighbors: list[dict[str, Any]] = []
            for neighbor in raw_neighbors:
                key = (neighbor["id"], neighbor["sha256"])
                if key not in seen_keys:
                    dedup_neighbors.append(neighbor)
                    seen_keys.add(key)
            dedup_neighbors.sort(
                key=lambda frame: (
                    min(abs(float(frame["time"]) - at) for at in anchor_times),
                    float(frame["time"]),
                )
            )
            companions = dedup_neighbors[:remaining]

    return sorted(anchors + companions, key=lambda frame: float(frame["time"]))
