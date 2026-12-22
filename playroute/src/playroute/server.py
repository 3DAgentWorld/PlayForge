"""Local HTTP server and client for keeping the PlayRoute selector resident in GPU memory."""
from __future__ import annotations

import argparse
import json
import os
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import PlayRouteConfig
from .model import PlayRouteModel
from .session import PlayRouteSession


class PlayRouteHTTPServer:
    """Thread-safe local HTTP server wrapping a PlayRouteSession."""

    def __init__(
        self,
        session: PlayRouteSession,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        token: str | None = None,
    ) -> None:
        self.session = session
        self.token = token
        self._lock = threading.Lock()
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def _authorized(self) -> bool:
                if not server_ref.token:
                    return True
                return self.headers.get("Authorization") == f"Bearer {server_ref.token}"

            def _send_json(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                if not self._authorized():
                    self._send_json(403, {"error": "unauthorized"})
                    return
                if self.path == "/health":
                    with server_ref._lock:
                        self._send_json(
                            200,
                            {
                                "ok": True,
                                "policy_hash": server_ref.session.runtime_model.policy_hash(),
                                "buffer_size": len(server_ref.session.adapter.buffer),
                                "steps": server_ref.session.adapter.steps,
                            },
                        )
                    return
                self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:
                if not self._authorized():
                    self._send_json(403, {"error": "unauthorized"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length) if length > 0 else b"{}"
                    body = json.loads(raw.decode("utf-8"))
                    with server_ref._lock:
                        if self.path == "/inspect":
                            result = server_ref.session.inspect_video(
                                video_path=body["video_path"],
                                query=body["query"],
                                view=body.get("view", "detail"),
                                start=body.get("start"),
                                end=body.get("end"),
                                note=body.get("note", ""),
                                max_frames=body.get("max_frames"),
                            )
                        elif self.path == "/exact":
                            result = server_ref.session.exact_frames(
                                video_path=body["video_path"],
                                times=body["times"],
                                reason=body.get("reason", ""),
                            )
                        elif self.path == "/zoom":
                            result = server_ref.session.zoom_frame(
                                frame_sha256=body["frame_sha256"],
                                box=body["box"],
                                reason=body.get("reason", ""),
                            )
                        elif self.path == "/citations":
                            result = server_ref.session.record_citations(
                                request_id=body["request_id"],
                                frame_shas=body["frame_shas"],
                            )
                        elif self.path == "/reset":
                            result = server_ref.session.reset_task()
                        else:
                            self._send_json(404, {"error": f"unknown endpoint: {self.path}"})
                            return
                    self._send_json(200, result)
                except Exception as exc:
                    self._send_json(400, {"error": f"{type(exc).__name__}: {exc}"})

        self.httpd = ThreadingHTTPServer((host, port), Handler)

    @property
    def address(self) -> tuple[str, int]:
        host, port = self.httpd.server_address[:2]
        return str(host), int(port)

    @property
    def url(self) -> str:
        host, port = self.address
        return f"http://{host}:{port}"

    def serve_forever(self) -> None:
        self.httpd.serve_forever()

    def start_background(self) -> threading.Thread:
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        return thread

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class PlayRouteHTTPClient:
    """Lightweight client matching PlayRouteSession methods against a PlayRouteHTTPServer."""

    def __init__(self, base_url: str, *, token: str | None = None, timeout: float = 300.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = float(timeout)

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            try:
                msg = json.loads(err.read().decode("utf-8")).get("error", str(err))
            except Exception:
                msg = str(err)
            raise RuntimeError(msg) from err

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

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
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/inspect",
            {
                "video_path": str(Path(video_path).resolve()),
                "query": query,
                "view": view,
                "start": start,
                "end": end,
                "note": note,
                "max_frames": max_frames,
            },
        )

    def exact_frames(
        self,
        video_path: str | Path,
        times: list[float],
        *,
        reason: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/exact",
            {
                "video_path": str(Path(video_path).resolve()),
                "times": [float(t) for t in times],
                "reason": reason,
            },
        )

    def zoom_frame(
        self,
        *,
        frame_sha256: str,
        box: list[float] | tuple[float, float, float, float],
        reason: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/zoom",
            {"frame_sha256": frame_sha256, "box": [float(v) for v in box], "reason": reason},
        )

    def record_citations(self, *, request_id: str, frame_shas: list[str]) -> dict[str, Any]:
        return self._request(
            "POST",
            "/citations",
            {"request_id": request_id, "frame_shas": list(frame_shas)},
        )

    def reset_task(self) -> dict[str, Any]:
        return self._request("POST", "/reset", {})


def build_config_from_args(args: argparse.Namespace) -> PlayRouteConfig:
    layer_devices = tuple(args.layer_devices) if getattr(args, "layer_devices", None) else None
    return PlayRouteConfig(
        model_path=args.model_path,
        device=args.device,
        layer_devices=layer_devices,
        layer_split=args.layer_split,
        layer_transfer=args.layer_transfer,
        dtype=args.dtype,
        fast_linear_attention=args.fast_linear_attention,
        gradient_checkpointing=not args.no_gradient_checkpointing,
        experts_implementation=args.experts_implementation,
    )


def add_model_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model-path", required=True, help="Local directory containing Qwen3.6-35B-A3B weights.")
    parser.add_argument("--device", default="cuda:0", help="Single-GPU CUDA device (default: cuda:0).")
    parser.add_argument(
        "--layer-devices",
        nargs=2,
        metavar=("DEV0", "DEV1"),
        default=None,
        help="Optional two-GPU layer partition, e.g. --layer-devices cuda:0 cuda:1.",
    )
    parser.add_argument("--layer-split", type=int, default=None, help="Decoder layer split index for two-GPU mode.")
    parser.add_argument(
        "--layer-transfer",
        choices=("host", "peer"),
        default="host",
        help="Activation transfer mode between partitioned GPUs (default: host).",
    )
    parser.add_argument("--dtype", choices=("bfloat16", "float16", "float32"), default="bfloat16")
    parser.add_argument("--experts-implementation", default=None, help="Optional Transformers MoE experts backend.")
    parser.add_argument("--fast-linear-attention", action="store_true", help="Enable local flash-linear-attention ops.")
    parser.add_argument("--no-gradient-checkpointing", action="store_true", help="Disable gradient checkpointing.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run a persistent local PlayRoute HTTP selector server.")
    add_model_arguments(parser)
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    parser.add_argument("--work-dir", default=None, help="Directory for decoded frames and zoom crops.")
    parser.add_argument(
        "--token",
        default=os.environ.get("PLAYROUTE_TOKEN"),
        help="Optional Bearer token (or set PLAYROUTE_TOKEN).",
    )
    args = parser.parse_args(argv)

    config = build_config_from_args(args)
    model = PlayRouteModel.from_pretrained(config)
    session = PlayRouteSession(model=model, config=config, work_dir=args.work_dir)
    server = PlayRouteHTTPServer(session, host=args.host, port=args.port, token=args.token)
    summary = model.trainable_parameter_summary()
    print(
        json.dumps(
            {
                "status": "ready",
                "url": server.url,
                "policy_hash": model.policy_hash(),
                "router_tensors": summary["router_tensors"],
                "trainable_parameters": summary["trainable_parameters"],
                "trainable_ratio": round(summary["trainable_ratio"], 6),
            }
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
        session.close()


if __name__ == "__main__":
    main()
