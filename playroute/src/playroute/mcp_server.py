"""Stdio Model Context Protocol (MCP) server exposing PlayRoute tools to coding agents."""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

from .server import PlayRouteHTTPClient, build_config_from_args
from .video import VideoReader, sha256_file

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm"}

PLAYROUTE_MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_videos",
        "description": (
            "List available playtest recordings with video_id, duration_seconds, and video_sha256. "
            "Call again after recording a new build."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "inspect_video",
        "description": (
            "Inspect a playtest recording for a specific diagnostic question using PlayRoute. "
            "Returns chronologically ordered frames directly as inline images with frame IDs, timestamps, and SHA-256 hashes. "
            "Choose view='detail' for text/HUD/layout, view='transition' for before-and-after state changes, "
            "or view='overview' for broad episode flow."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_id": {"type": "string"},
                "query": {"type": "string"},
                "view": {"type": "string", "enum": ["overview", "detail", "transition"]},
                "start": {"type": "number"},
                "end": {"type": "number"},
                "note": {"type": "string"},
                "max_frames": {"type": "integer", "minimum": 1, "maximum": 8},
            },
            "required": ["video_id", "query", "view"],
            "additionalProperties": False,
        },
    },
    {
        "name": "exact_frames",
        "description": (
            "Deterministic fallback to retrieve frames at exact timestamps (strictly less than duration_seconds). "
            "Returns inline PNG images and records omitted-frame feedback for PlayRoute's within-task router adaptation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_id": {"type": "string"},
                "times": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 1,
                    "maxItems": 12,
                },
                "reason": {"type": "string"},
            },
            "required": ["video_id", "times", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "zoom_frame",
        "description": (
            "Magnify a normalized [left, top, right, bottom] region in [0, 1] of a previously delivered frame "
            "to inspect small HUD text, counters, or fine details. Returns a lossless up-to-3x PNG crop inline."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "frame_sha256": {"type": "string"},
                "box": {
                    "type": "array",
                    "items": {"type": "number"},
                    "minItems": 4,
                    "maxItems": 4,
                },
                "reason": {"type": "string"},
            },
            "required": ["frame_sha256", "box", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "record_citations",
        "description": (
            "Register frame SHA-256 hashes cited in a diagnosis or repair plan as positive feedback "
            "for the originating inspect_video request_id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "request_id": {"type": "string"},
                "frame_shas": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
            },
            "required": ["request_id", "frame_shas"],
            "additionalProperties": False,
        },
    },
    {
        "name": "reset_task",
        "description": (
            "Reset PlayRoute at task completion: restores MoE router weights to phi_0, clears the "
            "within-task preference buffer, clears optimizer state, and clears viewed-frame history."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def _inline_image_block(image_path: str | Path) -> dict[str, Any]:
    raw = Path(image_path).read_bytes()
    return {
        "type": "image",
        "mimeType": "image/png",
        "data": base64.b64encode(raw).decode("ascii"),
    }


class PlayRouteMCPHandler:
    """Routes MCP tool calls to a PlayRouteSession or PlayRouteHTTPClient."""

    def __init__(
        self,
        backend: Any,
        recordings_dir: str | Path,
        *,
        video_reader: VideoReader | None = None,
    ) -> None:
        self.backend = backend
        self.recordings_dir = Path(recordings_dir).resolve()
        self.reader = video_reader or VideoReader()
        self._duration_cache: dict[tuple[str, int, int], tuple[str, float]] = {}

    def catalog(self) -> dict[str, dict[str, Any]]:
        """Discover recordings under ``recordings_dir``."""
        videos: dict[str, dict[str, Any]] = {}
        if not self.recordings_dir.exists():
            return videos

        for path in sorted(self.recordings_dir.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            stat = path.stat()
            cache_key = (str(path), stat.st_size, stat.st_mtime_ns)
            if cache_key in self._duration_cache:
                vsha, duration = self._duration_cache[cache_key]
            else:
                vsha = sha256_file(path)
                duration = self.reader.probe(path)
                self._duration_cache[cache_key] = (vsha, duration)

            rel = path.relative_to(self.recordings_dir).as_posix()
            video_id = f"{path.stem}-{vsha[:8]}"
            videos[video_id] = {
                "video_id": video_id,
                "relative_path": rel,
                "path": str(path),
                "duration_seconds": round(duration, 3),
                "video_sha256": vsha,
            }
        return videos

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "list_videos":
            rows = [
                {k: v for k, v in row.items() if k != "path"}
                for row in self.catalog().values()
            ]
            return {
                "isError": False,
                "content": [{"type": "text", "text": json.dumps({"videos": rows})}],
            }

        if name == "reset_task":
            result = self.backend.reset_task()
            return {
                "isError": False,
                "content": [{"type": "text", "text": json.dumps(result)}],
            }

        if name == "record_citations":
            result = self.backend.record_citations(
                request_id=arguments["request_id"],
                frame_shas=arguments["frame_shas"],
            )
            return {
                "isError": False,
                "content": [{"type": "text", "text": json.dumps(result)}],
            }

        if name == "zoom_frame":
            result = self.backend.zoom_frame(
                frame_sha256=arguments["frame_sha256"],
                box=arguments["box"],
                reason=arguments.get("reason", ""),
            )
            meta = {k: v for k, v in result.items() if k != "crop_path"}
            return {
                "isError": False,
                "content": [
                    {"type": "text", "text": json.dumps(meta)},
                    {
                        "type": "text",
                        "text": f"Zoomed crop of frame at {result['parent_time']:.2f}s box={result['crop_box']}",
                    },
                    _inline_image_block(result["crop_path"]),
                ],
            }

        if name in ("inspect_video", "exact_frames"):
            videos = self.catalog()
            video_id = arguments.get("video_id")
            if video_id not in videos:
                raise ValueError(f"unknown video_id {video_id!r}; call list_videos to refresh")
            video = videos[video_id]

            if name == "inspect_video":
                result = self.backend.inspect_video(
                    video_path=video["path"],
                    query=arguments["query"],
                    view=arguments.get("view", "detail"),
                    start=arguments.get("start"),
                    end=arguments.get("end"),
                    note=arguments.get("note", ""),
                    max_frames=arguments.get("max_frames"),
                )
            else:
                result = self.backend.exact_frames(
                    video_path=video["path"],
                    times=arguments["times"],
                    reason=arguments.get("reason", ""),
                )

            public_frames = [
                {k: v for k, v in frame.items() if k != "path"}
                for frame in result["frames"]
            ]
            meta = {k: v for k, v in result.items() if k != "frames"}
            meta["video_id"] = video_id
            meta["frames"] = public_frames

            content: list[dict[str, Any]] = [{"type": "text", "text": json.dumps(meta)}]
            for frame in result["frames"]:
                content.append(
                    {
                        "type": "text",
                        "text": f"Frame {frame['id']} at {frame['time']:.2f}s (sha256={frame['sha256']})",
                    }
                )
                content.append(_inline_image_block(frame["path"]))
            return {"isError": False, "content": content}

        raise ValueError(f"unknown tool: {name}")

    def dispatch_jsonrpc(self, message: dict[str, Any]) -> dict[str, Any]:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "initialize":
            return {
                "protocolVersion": params.get("protocolVersion", "2025-11-25"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "playroute", "version": "0.1.0"},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": PLAYROUTE_MCP_TOOLS}
        if method == "tools/call":
            try:
                return self.call_tool(params.get("name", ""), params.get("arguments") or {})
            except Exception as exc:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}],
                }
        if method in ("resources/list", "prompts/list"):
            return {method.split("/")[0]: []}
        raise ValueError(f"unsupported MCP method: {method}")


def serve_stdio(
    handler: PlayRouteMCPHandler,
    *,
    stdin: Any = None,
    stdout: Any = None,
) -> None:
    """Serve newline-delimited JSON-RPC 2.0 MCP requests over stdio."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout

    for line in in_stream:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "invalid JSON"}}
            out_stream.write(json.dumps(response, separators=(",", ":")) + "\n")
            out_stream.flush()
            continue

        if "id" not in message:
            continue
        try:
            result = handler.dispatch_jsonrpc(message)
            response = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        except Exception as exc:
            response = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"},
            }
        out_stream.write(json.dumps(response, separators=(",", ":")) + "\n")
        out_stream.flush()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run PlayRoute as a stdio MCP server for coding agents.")
    parser.add_argument(
        "--recordings-dir",
        required=True,
        help="Directory containing playtest recordings (.mp4/.mkv/.mov/.webm).",
    )
    parser.add_argument(
        "--server-url",
        default=os.environ.get("PLAYROUTE_SERVER_URL"),
        help="URL of a running playroute-server (e.g. http://127.0.0.1:8765). If omitted, loads model in-process.",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("PLAYROUTE_TOKEN"),
        help="Optional Bearer token for --server-url (or set PLAYROUTE_TOKEN).",
    )
    parser.add_argument("--work-dir", default=None, help="Working directory for in-process frame decoding.")
    parser.add_argument("--model-path", default=None, help="Local Qwen3.6-35B-A3B directory (in-process mode).")
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--layer-devices", nargs=2, metavar=("DEV0", "DEV1"), default=None)
    parser.add_argument("--layer-split", type=int, default=None)
    parser.add_argument("--layer-transfer", choices=("host", "peer"), default="host")
    parser.add_argument("--dtype", choices=("bfloat16", "float16", "float32"), default="bfloat16")
    parser.add_argument("--experts-implementation", default=None)
    parser.add_argument("--fast-linear-attention", action="store_true")
    parser.add_argument("--no-gradient-checkpointing", action="store_true")
    args = parser.parse_args(argv)

    session = None
    if args.server_url:
        backend: Any = PlayRouteHTTPClient(args.server_url, token=args.token)
    else:
        if not args.model_path:
            parser.error("provide either --server-url or --model-path")
        from .model import PlayRouteModel
        from .session import PlayRouteSession

        config = build_config_from_args(args)
        model = PlayRouteModel.from_pretrained(config)
        session = PlayRouteSession(model=model, config=config, work_dir=args.work_dir)
        backend = session

    handler = PlayRouteMCPHandler(backend, recordings_dir=args.recordings_dir)
    try:
        serve_stdio(handler)
    finally:
        if session is not None:
            session.close()


if __name__ == "__main__":
    main()
