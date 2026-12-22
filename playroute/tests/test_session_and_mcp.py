"""Unit tests for PlayRouteSession, local HTTP server/client, and stdio MCP server."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from playroute.config import PlayRouteConfig
from playroute.mcp_server import PlayRouteMCPHandler, serve_stdio
from playroute.server import PlayRouteHTTPClient, PlayRouteHTTPServer
from playroute.session import PlayRouteSession


class _StubVideoReader:
    """Deterministic frame generator so CPU tests run without ffmpeg installed."""

    def __init__(self, duration: float = 4.0) -> None:
        self.duration = duration

    def probe(self, video_path: str | Path) -> float:
        return self.duration

    def decode_frame(self, video_path: str | Path, seconds: float, out_path: str | Path) -> Path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        seed = int(round(seconds * 20)) % 200
        arr = np.full((90, 160, 3), 20 + seed, dtype=np.uint8)
        arr[0:22, 0:40, 0] = (seed * 3) % 255
        Image.fromarray(arr).save(out, format="PNG")
        return out


class _StubRuntimeModel:
    def __init__(self) -> None:
        self._version = 0

    def policy_hash(self) -> str:
        return f"{self._version:064x}"

    def reset_routers(self) -> str:
        self._version = 0
        return self.policy_hash()


class _StubScorer:
    def __init__(self, runtime_model: _StubRuntimeModel) -> None:
        self.runtime_model = runtime_model

    def score_candidates(self, *, view, query, dense_frames, candidate_frames, note=""):
        return [float(len(candidate_frames) - idx) for idx in range(len(candidate_frames))]


class _RecordingAdapter:
    def __init__(self, runtime_model: _StubRuntimeModel, warmup_min: int = 2) -> None:
        self.runtime_model = runtime_model
        self.warmup_min = warmup_min
        self.buffer: list[dict] = []
        self.seen_requests: set[str] = set()
        self.steps = 0
        self.events: list[dict] = []

    def add_feedback_and_maybe_step(self, **kwargs):
        self.events.append(kwargs)
        rid = kwargs["request_id"]
        if rid not in self.seen_requests:
            self.seen_requests.add(rid)
            self.buffer.append(kwargs)
        if len(self.buffer) < self.warmup_min:
            return {
                "updated": False,
                "reason": f"warmup_buffering_{len(self.buffer)}_of_{self.warmup_min}",
                "buffer_size": len(self.buffer),
                "policy_hash": self.runtime_model.policy_hash(),
            }
        self.steps += 1
        self.runtime_model._version += 1
        return {
            "updated": True,
            "step": self.steps,
            "buffer_size": len(self.buffer),
            "policy_hash": self.runtime_model.policy_hash(),
        }

    def reset_task(self):
        self.buffer.clear()
        self.seen_requests.clear()
        self.steps = 0
        return {
            "reset": True,
            "policy_hash": self.runtime_model.reset_routers(),
            "buffer_size": 0,
            "steps": 0,
        }


class TestSessionHTTPAndMCP(unittest.TestCase):
    def _make_session(self, tmp: Path) -> tuple[PlayRouteSession, _RecordingAdapter, Path, Path]:
        rec_dir = tmp / "recordings"
        rec_dir.mkdir(parents=True, exist_ok=True)
        v1 = rec_dir / "build_v1.mp4"
        v2 = rec_dir / "build_v2.mp4"
        v1.write_bytes(b"fake-playtest-recording-v1")
        v2.write_bytes(b"fake-playtest-recording-v2")

        rt = _StubRuntimeModel()
        adapter = _RecordingAdapter(rt, warmup_min=2)
        session = PlayRouteSession(
            scorer=_StubScorer(rt),
            adapter=adapter,
            config=PlayRouteConfig(warmup_min=2),
            work_dir=tmp / "work",
            video_reader=_StubVideoReader(duration=4.0),
        )
        return session, adapter, v1, v2

    def test_session_lifecycle_feedback_new_recording_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            session, adapter, v1, v2 = self._make_session(Path(tmp))
            try:
                # 1. Inspect v1 -> returns frames and records H^vis for v1
                r1 = session.inspect_video(v1, "Check HUD", view="detail", start=0.0, end=2.0)
                self.assertGreaterEqual(r1["delivered_count"], 1)
                first_times = {f["time"] for f in r1["frames"]}

                # 2. Second inspect on same interval of v1 excludes previously shown frames
                r1_next = session.inspect_video(v1, "Check HUD again", view="detail", start=0.0, end=2.0)
                second_times = {f["time"] for f in r1_next["frames"]}
                self.assertTrue(first_times.isdisjoint(second_times))

                # 3. Zoom feedback on r1 (warmup 1 of 2)
                zoom = session.zoom_frame(
                    frame_sha256=r1["frames"][0]["sha256"],
                    box=[0.0, 0.0, 0.5, 0.5],
                    reason="Read score",
                )
                self.assertTrue(Path(zoom["crop_path"]).is_file())
                self.assertFalse(zoom["adaptation"]["updated"])

                # 4. New recording v2 after code repair starts with fresh H^vis while preserving B_t
                r2 = session.inspect_video(v2, "Check transition", view="transition", start=0.0, end=2.0)
                self.assertIn(0.0, {f["time"] for f in r2["frames"]})

                # 5. Exact rescue on v2 for an omitted timestamp inside [0.0, 2.0] triggers update (2 of 2)
                omitted = next(t for t in (0.5, 0.75, 1.0, 1.25, 1.5, 1.75) if t not in {f["time"] for f in r2["frames"]})
                exact = session.exact_frames(v2, [omitted], reason="Missed transition frame")
                self.assertIsNotNone(exact["adaptation"])
                self.assertTrue(exact["adaptation"]["updated"])
                self.assertEqual(adapter.events[-1]["view"], "transition")
                self.assertIsNotNone(adapter.events[-1]["pos_prev_frames"])

                # 6. Citing >=3 frames marks ALL cited frames positive so none leak into neg_frames
                r2_check = session.inspect_video(v2, "Check 3 citations", view="detail", start=2.0, end=4.0)
                dense_shas = [f["sha256"] for f in session._inspections_by_id[r2_check["request_id"]]["candidates"][:3]]
                cite = session.record_citations(request_id=r2_check["request_id"], frame_shas=dense_shas)
                self.assertTrue(cite["updated"])
                neg_shas = {f["sha256"] for f in adapter.events[-1]["neg_frames"]}
                self.assertTrue(neg_shas.isdisjoint(set(dense_shas)))

                # 7. Task reset restores phi_0 and clears H^vis + buffer
                reset = session.reset_task()
                self.assertTrue(reset["reset"])
                self.assertEqual(reset["policy_hash"], "0" * 64)
                r1_after_reset = session.inspect_video(v1, "Fresh task check", view="detail", start=0.0, end=2.0)
                self.assertEqual(r1_after_reset["frames"][0]["time"], 0.0)
            finally:
                session.close()

    def test_http_server_and_stdio_mcp_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            session, _adapter, _v1, _v2 = self._make_session(root)
            server = PlayRouteHTTPServer(session, host="127.0.0.1", port=0, token="secret-token")
            server.start_background()
            try:
                # Unauthorized client fails
                bad_client = PlayRouteHTTPClient(server.url, token="wrong")
                with self.assertRaises(RuntimeError):
                    bad_client.health()

                client = PlayRouteHTTPClient(server.url, token="secret-token")
                health = client.health()
                self.assertTrue(health["ok"])

                handler = PlayRouteMCPHandler(
                    client,
                    recordings_dir=root / "recordings",
                    video_reader=_StubVideoReader(duration=4.0),
                )

                # Drive stdio JSON-RPC directly
                req_init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
                req_tools = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
                req_list = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_videos", "arguments": {}}}

                stdin = io.StringIO("\n".join(json.dumps(r) for r in (req_init, req_tools, req_list)) + "\n")
                stdout = io.StringIO()
                serve_stdio(handler, stdin=stdin, stdout=stdout)

                responses = [json.loads(line) for line in stdout.getvalue().splitlines()]
                self.assertEqual(len(responses), 3)
                tool_names = [t["name"] for t in responses[1]["result"]["tools"]]
                self.assertEqual(
                    tool_names,
                    ["list_videos", "inspect_video", "exact_frames", "zoom_frame", "record_citations", "reset_task"],
                )
                videos = json.loads(responses[2]["result"]["content"][0]["text"])["videos"]
                self.assertEqual(len(videos), 2)
                vid = videos[0]["video_id"]

                # Call inspect_video via MCP -> returns JSON metadata + inline PNG image blocks
                insp = handler.call_tool(
                    "inspect_video",
                    {"video_id": vid, "query": "Check title screen", "view": "detail", "start": 0.0, "end": 2.0},
                )
                self.assertFalse(insp["isError"])
                self.assertTrue(any(block["type"] == "image" for block in insp["content"]))
                meta = json.loads(insp["content"][0]["text"])

                # Call zoom_frame via MCP -> returns inline cropped PNG
                zm = handler.call_tool(
                    "zoom_frame",
                    {"frame_sha256": meta["frames"][0]["sha256"], "box": [0.1, 0.1, 0.6, 0.6], "reason": "Read label"},
                )
                self.assertFalse(zm["isError"])
                self.assertTrue(any(block["type"] == "image" for block in zm["content"]))

                # Call reset_task via MCP
                rst = handler.call_tool("reset_task", {})
                self.assertFalse(rst["isError"])
                self.assertTrue(json.loads(rst["content"][0]["text"])["reset"])
            finally:
                server.close()
                session.close()


if __name__ == "__main__":
    unittest.main()
