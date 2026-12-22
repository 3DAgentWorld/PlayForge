"""Unit tests for PlayRoute calibrated router adaptation, trust region, and reset."""
from __future__ import annotations

import unittest

import torch
import torch.nn as nn
import torch.nn.functional as F

from playroute.adaptation import RouterAdaptationController, compute_calibrated_ranking_gradients
from playroute.config import PlayRouteConfig
from playroute.model import (
    PlayRouteModel,
    freeze_except_routers,
    router_rel_l2,
    router_snapshot,
)


class _FakeTokenizer:
    padding_side = "right"
    pad_token_id = 0
    eos_token_id = 0

    def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
        return [1] if text == "Yes" else [0]


class _FakeImageProcessor:
    def __init__(self) -> None:
        self.size = {"shortest_edge": 4096, "longest_edge": 204800}


class _FakeProcessor:
    def __init__(self) -> None:
        self.tokenizer = _FakeTokenizer()
        self.image_processor = _FakeImageProcessor()

    def apply_chat_template(self, messages, **kwargs):
        # Encode a deterministic synthetic feature vector from the frame path / timestamp text.
        if isinstance(messages, list) and messages and isinstance(messages[0], dict):
            batch = [messages]
        else:
            batch = list(messages)

        feats = []
        for msg in batch:
            text = str(msg)
            val = 1.0 if "pos_" in text else -1.0
            t_shift = 0.2 if "q2" in text else (-0.1 if "q3" in text else 0.0)
            feats.append([val, val * 0.5 + t_shift, -val * 0.3, 0.25])
        tensor = torch.tensor(feats, dtype=torch.float32)

        class _Batch(dict):
            def to(self, _device):
                return self

        return _Batch(features=tensor)


