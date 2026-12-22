"""Regional-change prescreening and thumbnail visual similarity for PlayRoute."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image


def compute_visual_arrays(
    frame_specs: Sequence[tuple[str | Path, str, float]],
    *,
    sim_decay: float = 5.0,
) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """Compute regional 8x8 change scores, sequential novelty, and pairwise similarity.

    Each entry in ``frame_specs`` is ``(image_path, clip_id, timestamp_seconds)``.
    - Regional change: max mean-absolute difference across an 8x8 grid on 320x176 RGB.
    - Novelty: minimum RMSE on 32x18 RGB thumbnails against earlier frames.
    - Visual similarity: ``exp(-sim_decay * RMSE(f_i, f_j))`` on 32x18 RGB thumbnails.
    """
    n = len(frame_specs)
    if n == 0:
        return [], np.zeros((0, 0), dtype=np.float32), np.zeros(0, dtype=np.float32)

    thumbs32: list[np.ndarray] = []
    block_diff = np.zeros(n, dtype=np.float32)
    rows: list[dict[str, Any]] = []
    prev_grid_by_clip: dict[str, np.ndarray] = {}

    for idx, (frame_path, clip_id, seconds) in enumerate(frame_specs):
        path = Path(frame_path).resolve()
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as img:
            rgb = img.convert("RGB")
            arr320 = np.asarray(rgb.resize((320, 176), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0
            arr32 = np.asarray(rgb.resize((32, 18), Image.Resampling.BILINEAR), dtype=np.float32) / 255.0

        # 320x176 -> 8x8 grid of 40x22 pixel regions
        grid = arr320.reshape(8, 22, 8, 40, 3)
        if clip_id in prev_grid_by_clip:
            bdiff = float(np.abs(grid - prev_grid_by_clip[clip_id]).mean(axis=(1, 3, 4)).max())
        else:
            bdiff = 0.0
        block_diff[idx] = bdiff
        prev_grid_by_clip[clip_id] = grid

        vec32 = arr32.ravel()
        if thumbs32:
            novelty = min(float(np.sqrt(np.mean((vec32 - h) ** 2))) for h in thumbs32)
        else:
            novelty = 1.0
        thumbs32.append(vec32)

        rows.append(
            {
                "id": f"f{idx:05d}",
                "path": str(path),
                "clip": clip_id,
                "time": float(seconds),
                "sha256": sha,
                "block_diff": float(bdiff),
                "novelty": float(novelty),
            }
        )

    mat = np.stack(thumbs32, axis=0)
    dmat = np.sqrt(np.mean((mat[:, None, :] - mat[None, :, :]) ** 2, axis=2))
    sim_mat = np.exp(-float(sim_decay) * dmat).astype(np.float32)
    return rows, sim_mat, block_diff


def prescreen_candidates(
    frames: Sequence[dict[str, Any]],
    *,
    limit: int = 24,
    novelty_weight: float = 0.25,
) -> list[dict[str, Any]]:
    """Prescreen unseen dense frames to at most ``limit`` candidates.

    Combines ``limit // 2`` uniform temporal anchors with per-bin peaks of
    ``block_diff + novelty_weight * novelty``.
    """
    n = len(frames)
    if n <= limit:
        return list(frames)

    half = max(1, limit // 2)
    if half == 1:
        chosen = {0}
    else:
        chosen = {round(i * (n - 1) / (half - 1)) for i in range(half)}

    for i in range(half):
        lo = (i * n) // half
        hi = ((i + 1) * n) // half
        cands = [j for j in range(lo, hi) if j not in chosen]
        if cands:
            best = max(
                cands,
                key=lambda j: (
                    float(frames[j].get("block_diff", 0.0))
                    + float(novelty_weight) * float(frames[j].get("novelty", 0.0)),
                    -j,
                ),
            )
            chosen.add(best)

    for j in range(n):
        if len(chosen) >= limit:
            break
        chosen.add(j)

    return [frames[j] for j in sorted(chosen)]
