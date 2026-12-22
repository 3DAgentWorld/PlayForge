"""Unit tests for PlayRoute prescreening, centered dynamic stopping, and delivery."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from playroute.config import PlayRouteConfig
from playroute.prescreen import compute_visual_arrays, prescreen_candidates
from playroute.selection import deliver_frames, select_candidate_indices, select_marginal_gain
from playroute.video import dense_timestamps


class TestPrescreenAndSelection(unittest.TestCase):
    def test_blockmax_prescreen_captures_small_hud_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs = []
            for idx in range(30):
                arr = np.full((180, 320, 3), 24, dtype=np.uint8)
                if idx == 17:
                    arr[0:22, 0:40] = 250  # localized HUD change in one 8x8 block
                img_path = root / f"f{idx:03d}.png"
                Image.fromarray(arr).save(img_path)
                specs.append((img_path, "clip-0", idx * 0.25))

            rows, sim_mat, block_diff = compute_visual_arrays(specs, sim_decay=5.0)
            self.assertEqual(len(rows), 30)
            self.assertEqual(sim_mat.shape, (30, 30))
            self.assertGreater(block_diff[17], 0.8)
            self.assertLess(block_diff[10], 0.01)

            shortlist = prescreen_candidates(rows, limit=12, novelty_weight=0.25)
            self.assertEqual(len(shortlist), 12)
            self.assertIn("f00017", {f["id"] for f in shortlist})

    def test_centered_marginal_gain_is_shift_invariant_and_suppresses_duplicates(self) -> None:
        sim = np.eye(6, dtype=np.float32)
        sim[0, 1] = sim[1, 0] = 0.99  # near-duplicate of top frame (exceeds kappa=0.97)
        base_scores = [4.0, 3.9, 3.2, -3.0, -3.5, -4.0]
        shifted_scores = [s - 6.0 for s in base_scores]

        picked_base = select_marginal_gain(base_scores, sim, k_min=1, k_max=6, mmr_lambda=0.45, dup_sim_threshold=0.97, stop_threshold=0.55)
        picked_shifted = select_marginal_gain(shifted_scores, sim, k_min=1, k_max=6, mmr_lambda=0.45, dup_sim_threshold=0.97, stop_threshold=0.55)

        self.assertEqual(picked_base, [0, 2])
        self.assertEqual(picked_base, picked_shifted)

    def test_static_duplicate_pool_stops_at_k_min(self) -> None:
        sim = np.ones((8, 8), dtype=np.float32)
        scores = [2.5] * 8
        block_diff = np.zeros(8, dtype=np.float32)
        picked = select_candidate_indices("detail", scores, sim, block_diff, config=PlayRouteConfig())
        self.assertEqual(picked, [0])

    def test_overview_covers_temporal_strata(self) -> None:
        scores = [5.0, 4.9, 4.8, 4.7] + [0.0] * 12
        sim = np.eye(16, dtype=np.float32)
        block_diff = np.zeros(16, dtype=np.float32)
        picked = select_candidate_indices("overview", scores, sim, block_diff, config=PlayRouteConfig(), k_min=4, k_max=4)
        self.assertEqual(len(picked), 4)
        for lo in (0, 4, 8, 12):
            self.assertTrue(any(lo <= idx < lo + 4 for idx in picked))

    def test_transition_delivery_adds_motion_neighbors_within_k_max(self) -> None:
        dense = [
            {"id": f"f{i:05d}", "time": i * 0.25, "sha256": f"{i:064x}", "path": f"/tmp/f{i}.png", "block_diff": 0.5}
            for i in range(6)
        ]
        delivered = deliver_frames(
            view="transition",
            candidate_frames=dense,
            selected_indices=[2],
            dense_frames=dense,
            seen_times=[],
            k_max=2,
            companion_change_floor=0.015,
        )
        self.assertEqual(len(delivered), 2)
        self.assertIn("f00002", [f["id"] for f in delivered])
        self.assertEqual([f["time"] for f in delivered], sorted(f["time"] for f in delivered))

        # Single remaining slot delivers only the selected target frame
        single = deliver_frames(
            view="transition",
            candidate_frames=dense,
            selected_indices=[2, 4],
            dense_frames=dense,
            seen_times=[],
            k_max=1,
        )
        self.assertEqual([f["id"] for f in single], ["f00002"])

        # Static anchors below companion_change_floor=0.015 must NOT expand neighbors
        static_dense = [{**f, "block_diff": 0.005} for f in dense]
        no_expand = deliver_frames(
            view="transition",
            candidate_frames=static_dense,
            selected_indices=[2],
            dense_frames=static_dense,
            seen_times=[],
            k_max=4,
            companion_change_floor=0.015,
        )
        self.assertEqual([f["id"] for f in no_expand], ["f00002"])

    def test_dense_timestamps_uniform_quarter_second_step(self) -> None:
        for view in ("detail", "transition", "overview"):
            ts = dense_timestamps(0.0, 1.0, view)
            self.assertEqual(ts, [0.0, 0.25, 0.5, 0.75])


if __name__ == "__main__":
    unittest.main()