class _TinyMoELayer(nn.Module):
    def __init__(self, hidden: int = 4, num_experts: int = 4) -> None:
        super().__init__()
        self.mlp = nn.Module()
        self.mlp.gate = nn.Linear(hidden, num_experts, bias=False)
        self.expert_proj = nn.Linear(num_experts, hidden, bias=False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        gates = F.softmax(self.mlp.gate(x), dim=-1)
        return x + self.expert_proj(gates)


class _TinyMoEModel(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        self.device = torch.device("cpu")
        self.layers = nn.ModuleList([_TinyMoELayer(), _TinyMoELayer()])
        self.lm_head = nn.Linear(4, 2, bias=False)

    def forward(self, features: torch.Tensor, use_cache: bool = False, logits_to_keep: int = 1):
        h = features
        for layer in self.layers:
            h = layer(h)
        logits = self.lm_head(h).unsqueeze(1)  # [B, 1, 2]

        class _Out:
            pass

        out = _Out()
        out.logits = logits
        return out


class TestCalibratedAdaptation(unittest.TestCase):
    def test_calibrated_gradients_match_torch_autograd(self) -> None:
        pos = torch.tensor([1.3, -0.4], dtype=torch.float64, requires_grad=True)
        neg = torch.tensor([0.7, -1.1, 0.2], dtype=torch.float64, requires_grad=True)
        num_q, margin, beta, omega = 3, 1.0, 2.0, 0.35

        # Direct Equations (4) and (5) in PyTorch
        diffs = pos[:, None] - neg[None, :]
        l_rank = F.softplus((margin - diffs) / beta).mean() / num_q
        l_bce = 0.5 * (F.softplus(-pos / beta).mean() + F.softplus(neg / beta).mean()) / num_q
        l_total = (1.0 - omega) * l_rank + omega * l_bce
        grad_pos, grad_neg = torch.autograd.grad(l_total, (pos, neg))

        loss_val, p_grads, n_grads = compute_calibrated_ranking_gradients(
            pos.detach().tolist(),
            neg.detach().tolist(),
            num_batch_queries=num_q,
            margin=margin,
            temperature=beta,
            calibration_weight=omega,
        )

        self.assertAlmostEqual(loss_val, float(l_total.item()), places=7)
        for got, exp in zip(p_grads, grad_pos.tolist()):
            self.assertAlmostEqual(got, exp, places=7)
        for got, exp in zip(n_grads, grad_neg.tolist()):
            self.assertAlmostEqual(got, exp, places=7)

    def test_warmup_merging_router_only_update_trust_region_and_reset(self) -> None:
        torch.manual_seed(0)
        raw_model = _TinyMoEModel()
        router_names = freeze_except_routers(raw_model)
        self.assertEqual(len(router_names), 2)
        frozen_before = {
            name: param.detach().clone()
            for name, param in raw_model.named_parameters()
            if not param.requires_grad
        }

        runtime_model = PlayRouteModel(
            model=raw_model,
            processor=_FakeProcessor(),
            router_names=router_names,
            initial_snapshot=router_snapshot(raw_model),
        )
        config = PlayRouteConfig(
            warmup_min=3,
            learning_rate=5e-2,  # large lr to exercise trust-region projection
            trust_region_radius=0.010,
            calibration_weight=0.35,
            tether_weight=0.50,
        )
        from playroute.scorer import PlayRouteScorer

        scorer = PlayRouteScorer(runtime_model, config)
        ctrl = RouterAdaptationController(scorer, config)

        def mk(tag: str, t: float) -> dict:
            return {"id": tag, "sha256": f"{abs(hash(tag)):064x}"[:64], "time": t, "path": f"/tmp/{tag}.png"}

        # Inspection 1 + repeated zoom on same request_id -> merges without advancing warmup count
        f_p1, f_p1b, f_n1 = mk("pos_1a", 0.5), mk("pos_1b", 1.0), mk("neg_1a", 1.5)
        r1a = ctrl.add_feedback_and_maybe_step(
            request_id="req1", query="q1", pos_frames=[f_p1], neg_frames=[f_p1b, f_n1], t0=0.0, t1=2.0
        )
        r1b = ctrl.add_feedback_and_maybe_step(
            request_id="req1", query="q1", pos_frames=[f_p1b], neg_frames=[f_n1], t0=0.0, t1=2.0
        )
        self.assertFalse(r1a["updated"])
        self.assertFalse(r1b["updated"])
        self.assertEqual(len(ctrl.buffer), 1)
        self.assertEqual([f["id"] for f in ctrl.buffer[0]["pos"]], ["pos_1a", "pos_1b"])
        self.assertEqual([f["id"] for f in ctrl.buffer[0]["neg"]], ["neg_1a"])

        # Inspection 2 -> still warming up (2 of 3)
        r2 = ctrl.add_feedback_and_maybe_step(
            request_id="req2", query="q2", pos_frames=[mk("pos_2", 0.5)], neg_frames=[mk("neg_2", 1.0)], t0=0.0, t1=2.0
        )
        self.assertFalse(r2["updated"])
        self.assertEqual(r2["reason"], "warmup_buffering_2_of_3")
        self.assertEqual(runtime_model.policy_hash(), runtime_model.initial_policy_hash)

        # Inspection 3 -> reaches W=3 and performs router-only update within trust region
        r3 = ctrl.add_feedback_and_maybe_step(
            request_id="req3", query="q3", pos_frames=[mk("pos_3", 0.5)], neg_frames=[mk("neg_3", 1.0)], t0=0.0, t1=2.0
        )
        self.assertTrue(r3["updated"])
        self.assertEqual(r3["step"], 1)
        self.assertNotEqual(runtime_model.policy_hash(), runtime_model.initial_policy_hash)
        self.assertLessEqual(router_rel_l2(raw_model, runtime_model.initial_snapshot), config.trust_region_radius + 1e-6)

        # Verify frozen weights remained bitwise identical
        for name, param in raw_model.named_parameters():
            if not param.requires_grad:
                self.assertTrue(torch.equal(param, frozen_before[name]), f"frozen param changed: {name}")

        # Task-end reset restores phi_0 and clears buffer + steps
        reset_res = ctrl.reset_task()
        self.assertTrue(reset_res["reset"])
        self.assertEqual(runtime_model.policy_hash(), runtime_model.initial_policy_hash)
        self.assertEqual(len(ctrl.buffer), 0)
        self.assertEqual(ctrl.steps, 0)
        self.assertAlmostEqual(router_rel_l2(raw_model, runtime_model.initial_snapshot), 0.0, places=7)

    def test_excess_positives_never_leak_into_negatives_and_exhausted_negatives_do_not_crash(self) -> None:
        torch.manual_seed(1)
        raw_model = _TinyMoEModel()
        router_names = freeze_except_routers(raw_model)
        runtime_model = PlayRouteModel(
            model=raw_model,
            processor=_FakeProcessor(),
            router_names=router_names,
            initial_snapshot=router_snapshot(raw_model),
        )
        config = PlayRouteConfig(warmup_min=2, learning_rate=1e-2)
        from playroute.scorer import PlayRouteScorer

        ctrl = RouterAdaptationController(PlayRouteScorer(runtime_model, config), config)

        def mk(tag: str, t: float) -> dict:
            return {"id": tag, "sha256": f"{abs(hash(tag)):064x}"[:64], "time": t, "path": f"/tmp/{tag}.png"}

        p1, p2, p3, n1 = mk("pos_a", 0.25), mk("pos_b", 0.50), mk("pos_c", 0.75), mk("neg_a", 1.00)
        # 1. Passing 3 positives and a candidate list containing p3 must cap pos at 2 AND exclude p3 from neg
        r1 = ctrl.add_feedback_and_maybe_step(
            request_id="req_excess",
            query="q1",
            pos_frames=[p1, p2, p3],
            neg_frames=[p3, n1],
            t0=0.0,
            t1=2.0,
        )
        self.assertFalse(r1["updated"])
        self.assertEqual([f["id"] for f in ctrl.buffer[0]["pos"]], ["pos_a", "pos_b"])
        self.assertEqual([f["id"] for f in ctrl.buffer[0]["neg"]], ["neg_a"])

        # 2. Repeated feedback confirming n1 as positive exhausts negatives -> cleanly evicts instead of leaving neg=[]
        r1_exhaust = ctrl.add_feedback_and_maybe_step(
            request_id="req_excess",
            query="q1",
            pos_frames=[n1],
            neg_frames=[],
            t0=0.0,
            t1=2.0,
        )
        self.assertFalse(r1_exhaust["updated"])
        self.assertEqual(r1_exhaust["reason"], "no_remaining_negatives")
        self.assertEqual(len(ctrl.buffer), 0)

        # 3. Subsequent queries still warm up and step cleanly without ValueError crash
        ctrl.add_feedback_and_maybe_step(
            request_id="req_ok1", query="q2", pos_frames=[mk("pos_2", 0.25)], neg_frames=[mk("neg_2", 0.50)], t0=0.0, t1=1.0
        )
        r_step = ctrl.add_feedback_and_maybe_step(
            request_id="req_ok2", query="q3", pos_frames=[mk("pos_3", 0.25)], neg_frames=[mk("neg_3", 0.50)], t0=0.0, t1=1.0
        )
        self.assertTrue(r_step["updated"])
        self.assertEqual(r_step["step"], 1)


if __name__ == "__main__":
    unittest.main()
