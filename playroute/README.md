# PlayRoute

Code for **PlayRoute: Within-Task Router Adaptation for Visual Evidence Selection in Coding Agents**.

## Install

Requires Python >= 3.10, `ffmpeg`/`ffprobe` on `PATH`, and a local `Qwen/Qwen3.6-35B-A3B` checkpoint (fits on one 80GB+ GPU or two 48GB GPUs).

```bash
pip install -e ".[model]"
```

For CPU tests without loading the 35B model:

```bash
pip install -e ".[dev]"
pytest
```

## Usage

### MCP server for a coding agent

Start the local selector server once so the model stays in GPU memory across agent turns:

```bash
playroute serve \
  --model-path /path/to/Qwen3.6-35B-A3B \
  --layer-devices cuda:0 cuda:1 \
  --host 127.0.0.1 \
  --port 8765
```

For a single GPU, pass `--device cuda:0` instead of `--layer-devices`.

Point your MCP client at `playroute-mcp` (see `examples/mcp_config.json`):

```json
{
  "mcpServers": {
    "playroute": {
      "command": "playroute-mcp",
      "args": [
        "--recordings-dir", "/path/to/playtest-recordings",
        "--server-url", "http://127.0.0.1:8765"
      ]
    }
  }
}
```

To run in a single process without `playroute serve`, pass `--model-path` directly to `playroute-mcp`. A sample prompt for the coding agent is in `examples/agent_instructions.md`.

Exposed MCP tools:

- `list_videos`: list recordings under `--recordings-dir` (`video_id`, duration, `video_sha256`).
- `inspect_video`: select frames for `view` in `{detail, transition, overview}` and return PNGs inline.
- `exact_frames`: fetch exact timestamps; omitted frames inside the last inspection window record rescue feedback.
- `zoom_frame`: crop and magnify a delivered frame up to 3x; records positive feedback for its source query.
- `record_citations`: register frame hashes cited in a repair plan as positive feedback.
- `reset_task`: restore router weights to $\phi_0$ and clear buffer, optimizer state, and viewed-frame history.

### CLI

Inspect one video:

```bash
playroute inspect \
  --server-url http://127.0.0.1:8765 \
  --video /path/to/playtest.mp4 \
  --query "Did recruiting the crew add a ship to the fleet?" \
  --view transition \
  --start 5.0 \
  --end 12.0 \
  --output-dir ./inspect_out
```

Run a multi-step within-task session (`examples/session_example.json`):

```bash
playroute run-session \
  --server-url http://127.0.0.1:8765 \
  --session-file examples/session_example.json \
  --output ./session_receipts.json
```

Both commands also accept `--model-path` directly.

### Python API

```python
from playroute import PlayRouteConfig, PlayRouteModel, PlayRouteSession

config = PlayRouteConfig(
    model_path="/path/to/Qwen3.6-35B-A3B",
    layer_devices=("cuda:0", "cuda:1"),
)
model = PlayRouteModel.from_pretrained(config)
session = PlayRouteSession(model=model, config=config)

res = session.inspect_video(
    video_path="playtest_v1.mp4",
    query="Did recruiting the crew add a ship to the fleet?",
    view="transition",
    start=5.0,
    end=12.0,
)
session.zoom_frame(
    frame_sha256=res["frames"][-1]["sha256"],
    box=[0.70, 0.00, 1.00, 0.20],
    reason="Read fleet counter",
)
session.record_citations(
    request_id=res["request_id"],
    frame_shas=[res["frames"][-1]["sha256"]],
)
session.reset_task()
```

See `examples/python_api_example.py` for a runnable script.

## Citation

```bibtex
@misc{chai2026playroute,
  title={PlayRoute: Within-Task Router Adaptation for Visual Evidence Selection in Coding Agents},
  author={Chai, Qi and Gu, Yibo and Zhang, Zheng and Huang, Yezhang and Yang, Lu and Sun, Zixun and Wang, Hao},
  year={2026}
}
```
