"""Minimal end-to-end Python API example for running PlayRoute on one task."""
from __future__ import annotations

import argparse
import json

from playroute import PlayRouteConfig, PlayRouteModel, PlayRouteSession


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a PlayRoute inspection and adaptation sequence.")
    parser.add_argument("--model-path", required=True, help="Path to local Qwen3.6-35B-A3B weights.")
    parser.add_argument("--video", required=True, help="Path to a playtest recording (.mp4).")
    parser.add_argument("--device", default="cuda:0", help="Single CUDA device (ignored if --layer-devices is set).")
    parser.add_argument("--layer-devices", nargs=2, default=None, help="Optional two-GPU split, e.g. cuda:0 cuda:1.")
    args = parser.parse_args()

    config = PlayRouteConfig(
        model_path=args.model_path,
        device=args.device,
        layer_devices=tuple(args.layer_devices) if args.layer_devices else None,
    )
    model = PlayRouteModel.from_pretrained(config)
    session = PlayRouteSession(model=model, config=config)

    try:
        # 1. Overview inspection
        ov = session.inspect_video(
            video_path=args.video,
            query="How does the gameplay loop progress from title screen to active play?",
            view="overview",
        )
        print("Overview inspection:", json.dumps(ov, indent=2))

        # 2. Detail inspection + zoom feedback
        det = session.inspect_video(
            video_path=args.video,
            query="Is the HUD health or score display clearly readable?",
            view="detail",
        )
        if det["frames"]:
            crop = session.zoom_frame(
                frame_sha256=det["frames"][0]["sha256"],
                box=[0.0, 0.0, 0.4, 0.25],
                reason="Inspect top-left HUD details",
            )
            print("Zoom feedback receipt:", json.dumps(crop["adaptation"], indent=2))

        # 3. Transition inspection + citation feedback
        tr = session.inspect_video(
            video_path=args.video,
            query="Does player action trigger an observable state change?",
            view="transition",
        )
        if tr["frames"]:
            cite = session.record_citations(
                request_id=tr["request_id"],
                frame_shas=[tr["frames"][-1]["sha256"]],
            )
            print("Citation feedback receipt:", json.dumps(cite, indent=2))

        # 4. Task-end reset: restores router weights to phi_0 and clears task state
        reset = session.reset_task()
        print("Task reset:", json.dumps(reset, indent=2))
    finally:
        session.close()


if __name__ == "__main__":
    main()
