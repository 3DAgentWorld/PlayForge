"""Unified command-line interface for running PlayRoute."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from .config import VALID_VIEWS
from .mcp_server import main as mcp_main
from .model import PlayRouteModel
from .server import PlayRouteHTTPClient, build_config_from_args, main as server_main
from .session import PlayRouteSession


def _open_backend(args: argparse.Namespace) -> tuple[Any, PlayRouteSession | None]:
    if getattr(args, "server_url", None):
        return PlayRouteHTTPClient(args.server_url, token=getattr(args, "token", None)), None
    if not getattr(args, "model_path", None):
        raise SystemExit("error: provide either --server-url or --model-path")
    config = build_config_from_args(args)
    model = PlayRouteModel.from_pretrained(config)
    session = PlayRouteSession(model=model, config=config, work_dir=getattr(args, "work_dir", None))
    return session, session


def _run_inspect(args: argparse.Namespace) -> None:
    backend, owned_session = _open_backend(args)
    try:
        result = backend.inspect_video(
            video_path=args.video,
            query=args.query,
            view=args.view,
            start=args.start,
            end=args.end,
            note=args.note,
            max_frames=args.max_frames,
        )
        if args.output_dir:
            out_dir = Path(args.output_dir).resolve()
            out_dir.mkdir(parents=True, exist_ok=True)
            exported_frames = []
            for idx, frame in enumerate(result["frames"]):
                dst = out_dir / f"{idx:02d}_{frame['id']}_{frame['time']:06.2f}s.png"
                shutil.copy2(frame["path"], dst)
                exported_frames.append({**frame, "path": str(dst)})
            result = {**result, "frames": exported_frames}
            (out_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
    finally:
        if owned_session is not None:
            owned_session.close()


def _run_session(args: argparse.Namespace) -> None:
    plan = json.loads(Path(args.session_file).read_text(encoding="utf-8"))
    steps = plan["steps"] if isinstance(plan, dict) else plan
    base_dir = Path(args.session_file).resolve().parent

    backend, owned_session = _open_backend(args)
    request_refs: dict[str, dict[str, Any]] = {}
    outputs: list[dict[str, Any]] = []

    def resolve_path(raw: str) -> str:
        p = Path(raw)
        return str(p if p.is_absolute() else (base_dir / p).resolve())

    try:
        for idx, step in enumerate(steps):
            action = step["action"]
            if action == "inspect":
                res = backend.inspect_video(
                    video_path=resolve_path(step["video"]),
                    query=step["query"],
                    view=step.get("view", "detail"),
                    start=step.get("start"),
                    end=step.get("end"),
                    note=step.get("note", ""),
                    max_frames=step.get("max_frames"),
                )
                if step.get("save_as"):
                    request_refs[step["save_as"]] = res
            elif action == "zoom":
                frame_sha = step.get("frame_sha256")
                if not frame_sha and step.get("from_inspect"):
                    ref = request_refs[step["from_inspect"]]
                    frame_idx = int(step.get("frame_index", 0))
                    frame_sha = ref["frames"][frame_idx]["sha256"]
                res = backend.zoom_frame(
                    frame_sha256=frame_sha,
                    box=step["box"],
                    reason=step.get("reason", ""),
                )
            elif action == "exact":
                res = backend.exact_frames(
                    video_path=resolve_path(step["video"]),
                    times=step["times"],
                    reason=step.get("reason", ""),
                )
            elif action == "cite":
                req_id = step.get("request_id") or request_refs[step["from_inspect"]]["request_id"]
                shas = step.get("frame_shas")
                if not shas and step.get("from_inspect"):
                    ref = request_refs[step["from_inspect"]]
                    idxs = step.get("frame_indices", [0])
                    shas = [ref["frames"][i]["sha256"] for i in idxs]
                res = backend.record_citations(request_id=req_id, frame_shas=shas)
            elif action == "reset":
                res = backend.reset_task()
            else:
                raise ValueError(f"unsupported session action at step {idx}: {action!r}")

            outputs.append({"step": idx, "action": action, "result": res})

        if args.reset_at_end:
            outputs.append({"step": len(outputs), "action": "reset", "result": backend.reset_task()})

        report = {"steps": outputs}
        if args.output:
            out_path = Path(args.output).resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2))
    finally:
        if owned_session is not None:
            owned_session.close()


def main(argv: list[str] | None = None) -> None:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "serve":
        server_main(args_list[1:])
        return
    if args_list and args_list[0] == "mcp":
        mcp_main(args_list[1:])
        return

    parser = argparse.ArgumentParser(
        prog="playroute",
        description="PlayRoute: Within-Task Router Adaptation for Visual Evidence Selection in Coding Agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Document delegated subcommands in --help
    sub.add_parser("serve", help="Start a persistent local PlayRoute HTTP selector server.")
    sub.add_parser("mcp", help="Start PlayRoute as a stdio MCP server for coding agents.")

    p_inspect = sub.add_parser("inspect", help="Run a single PlayRoute video inspection query.")
    p_inspect.add_argument("--video", required=True, help="Path to playtest recording (.mp4/.mkv/.mov/.webm).")
    p_inspect.add_argument("--query", required=True, help="Diagnostic question to inspect.")
    p_inspect.add_argument("--view", choices=VALID_VIEWS, default="detail")
    p_inspect.add_argument("--start", type=float, default=None)
    p_inspect.add_argument("--end", type=float, default=None)
    p_inspect.add_argument("--note", default="", help="Optional developer hypothesis.")
    p_inspect.add_argument("--max-frames", type=int, default=None)
    p_inspect.add_argument("--output-dir", default=None, help="Directory to export delivered PNGs and result.json.")
    p_inspect.add_argument("--server-url", default=os.environ.get("PLAYROUTE_SERVER_URL"))
    p_inspect.add_argument("--token", default=os.environ.get("PLAYROUTE_TOKEN"))
    p_inspect.add_argument("--work-dir", default=None)
    p_inspect.add_argument("--model-path", default=None)
    p_inspect.add_argument("--device", default="cuda:0")
    p_inspect.add_argument("--layer-devices", nargs=2, metavar=("DEV0", "DEV1"), default=None)
    p_inspect.add_argument("--layer-split", type=int, default=None)
    p_inspect.add_argument("--layer-transfer", choices=("host", "peer"), default="host")
    p_inspect.add_argument("--dtype", choices=("bfloat16", "float16", "float32"), default="bfloat16")
    p_inspect.add_argument("--experts-implementation", default=None)
    p_inspect.add_argument("--fast-linear-attention", action="store_true")
    p_inspect.add_argument("--no-gradient-checkpointing", action="store_true")

    p_sess = sub.add_parser("run-session", help="Execute a within-task JSON inspection and adaptation session.")
    p_sess.add_argument("--session-file", required=True, help="Path to session JSON file.")
    p_sess.add_argument("--output", default=None, help="Optional JSON file path to save session receipts.")
    p_sess.add_argument(
        "--no-reset-at-end",
        dest="reset_at_end",
        action="store_false",
        default=True,
        help="Skip automatic reset_task() after the last step.",
    )
    p_sess.add_argument("--server-url", default=os.environ.get("PLAYROUTE_SERVER_URL"))
    p_sess.add_argument("--token", default=os.environ.get("PLAYROUTE_TOKEN"))
    p_sess.add_argument("--work-dir", default=None)
    p_sess.add_argument("--model-path", default=None)
    p_sess.add_argument("--device", default="cuda:0")
    p_sess.add_argument("--layer-devices", nargs=2, metavar=("DEV0", "DEV1"), default=None)
    p_sess.add_argument("--layer-split", type=int, default=None)
    p_sess.add_argument("--layer-transfer", choices=("host", "peer"), default="host")
    p_sess.add_argument("--dtype", choices=("bfloat16", "float16", "float32"), default="bfloat16")
    p_sess.add_argument("--experts-implementation", default=None)
    p_sess.add_argument("--fast-linear-attention", action="store_true")
    p_sess.add_argument("--no-gradient-checkpointing", action="store_true")

    parsed = parser.parse_args(args_list)
    if parsed.command == "inspect":
        _run_inspect(parsed)
    elif parsed.command == "run-session":
        _run_session(parsed)


if __name__ == "__main__":
    main()
