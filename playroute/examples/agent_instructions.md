# PlayRoute Coding-Agent Observation Instructions

Use the attached `playroute` MCP tools whenever you inspect playtest recordings to verify gameplay behavior, UI readability, or state transitions:

1. Call `list_videos` to discover available recordings (`video_id`, `duration_seconds`, and `video_sha256`). Call it again after recording a revised build.
2. Call `inspect_video` with your diagnostic `query`, a focused `[start, end]` window when known, an optional `note` describing your hypothesis, and the matching `view`:
   - `detail`: inspect HUD text, counters, layout alignment, or static state.
   - `transition`: verify whether an action produced a before-and-after state change.
   - `overview`: survey episode progression across a clip.
   Selected frames are returned chronologically as inline PNG images together with their `id`, `time`, and `sha256`.
3. Call `zoom_frame(frame_sha256=..., box=[left, top, right, bottom], reason=...)` whenever small HUD digits, labels, or visual details need closer inspection.
4. Use `exact_frames(video_id=..., times=[...], reason=...)` as a deterministic fallback if you need specific timestamps omitted by `inspect_video` (use timestamps strictly less than `duration_seconds`).
5. When writing a diagnosis or repair plan that relies on inspected frames, cite their `sha256` and call `record_citations(request_id=..., frame_shas=[...])`.
6. When a task finishes and before starting a new independent task, call `reset_task` so PlayRoute restores its router weights to $\phi_0$ and clears task state.
