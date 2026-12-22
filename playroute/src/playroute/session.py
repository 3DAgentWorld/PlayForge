"""High-level within-task PlayRoute inspection and adaptation session."""
from __future__ import annotations

import hashlib
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from .adaptation import RouterAdaptationController
from .config import PlayRouteConfig, VALID_VIEWS
from .prescreen import compute_visual_arrays, prescreen_candidates
from .scorer import PlayRouteScorer, find_predecessor_frame
from .selection import deliver_frames, select_candidate_indices
from .video import VideoReader, crop_zoom_frame, dense_timestamps, sha256_file


class PlayRouteSession:
    """Orchestrates PlayRoute across inspections of a single task.

    Responsibilities:
    - Tracks previously shown frames H_t^vis per recording (cleared automatically for
      each new recording after code repair, while preserving B_t and router weights phi_t).
    - Runs prescreening, view-aware scoring, centered marginal-gain dynamic stopping,
      and chronological frame delivery (with transition neighbor expansion).
    - Converts zoom_frame, exact_frames rescues, and repair-plan citations into
      within-task router adaptation steps.
    - Resets router weights phi <- phi_0, preference buffer B, optimizer state, and
      viewed-frame sets cleanly at task boundaries via ``reset_task()``.
    """

    def __init__(
        self,
        *,
        model: Any | None = None,
        scorer: Any | None = None,
        adapter: Any | None = None,
        config: PlayRouteConfig | None = None,
        work_dir: str | Path | None = None,
        video_reader: VideoReader | None = None,
    ) -> None:
        self.config = config or PlayRouteConfig()
        self.config.validate()

        if scorer is None:
            if model is None:
                raise ValueError("provide either model or scorer")
            scorer = PlayRouteScorer(model, self.config)
        self.scorer = scorer
        self.runtime_model = scorer.runtime_model
        self.adapter = adapter or RouterAdaptationController(scorer, self.config)
        self.reader = video_reader or VideoReader(self.config.ffmpeg, self.config.ffprobe)

        if work_dir is None:
            self._temp_dir = tempfile.TemporaryDirectory(prefix="playroute-")
            self.work_dir = Path(self._temp_dir.name)
        else:
            self._temp_dir = None
            self.work_dir = Path(work_dir).resolve()
            self.work_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._seen_times_by_video: dict[str, set[float]] = {}
        self._inspections_by_id: dict[str, dict[str, Any]] = {}
        self._last_inspection_by_video: dict[str, str] = {}
        self._delivered_by_sha: dict[str, dict[str, Any]] = {}
        self._video_sha_cache: dict[str, tuple[int, int, str]] = {}

    def close(self) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def _video_sha256(self, video_path: Path) -> str:
        resolved = str(video_path.resolve())
        stat = video_path.stat()
        cached = self._video_sha_cache.get(resolved)
        if cached is not None and cached[0] == stat.st_size and cached[1] == stat.st_mtime_ns:
            return cached[2]
        digest = sha256_file(video_path)
        self._video_sha_cache[resolved] = (stat.st_size, stat.st_mtime_ns, digest)
        return digest

    def _prepare_dense_frames(
        self,
        *,
        video_path: Path,
        video_sha: str,
        lo: float,
        hi: float,
        view: str,
        out_dir: Path,
        preextracted_frames: Sequence[dict[str, Any]] | None = None,
    ) -> tuple[list[dict[str, Any]], Any]:
        tol = self.config.time_tolerance
        specs: list[tuple[Path, str, float]] = []

        if preextracted_frames is not None:
            in_window = [
                f for f in preextracted_frames if (lo - tol) <= float(f["time"]) <= (hi + tol)
            ]
            if len(in_window) > self.config.max_dense_frames:
                step_idxs = [
                    round(i * (len(in_window) - 1) / (self.config.max_dense_frames - 1))
                    for i in range(self.config.max_dense_frames)
                ]
                in_window = [in_window[idx] for idx in step_idxs]
            for row in sorted(in_window, key=lambda f: float(f["time"])):
                specs.append((Path(row["path"]).resolve(), video_sha, float(row["time"])))
        else:
            times = dense_timestamps(
                lo,
                hi,
                view,
                max_frames=self.config.max_dense_frames,
                fps=self.config.dense_fps,
            )
            for idx, timestamp in enumerate(times):
                frame_path = out_dir / f"dense-{idx:03d}.png"
                self.reader.decode_frame(video_path, timestamp, frame_path)
                specs.append((frame_path, video_sha, float(timestamp)))

        dense, sim_mat, _block_diff = compute_visual_arrays(specs, sim_decay=self.config.sim_decay)
        return dense, sim_mat

    def inspect_video(
        self,
        video_path: str | Path,
        query: str,
        *,
        view: str = "detail",
        start: float | None = None,
        end: float | None = None,
        note: str = "",
        max_frames: int | None = None,
        preextracted_frames: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Select visual evidence frames from ``video_path`` for ``query`` under current router phi_{t-1}."""
        if view not in VALID_VIEWS:
            raise ValueError(f"view must be one of {VALID_VIEWS}")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")

        vpath = Path(video_path).resolve()
        if not vpath.is_file():
            raise FileNotFoundError(f"recording not found: {vpath}")

        with self._lock:
            started = time.perf_counter()
            video_sha = self._video_sha256(vpath)
            duration = (
                max(float(f["time"]) for f in preextracted_frames) + 0.25
                if preextracted_frames
                else self.reader.probe(vpath)
            )
            lo = 0.0 if start is None else float(start)
            hi = duration if end is None else min(float(end), duration)
            if not (0.0 <= lo < hi <= duration + 0.02):
                raise ValueError(f"inspection interval [{lo}, {hi}] outside recording duration {duration:.3f}s")

            k_max = self.config.k_max if max_frames is None else int(max_frames)
            if not (self.config.k_min <= k_max <= self.config.max_agent_frames):
                raise ValueError(
                    f"max_frames must be between {self.config.k_min} and {self.config.max_agent_frames}"
                )

            request_id = uuid.uuid4().hex
            req_dir = self.work_dir / "inspections" / request_id
            req_dir.mkdir(parents=True, exist_ok=True)

            dense, full_sim = self._prepare_dense_frames(
                video_path=vpath,
                video_sha=video_sha,
                lo=lo,
                hi=hi,
                view=view,
                out_dir=req_dir,
                preextracted_frames=preextracted_frames,
            )
            seen_times = sorted(self._seen_times_by_video.setdefault(video_sha, set()))
            tol = self.config.time_tolerance
            unseen = [
                frame
                for frame in dense
                if all(abs(float(frame["time"]) - t) > tol for t in seen_times)
            ]
            if not unseen:
                raise ValueError(
                    "all dense frames in this interval have already been viewed; choose another interval or call exact_frames"
                )

            candidates = prescreen_candidates(
                unseen,
                limit=self.config.candidate_limit,
                novelty_weight=self.config.novelty_weight,
            )
            id_to_dense_idx = {frame["id"]: idx for idx, frame in enumerate(dense)}
            cand_dense_idxs = [id_to_dense_idx[frame["id"]] for frame in candidates]
            cand_sim = full_sim[cand_dense_idxs][:, cand_dense_idxs]
            cand_block_diff = [float(frame["block_diff"]) for frame in candidates]

            effective_cap = min(k_max, len(candidates))
            if len(candidates) <= min(self.config.k_min, effective_cap):
                scores = [0.0] * len(candidates)
                selected_idxs = list(range(len(candidates)))
            else:
                scores = self.scorer.score_candidates(
                    view=view,
                    query=query.strip(),
                    dense_frames=dense,
                    candidate_frames=candidates,
                    note=note.strip(),
                )
                selected_idxs = select_candidate_indices(
                    view,
                    scores,
                    cand_sim,
                    cand_block_diff,
                    config=self.config,
                    k_min=self.config.k_min,
                    k_max=effective_cap,
                )

            delivered = deliver_frames(
                view=view,
                candidate_frames=candidates,
                selected_indices=selected_idxs,
                dense_frames=dense,
                seen_times=seen_times,
                k_max=effective_cap,
                companion_change_floor=self.config.companion_change_floor,
                time_tolerance=tol,
            )

            # Update per-recording viewed-frame set H_t^vis
            for frame in delivered:
                self._seen_times_by_video[video_sha].add(float(frame["time"]))
                self._delivered_by_sha[frame["sha256"]] = {
                    **frame,
                    "source_request_id": request_id,
                    "video_sha256": video_sha,
                }

            score_by_id = {candidates[idx]["id"]: float(scores[idx]) for idx in range(len(candidates))}
            record = {
                "request_id": request_id,
                "query": query.strip(),
                "note": note.strip(),
                "view": view,
                "lo": lo,
                "hi": hi,
                "video_path": str(vpath),
                "video_sha256": video_sha,
                "dense": dense,
                "candidates": candidates,
                "scores": [float(s) for s in scores],
                "delivered_shas": [frame["sha256"] for frame in delivered],
                "confirmed_pos_shas": set(),
                "rescued_by_sha": {},
            }
            self._inspections_by_id[request_id] = record
            self._last_inspection_by_video[video_sha] = request_id

            return {
                "request_id": request_id,
                "video_sha256": video_sha,
                "view": view,
                "start": lo,
                "end": hi,
                "candidate_count": len(candidates),
                "delivered_count": len(delivered),
                "policy_hash": self.runtime_model.policy_hash(),
                "wall_seconds": round(time.perf_counter() - started, 3),
                "frames": [
                    {
                        "id": frame["id"],
                        "time": float(frame["time"]),
                        "sha256": frame["sha256"],
                        "path": frame["path"],
                        "score": round(score_by_id[frame["id"]], 4) if frame["id"] in score_by_id else None,
                    }
                    for frame in delivered
                ],
            }

    def _apply_feedback(
        self,
        *,
        request_id: str,
        positive_frames: list[dict[str, Any]],
        kind: str,
    ) -> dict[str, Any]:
        record = self._inspections_by_id.get(request_id)
        if record is None or not positive_frames:
            return {
                "updated": False,
                "reason": "unmatched_request_or_empty_positives",
                "kind": kind,
                "policy_hash": self.runtime_model.policy_hash(),
            }

        dedup_pos: list[dict[str, Any]] = []
        seen_pos_shas: set[str] = set()
        for frame in positive_frames:
            sha = frame["sha256"]
            if sha not in seen_pos_shas:
                dedup_pos.append(frame)
                seen_pos_shas.add(sha)
        if not dedup_pos:
            return {
                "updated": False,
                "reason": "unmatched_request_or_empty_positives",
                "kind": kind,
                "policy_hash": self.runtime_model.policy_hash(),
            }

        # Mark ALL referenced positives before truncation so excess positives can never be sampled as negatives
        record["confirmed_pos_shas"].update(seen_pos_shas)
        pos = dedup_pos[: self.config.max_pos_per_query]

        candidates = record["candidates"]
        scores = record["scores"]
        neg_ranked = sorted(
            [
                (scores[idx], candidates[idx])
                for idx in range(len(candidates))
                if candidates[idx]["sha256"] not in record["confirmed_pos_shas"]
            ],
            key=lambda pair: -pair[0],
        )
        neg = [pair[1] for pair in neg_ranked[: self.config.max_neg_per_query]]
        already_buffered = request_id in getattr(self.adapter, "buffer_by_request", {})
        if not neg and not already_buffered:
            return {
                "updated": False,
                "reason": "no_unreferenced_negatives",
                "kind": kind,
                "policy_hash": self.runtime_model.policy_hash(),
            }

        dense = record["dense"]
        t0, t1 = float(dense[0]["time"]), float(dense[-1]["time"])
        pos_prev = neg_prev = None
        if record["view"] == "transition" and len(dense) >= 2:
            pos_prev = [find_predecessor_frame(dense, frame) for frame in pos]
            neg_prev = [find_predecessor_frame(dense, frame) for frame in neg]

        adm_kwargs: dict[str, Any] = {}
        if "confirmed_pos_shas" in getattr(self.adapter.add_feedback_and_maybe_step, "__code__", None).co_varnames:
            adm_kwargs["confirmed_pos_shas"] = set(record["confirmed_pos_shas"])

        receipt = self.adapter.add_feedback_and_maybe_step(
            request_id=request_id,
            query=record["query"],
            pos_frames=pos,
            neg_frames=neg,
            t0=t0,
            t1=t1,
            view=record["view"],
            pos_prev_frames=pos_prev,
            neg_prev_frames=neg_prev,
            note=record["note"],
            **adm_kwargs,
        )
        return dict(receipt, kind=kind, request_id=request_id)

    def zoom_frame(
        self,
        *,
        frame_sha256: str,
        box: list[float] | tuple[float, float, float, float],
        reason: str = "",
    ) -> dict[str, Any]:
        """Magnify a region of a delivered frame and record positive zoom feedback."""
        with self._lock:
            parent = self._delivered_by_sha.get(frame_sha256)
            if parent is None:
                raise ValueError(f"unknown frame_sha256; zoom_frame requires a previously delivered frame")

            crop_out = self.work_dir / "crops" / f"crop-{uuid.uuid4().hex[:16]}.png"
            crop = crop_zoom_frame(parent["path"], box, crop_out)
            src_rid = parent.get("source_request_id")
            if src_rid:
                adaptation = self._apply_feedback(
                    request_id=src_rid,
                    positive_frames=[parent],
                    kind="zoom_positive",
                )
            else:
                adaptation = {
                    "updated": False,
                    "reason": "no_source_inspection",
                    "kind": "zoom_positive",
                    "policy_hash": self.runtime_model.policy_hash(),
                }
            return {
                "parent_sha256": parent["sha256"],
                "parent_time": float(parent["time"]),
                "source_request_id": parent["source_request_id"],
                "crop_path": crop["path"],
                "crop_sha256": crop["sha256"],
                "crop_box": crop["crop_box"],
                "reason": reason,
                "adaptation": adaptation,
            }

    def exact_frames(
        self,
        video_path: str | Path,
        times: Sequence[float],
        *,
        reason: str = "",
        preextracted_frames: Sequence[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Decode exact timestamps; record rescue feedback for frames omitted by the last inspection."""
        if not times or not (1 <= len(times) <= 12):
            raise ValueError("times must contain between 1 and 12 timestamps")

        vpath = Path(video_path).resolve()
        if not vpath.is_file():
            raise FileNotFoundError(f"recording not found: {vpath}")

        with self._lock:
            video_sha = self._video_sha256(vpath)
            duration = (
                max(float(f["time"]) for f in preextracted_frames) + 0.25
                if preextracted_frames
                else self.reader.probe(vpath)
            )
            req_times = sorted(set(float(t) for t in times))
            if any(not (0.0 <= t < duration) for t in req_times):
                raise ValueError(f"all timestamps must satisfy 0 <= t < duration ({duration:.3f}s)")

            request_id = uuid.uuid4().hex
            req_dir = self.work_dir / "exact" / request_id
            req_dir.mkdir(parents=True, exist_ok=True)

            decoded_frames: list[dict[str, Any]] = []
            for idx, timestamp in enumerate(req_times):
                if preextracted_frames:
                    hit = min(preextracted_frames, key=lambda f: abs(float(f["time"]) - timestamp))
                    fpath = Path(hit["path"]).resolve()
                    ftime = float(hit["time"])
                else:
                    fpath = req_dir / f"exact-{idx:03d}.png"
                    self.reader.decode_frame(vpath, timestamp, fpath)
                    ftime = timestamp
                sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
                entry = {
                    "id": f"e{idx:05d}",
                    "time": ftime,
                    "sha256": sha,
                    "path": str(fpath),
                    "video_sha256": video_sha,
                }
                decoded_frames.append(entry)
                self._seen_times_by_video.setdefault(video_sha, set()).add(ftime)

            adaptation = None
            last_rid = self._last_inspection_by_video.get(video_sha)
            if last_rid is not None:
                prev = self._inspections_by_id[last_rid]
                prev_delivered = set(prev["delivered_shas"])
                dense_by_sha = {frame["sha256"]: frame for frame in prev["dense"]}
                rescued: list[dict[str, Any]] = []
                seen_rescue: set[str] = set()
                for frame in decoded_frames:
                    sha = frame["sha256"]
                    in_prev_window = prev["lo"] - 1e-3 <= float(frame["time"]) <= prev["hi"] + 1e-3
                    if sha not in self._delivered_by_sha:
                        self._delivered_by_sha[sha] = {
                            **frame,
                            "source_request_id": last_rid if in_prev_window else None,
                        }
                    if sha in prev_delivered or sha in seen_rescue or not in_prev_window:
                        continue
                    resolved = dense_by_sha.get(sha, frame)
                    prev["rescued_by_sha"][sha] = resolved
                    rescued.append(resolved)
                    seen_rescue.add(sha)
                if rescued:
                    adaptation = self._apply_feedback(
                        request_id=last_rid,
                        positive_frames=rescued,
                        kind="exact_rescue",
                    )
            else:
                for frame in decoded_frames:
                    self._delivered_by_sha.setdefault(
                        frame["sha256"], {**frame, "source_request_id": None}
                    )

            return {
                "request_id": request_id,
                "video_sha256": video_sha,
                "reason": reason,
                "frames": [
                    {"id": f["id"], "time": f["time"], "sha256": f["sha256"], "path": f["path"]}
                    for f in decoded_frames
                ],
                "adaptation": adaptation,
            }

    def record_citations(self, *, request_id: str, frame_shas: Sequence[str]) -> dict[str, Any]:
        """Record frames cited in a repair plan as positive feedback for ``request_id``."""
        with self._lock:
            record = self._inspections_by_id.get(request_id)
            if record is None:
                raise ValueError(f"unknown request_id: {request_id}")
            dense_by_sha = {frame["sha256"]: frame for frame in record["dense"]}
            rescued_by_sha = record.get("rescued_by_sha", {})
            positives = [
                dense_by_sha[sha] if sha in dense_by_sha else rescued_by_sha[sha]
                for sha in frame_shas
                if sha in dense_by_sha or sha in rescued_by_sha
            ]
            return self._apply_feedback(
                request_id=request_id,
                positive_frames=positives,
                kind="plan_citation",
            )

    def clear_recording_history(self, video_path: str | Path | None = None) -> None:
        """Clear viewed-frame history H_t^vis without touching router weights or buffer B_t."""
        with self._lock:
            if video_path is None:
                self._seen_times_by_video.clear()
            else:
                sha = self._video_sha256(Path(video_path).resolve())
                self._seen_times_by_video.pop(sha, None)

    def reset_task(self) -> dict[str, Any]:
        """Reset all within-task state at task completion: phi <- phi_0, B <- {}, H^vis <- {}."""
        with self._lock:
            result = self.adapter.reset_task()
            self._seen_times_by_video.clear()
            self._inspections_by_id.clear()
            self._last_inspection_by_video.clear()
            self._delivered_by_sha.clear()
            return result
