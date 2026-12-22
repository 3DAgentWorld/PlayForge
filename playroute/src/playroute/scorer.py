"""View-aware candidate prompts and independent Yes/No log-odds verification scoring."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from .config import PlayRouteConfig


def make_single_frame_message(
    query: str,
    frame: dict[str, Any],
    t0: float,
    t1: float,
    *,
    note: str = "",
) -> list[dict[str, Any]]:
    """Build the single-frame verification prompt (detail and overview views)."""
    note_line = f"Developer hypothesis: {note.strip()}\n" if note and note.strip() else ""
    return [
        {
            "role": "system",
            "content": "You are a gameplay visual evidence verifier. Reply strictly Yes or No.",
        },
        {
            "role": "user",
            "content": [
                {"type": "image", "url": str(Path(frame["path"]).resolve())},
                {
                    "type": "text",
                    "text": (
                        f"Inspection question: {query}\n"
                        f"{note_line}"
                        f"Frame timestamp: {float(frame['time']):06.2f}s (window {t0:06.2f}s to {t1:06.2f}s).\n"
                        "Does this exact frame show clear, directly relevant visual evidence for answering the inspection question? Answer Yes or No."
                    ),
                },
            ],
        },
    ]


def make_transition_pair_message(
    query: str,
    prev_frame: dict[str, Any],
    curr_frame: dict[str, Any],
    t0: float,
    t1: float,
    *,
    note: str = "",
) -> list[dict[str, Any]]:
    """Build the ordered before-and-after verification prompt (transition view)."""
    note_line = f"Developer hypothesis: {note.strip()}\n" if note and note.strip() else ""
    return [
        {
            "role": "system",
            "content": "You are a gameplay state-transition verifier. Reply strictly Yes or No.",
        },
        {
            "role": "user",
            "content": [
                {"type": "text", "text": f"BEFORE ({float(prev_frame['time']):06.2f}s):"},
                {"type": "image", "url": str(Path(prev_frame["path"]).resolve())},
                {"type": "text", "text": f"AFTER ({float(curr_frame['time']):06.2f}s):"},
                {"type": "image", "url": str(Path(curr_frame["path"]).resolve())},
                {
                    "type": "text",
                    "text": (
                        f"Transition question: {query}\n"
                        f"{note_line}"
                        f"Clip window: {t0:06.2f}s to {t1:06.2f}s.\n"
                        "Does a key state change, action, or visual transition directly relevant to answering the question occur between BEFORE and AFTER (or appear clearly in AFTER)? Answer Yes or No."
                    ),
                },
            ],
        },
    ]


def find_predecessor_frame(dense_frames: Sequence[dict[str, Any]], target_frame: dict[str, Any]) -> dict[str, Any]:
    """Return the dense frame one step before ``target_frame`` (clamped to index 0)."""
    for idx, frame in enumerate(dense_frames):
        if frame["id"] == target_frame["id"] and frame["sha256"] == target_frame["sha256"]:
            return dense_frames[max(0, idx - 1)]
    target_time = float(target_frame["time"])
    earlier = [f for f in dense_frames if float(f["time"]) < target_time - 1e-4]
    return earlier[-1] if earlier else dense_frames[0]


class PlayRouteScorer:
    """Independent per-candidate Yes/No log-odds scorer backed by a PlayRouteModel."""

    def __init__(self, runtime_model: Any, config: PlayRouteConfig | None = None) -> None:
        self.runtime_model = runtime_model
        self.config = config or PlayRouteConfig()
        self.single_pixels = int(self.config.single_pixels)
        self.pair_pixels = int(self.config.pair_pixels)
        self.single_batch_size = int(self.config.single_batch_size)
        self.pair_batch_size = int(self.config.pair_batch_size)

        tokenizer = runtime_model.processor.tokenizer
        yes_ids = tokenizer.encode("Yes", add_special_tokens=False)
        no_ids = tokenizer.encode("No", add_special_tokens=False)
        if len(yes_ids) != 1 or len(no_ids) != 1:
            raise ValueError(f"Yes and No must tokenize to single tokens, got {yes_ids} and {no_ids}")
        self.yes_id = yes_ids[0]
        self.no_id = no_ids[0]

    def _score_messages(
        self,
        messages_list: list[list[dict[str, Any]]],
        *,
        max_pixels: int,
        batch_size: int,
    ) -> list[float]:
        import torch

        processor = self.runtime_model.processor
        tokenizer = processor.tokenizer
        model = self.runtime_model.model

        old_size = dict(processor.image_processor.size)
        old_padding_side = tokenizer.padding_side
        tokenizer.padding_side = "left"
        if tokenizer.pad_token_id is None:
            tokenizer.pad_token_id = tokenizer.eos_token_id
        processor.image_processor.size = {"shortest_edge": 4096, "longest_edge": max_pixels}
        model.eval()

        scores: list[float] = []
        try:
            for start in range(0, len(messages_list), batch_size):
                chunk = messages_list[start : start + batch_size]
                inputs = processor.apply_chat_template(
                    chunk,
                    tokenize=True,
                    add_generation_prompt=True,
                    enable_thinking=False,
                    return_dict=True,
                    padding=True,
                    return_tensors="pt",
                ).to(model.device)
                with torch.no_grad():
                    out = model(**inputs, use_cache=False, logits_to_keep=1)
                    logits = out.logits[:, -1, :].float()
                    batch_scores = (logits[:, self.yes_id] - logits[:, self.no_id]).cpu().tolist()
                scores.extend(float(v) for v in batch_scores)
                del inputs, out, logits
        finally:
            processor.image_processor.size = old_size
            tokenizer.padding_side = old_padding_side
        return scores

    def score_single_frames(
        self,
        query: str,
        frames: Sequence[dict[str, Any]],
        t0: float,
        t1: float,
        *,
        note: str = "",
    ) -> list[float]:
        """Compute s_phi(q, f_i) = logit(Yes) - logit(No) independently for single frames."""
        messages = [make_single_frame_message(query, frame, t0, t1, note=note) for frame in frames]
        return self._score_messages(messages, max_pixels=self.single_pixels, batch_size=self.single_batch_size)

    def score_transition_pairs(
        self,
        query: str,
        dense_frames: Sequence[dict[str, Any]],
        candidate_frames: Sequence[dict[str, Any]],
        t0: float,
        t1: float,
        *,
        note: str = "",
    ) -> list[float]:
        """Compute s_phi(q, (f_{i-1}, f_i)) for transition-view candidates."""
        pairs = [(find_predecessor_frame(dense_frames, frame), frame) for frame in candidate_frames]
        return self.score_pair_tuples(query, pairs, t0, t1, note=note)

    def score_pair_tuples(
        self,
        query: str,
        pair_tuples: Sequence[tuple[dict[str, Any], dict[str, Any]]],
        t0: float,
        t1: float,
        *,
        note: str = "",
    ) -> list[float]:
        """Compute s_phi(q, (prev_f, curr_f)) for explicit before-and-after pairs."""
        messages = [
            make_transition_pair_message(query, prev_f, curr_f, t0, t1, note=note)
            for prev_f, curr_f in pair_tuples
        ]
        return self._score_messages(messages, max_pixels=self.pair_pixels, batch_size=self.pair_batch_size)

    def score_candidates(
        self,
        *,
        view: str,
        query: str,
        dense_frames: Sequence[dict[str, Any]],
        candidate_frames: Sequence[dict[str, Any]],
        note: str = "",
    ) -> list[float]:
        """Score candidates according to the requested inspection view."""
        if not candidate_frames:
            return []
        t0 = float(dense_frames[0]["time"])
        t1 = float(dense_frames[-1]["time"])
        if view == "transition" and len(dense_frames) >= 2:
            return self.score_transition_pairs(query, dense_frames, candidate_frames, t0, t1, note=note)
        return self.score_single_frames(query, candidate_frames, t0, t1, note=note)
