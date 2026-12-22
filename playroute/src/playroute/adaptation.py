"""Warmup-buffered calibrated within-task MoE router adaptation (Equations 4-7)."""
from __future__ import annotations

import math
import random
import time
from typing import Any, Collection

from .config import PlayRouteConfig
from .model import project_trust_region, router_rel_l2
from .scorer import make_single_frame_message, make_transition_pair_message


def _softplus(x: float) -> float:
    return x + math.log1p(math.exp(-x)) if x > 0.0 else math.log1p(math.exp(x))


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x)) if x >= 0.0 else math.exp(x) / (1.0 + math.exp(x))


def compute_calibrated_ranking_gradients(
    pos_scores: list[float],
    neg_scores: list[float],
    *,
    num_batch_queries: int,
    margin: float = 1.0,
    temperature: float = 2.0,
    calibration_weight: float = 0.35,
) -> tuple[float, list[float], list[float]]:
    """Compute exact combined loss and per-score gradients for Equations (4) and (5).

    Objective contribution for one query j in mini-batch Q (|Q| = num_batch_queries):
        L_j = (1 - omega) * L_rank_j + omega * L_bce_j

    where:
        L_rank_j = (1 / (|Q| |P_j| |N_j|)) * sum_{p, n} softplus((m - (s_p - s_n)) / beta)
        L_bce_j  = (1 / (2 |Q|)) * [ (1/|P_j|) sum_p softplus(-s_p / beta)
                                   + (1/|N_j|) sum_n softplus( s_n / beta) ]

    Returning exact scalar coefficients dL/ds allows single-candidate backward passes
    whose accumulated router gradient is identical to joint backprop over all candidates.
    """
    n_pos = len(pos_scores)
    n_neg = len(neg_scores)
    if n_pos == 0 or n_neg == 0 or num_batch_queries <= 0:
        raise ValueError("non-empty positive/negative scores and positive batch size required")

    omega = float(calibration_weight)
    rank_weight = 1.0 - omega
    beta = float(temperature)
    loss_val = 0.0
    pos_grads = [0.0] * n_pos
    neg_grads = [0.0] * n_neg

    # Equation (4): pairwise ranking loss
    if rank_weight > 0.0:
        pair_scale = rank_weight / (num_batch_queries * n_pos * n_neg)
        for i, sp in enumerate(pos_scores):
            for j, sn in enumerate(neg_scores):
                z = (margin - (sp - sn)) / beta
                loss_val += pair_scale * _softplus(z)
                grad_step = pair_scale * _sigmoid(z) / beta
                pos_grads[i] -= grad_step
                neg_grads[j] += grad_step

    # Equation (5): temperature-scaled binary cross-entropy calibration loss
    if omega > 0.0:
        pos_scale = omega / (2.0 * num_batch_queries * n_pos)
        neg_scale = omega / (2.0 * num_batch_queries * n_neg)
        for i, sp in enumerate(pos_scores):
            u_pos = -sp / beta
            loss_val += pos_scale * _softplus(u_pos)
            pos_grads[i] -= pos_scale * _sigmoid(u_pos) / beta
        for j, sn in enumerate(neg_scores):
            u_neg = sn / beta
            loss_val += neg_scale * _softplus(u_neg)
            neg_grads[j] += neg_scale * _sigmoid(u_neg) / beta

    return loss_val, pos_grads, neg_grads


