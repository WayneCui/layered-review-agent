---
name: layered-review-verify
description: >-
  Verifies the Layered Review Agent board after UI or static asset changes.
  Use when editing index.html, board JS/CSS, verify_board.py, or when the user
  asks to 验证看板, 看板截图, verify board, or attach Inbox/briefing/locate-map/L5
  screenshots.
---

# Layered Review Verify

Prove the board still works from the user's path. Look up controls in `layered_review_agent.web.feature_map` before guessing labels such as 定位图, 重审, or L5.

## Tool home

`$LRA_HOME` is the clone of this repository (the directory that contains `scripts/verify_board.py`).

- If env `LRA_HOME` is set, use it.
- Else if the current workspace is this repo, use `git rev-parse --show-toplevel`.
- Else stop and ask the user to set `LRA_HOME`.

## Steps

1. If the change is only Python pipeline/API with no board UI or static files, skip this skill.
2. From `$LRA_HOME`:

```bash
uv sync --extra dev
uv run playwright install chromium
uv run python scripts/verify_board.py
```

3. Read `artifacts/board-verify/report.json`. It must report `"ok": true`.
4. Attach the four screenshots in the reply:
   - `artifacts/board-verify/01-inbox.png`
   - `artifacts/board-verify/02-briefing.png`
   - `artifacts/board-verify/03-locate-map.png`
   - `artifacts/board-verify/04-l5.png`

## Do not

- Bind, kill, or reuse a board already listening on 8765
- Treat a single screenshot as verification
- Skip the script because pytest is green