class RouterAdaptationController:
    """Within-task warmup-buffered calibrated router adaptation controller.

    Maintains a per-task preference buffer B_t, delays updates until |B_t| >= W,
    optimizes Equation (6) over router gates only, applies unit gradient clipping
    and Euclidean trust-region projection (Equation 7), and resets cleanly at task end.
    """

    def __init__(self, scorer: Any, config: PlayRouteConfig | None = None) -> None:
        self.scorer = scorer
        self.runtime_model = scorer.runtime_model
        self.config = config or PlayRouteConfig()
        self.config.validate()

        self.rng = random.Random(self.config.seed)
        self.buffer: list[dict[str, Any]] = []
        self.buffer_by_request: dict[str, int] = {}
        self.steps = 0
        self.params = [p for p in self.runtime_model.model.parameters() if p.requires_grad]
        self._optimizer = self._build_optimizer()

    def _build_optimizer(self) -> Any:
        import torch

        return torch.optim.AdamW(self.params, lr=self.config.learning_rate, weight_decay=0.0)

    def reset_task(self) -> dict[str, Any]:
        """Restore router weights to phi_0, clear buffer B_t, and reset optimizer state."""
        policy_hash = self.runtime_model.reset_routers()
        self.buffer.clear()
        self.buffer_by_request.clear()
        self.steps = 0
        self.rng = random.Random(self.config.seed)
        self._optimizer = self._build_optimizer()
        return {
            "reset": True,
            "policy_hash": policy_hash,
            "buffer_size": 0,
            "steps": 0,
        }

    def add_feedback_and_maybe_step(
        self,
        *,
        request_id: str,
        query: str,
        pos_frames: list[dict[str, Any]],
        neg_frames: list[dict[str, Any]],
        t0: float,
        t1: float,
        view: str = "detail",
        pos_prev_frames: list[dict[str, Any]] | None = None,
        neg_prev_frames: list[dict[str, Any]] | None = None,
        confirmed_pos_shas: Collection[str] | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Record behavioral feedback for ``request_id`` and run one router step if warmed up."""
        is_merge = request_id in self.buffer_by_request
        if not pos_frames or (not is_merge and not neg_frames):
            return {
                "updated": False,
                "reason": "empty_pos_or_neg",
                "buffer_size": len(self.buffer),
                "policy_hash": self.runtime_model.policy_hash(),
            }

        has_pos_prev = pos_prev_frames is not None and len(pos_prev_frames) == len(pos_frames)
        has_neg_prev = neg_prev_frames is not None and len(neg_prev_frames) == len(neg_frames)
        use_pair = view == "transition" and has_pos_prev and (has_neg_prev or not neg_frames)

        all_incoming_pos_shas = {f["sha256"] for f in pos_frames}
        if confirmed_pos_shas is not None:
            all_incoming_pos_shas.update(confirmed_pos_shas)

        # Deduplicate incoming positives and filter out any known positives from incoming negatives
        dedup_pos: list[dict[str, Any]] = []
        dedup_pos_prev: list[dict[str, Any]] = []
        seen_p: set[str] = set()
        for idx, frame in enumerate(pos_frames):
            sha = frame["sha256"]
            if sha not in seen_p:
                dedup_pos.append(frame)
                if has_pos_prev and pos_prev_frames is not None:
                    dedup_pos_prev.append(pos_prev_frames[idx])
                seen_p.add(sha)

        def _filter_negatives(excluded_shas: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            clean_n: list[dict[str, Any]] = []
            clean_np: list[dict[str, Any]] = []
            seen_n: set[str] = set()
            for idx, nf in enumerate(neg_frames):
                sha = nf["sha256"]
                if sha not in excluded_shas and sha not in seen_n:
                    clean_n.append(nf)
                    if has_neg_prev and neg_prev_frames is not None:
                        clean_np.append(neg_prev_frames[idx])
                    seen_n.add(sha)
            return clean_n, clean_np

        if is_merge:
            # Merge repeated feedback (e.g., multiple zooms or citations) on one query
            # without inflating the warmup inspection count, remove newly confirmed positives
            # from negatives, replenish negatives if supplied, and evict if none remain.
            active_idx = self.buffer_by_request[request_id]
            existing = self.buffer[active_idx]
            stored_pos_shas = {f["sha256"] for f in existing["pos"]}
            known_pos: set[str] = existing.setdefault("known_pos", set(stored_pos_shas))
            known_pos.update(all_incoming_pos_shas)

            for idx, frame in enumerate(dedup_pos):
                sha = frame["sha256"]
                if sha not in stored_pos_shas and len(existing["pos"]) < self.config.max_merged_pos_per_query:
                    if existing["use_pair"] and not has_pos_prev:
                        continue
                    existing["pos"].append(frame)
                    if existing["use_pair"]:
                        existing["pos_prev"].append(dedup_pos_prev[idx])
                    stored_pos_shas.add(sha)

            clean_neg, clean_neg_prev = _filter_negatives(known_pos)
            max_n = self.config.max_neg_per_query
            if existing["use_pair"]:
                kept_pairs = [
                    (nf, npf)
                    for nf, npf in zip(existing["neg"], existing["neg_prev"])
                    if nf["sha256"] not in known_pos
                ]
                kept_shas = {nf["sha256"] for nf, _ in kept_pairs}
                if has_neg_prev:
                    for nf, npf in zip(clean_neg, clean_neg_prev):
                        if len(kept_pairs) >= max_n:
                            break
                        if nf["sha256"] not in kept_shas:
                            kept_pairs.append((nf, npf))
                            kept_shas.add(nf["sha256"])
                existing["neg"] = [pair[0] for pair in kept_pairs]
                existing["neg_prev"] = [pair[1] for pair in kept_pairs]
            else:
                kept_neg = [nf for nf in existing["neg"] if nf["sha256"] not in known_pos]
                kept_shas = {nf["sha256"] for nf in kept_neg}
                for nf in clean_neg:
                    if len(kept_neg) >= max_n:
                        break
                    if nf["sha256"] not in kept_shas:
                        kept_neg.append(nf)
                        kept_shas.add(nf["sha256"])
                existing["neg"] = kept_neg

            if not existing["neg"]:
                del self.buffer[active_idx]
                self.buffer_by_request = {
                    item["request_id"]: idx for idx, item in enumerate(self.buffer)
                }
                return {
                    "updated": False,
                    "reason": "no_remaining_negatives",
                    "buffer_size": len(self.buffer),
                    "policy_hash": self.runtime_model.policy_hash(),
                }
        else:
            clean_neg, clean_neg_prev = _filter_negatives(all_incoming_pos_shas)
            if not clean_neg:
                return {
                    "updated": False,
                    "reason": "no_unreferenced_negatives",
                    "buffer_size": len(self.buffer),
                    "policy_hash": self.runtime_model.policy_hash(),
                }
            active_idx = len(self.buffer)
            max_p = self.config.max_pos_per_query
            max_n = self.config.max_neg_per_query
            pair_ok = use_pair and has_neg_prev
            self.buffer.append(
                {
                    "request_id": request_id,
                    "query": query,
                    "view": view,
                    "use_pair": pair_ok,
                    "known_pos": set(all_incoming_pos_shas),
                    "pos": list(dedup_pos[:max_p]),
                    "neg": list(clean_neg[:max_n]),
                    "pos_prev": list(dedup_pos_prev[:max_p]) if pair_ok else [],
                    "neg_prev": list(clean_neg_prev[:max_n]) if pair_ok else [],
                    "t0": float(t0),
                    "t1": float(t1),
                    "note": note,
                }
            )
            self.buffer_by_request[request_id] = active_idx

        valid_entries = [
            (idx, item) for idx, item in enumerate(self.buffer) if item["pos"] and item["neg"]
        ]
        if len(valid_entries) < self.config.warmup_min:
            return {
                "updated": False,
                "reason": f"warmup_buffering_{len(valid_entries)}_of_{self.config.warmup_min}",
                "buffer_size": len(valid_entries),
                "policy_hash": self.runtime_model.policy_hash(),
            }

        if len(valid_entries) <= self.config.max_batch_queries:
            batch = [item for _, item in valid_entries]
        else:
            others = [item for idx, item in valid_entries if idx != active_idx]
            batch = [self.buffer[active_idx]] + self.rng.sample(others, self.config.max_batch_queries - 1)

        started = time.perf_counter()
        step_ok, loss_val, drift, status = self._optimization_step(batch)
        if not step_ok:
            return {
                "updated": False,
                "reason": status,
                "buffer_size": len(self.buffer),
                "policy_hash": self.runtime_model.policy_hash(),
            }

        self.steps += 1
        return {
            "updated": True,
            "step": self.steps,
            "buffer_size": len(self.buffer),
            "batch_queries": len(batch),
            "loss": round(loss_val, 5),
            "router_rel_l2": round(drift, 6),
            "update_seconds": round(time.perf_counter() - started, 3),
            "policy_hash": self.runtime_model.policy_hash(),
        }

    def _optimization_step(self, batch_items: list[dict[str, Any]]) -> tuple[bool, float, float, str]:
        import torch

        model = self.runtime_model.model
        processor = self.runtime_model.processor
        ref_snapshot = self.runtime_model.initial_snapshot
        old_size = dict(processor.image_processor.size)

        self._optimizer.zero_grad(set_to_none=True)
        total_loss = 0.0
        n_items = len(batch_items)

        try:
            for item in batch_items:
                query = item["query"]
                pos_frames = item["pos"]
                neg_frames = item["neg"]
                t0 = item["t0"]
                t1 = item["t1"]
                note = item.get("note", "")
                use_pair = bool(item.get("use_pair", False))

                if use_pair:
                    pos_pairs = list(zip(item["pos_prev"], pos_frames))
                    neg_pairs = list(zip(item["neg_prev"], neg_frames))
                    all_scores = self.scorer.score_pair_tuples(query, pos_pairs + neg_pairs, t0, t1, note=note)
                    pixels_cap = self.scorer.pair_pixels
                else:
                    all_scores = self.scorer.score_single_frames(query, pos_frames + neg_frames, t0, t1, note=note)
                    pixels_cap = self.scorer.single_pixels

                p_scores = all_scores[: len(pos_frames)]
                n_scores = all_scores[len(pos_frames) :]
                item_loss, p_grads, n_grads = compute_calibrated_ranking_gradients(
                    p_scores,
                    n_scores,
                    num_batch_queries=n_items,
                    margin=self.config.margin,
                    temperature=self.config.temperature,
                    calibration_weight=self.config.calibration_weight,
                )
                total_loss += item_loss

                processor.image_processor.size = {"shortest_edge": 4096, "longest_edge": pixels_cap}
                model.eval()
                for module in model.modules():
                    if getattr(module, "gradient_checkpointing", False) and hasattr(
                        module, "_gradient_checkpointing_func"
                    ):
                        module.training = True

                if use_pair:
                    entries = [
                        (make_transition_pair_message(query, pf, cf, t0, t1, note=note), coeff)
                        for (pf, cf), coeff in zip(pos_pairs, p_grads)
                    ] + [
                        (make_transition_pair_message(query, pf, cf, t0, t1, note=note), coeff)
                        for (pf, cf), coeff in zip(neg_pairs, n_grads)
                    ]
                else:
                    entries = [
                        (make_single_frame_message(query, frame, t0, t1, note=note), coeff)
                        for frame, coeff in list(zip(pos_frames, p_grads)) + list(zip(neg_frames, n_grads))
                    ]

                for msg, coeff in entries:
                    if abs(coeff) < 1e-12:
                        continue
                    inputs = processor.apply_chat_template(
                        msg,
                        tokenize=True,
                        add_generation_prompt=True,
                        enable_thinking=False,
                        return_dict=True,
                        return_tensors="pt",
                    ).to(model.device)
                    out = model(**inputs, use_cache=False, logits_to_keep=1)
                    logits = out.logits[0, -1, :].float()
                    score = logits[self.scorer.yes_id] - logits[self.scorer.no_id]
                    (coeff * score).backward()
                    del inputs, out, logits, score

            # Equation (6): L2 tether toward phi_0 (mean-normalized per router matrix)
            if self.config.tether_weight > 0.0:
                for name, param in model.named_parameters():
                    if param.requires_grad:
                        ref = ref_snapshot[name].to(param.device).float()
                        reg = 0.5 * self.config.tether_weight * (param.float() - ref).square().mean()
                        total_loss += float(reg.detach().cpu())
                        reg.backward()

            grads = [p.grad for p in self.params if p.grad is not None]
            if not grads:
                return False, float(total_loss), router_rel_l2(model, ref_snapshot), "no_gradients"

            # Global gradient norm clipping computed via host (safe under two-GPU layer partitioning)
            grad_norm = torch.linalg.vector_norm(
                torch.stack([torch.linalg.vector_norm(g.detach(), 2).double().cpu() for g in grads]),
                2,
            )
            if not bool(torch.isfinite(grad_norm)) or float(grad_norm) == 0.0:
                return False, float(total_loss), router_rel_l2(model, ref_snapshot), "nonfinite_or_zero_gradient"

            scale = min(self.config.max_grad_norm / (float(grad_norm) + 1e-6), 1.0)
            with torch.no_grad():
                for g in grads:
                    g.mul_(scale)

            self._optimizer.step()

            # Equation (7): Euclidean trust-region projection around phi_0
            drift = project_trust_region(model, ref_snapshot, self.config.trust_region_radius)
            return True, float(total_loss), float(drift), "accepted"
        finally:
            processor.image_processor.size = old_size
            model.eval()
            for param in self.params:
                param.grad = None
