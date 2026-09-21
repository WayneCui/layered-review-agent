---
name: layered-review-here
description: >-
  Starts the local Layered Review Agent kanban and binds the current git repo.
  Use when the user asks to 启动评审看板, 打开分层评审, serve --repo,
  审这个仓, bind this repo to the review board, or /review-here.
  Does not run L1–L5.
---

# Layered Review Here

Bind the **current workspace git repo** to the local review board. `serve --repo` also auto-imports one card (dirty if uncommitted, else default-base…HEAD). Do not Run L1–L5, do not checkout, do not rescan, do not write `review.db` into the reviewed repo.

Copy this skill to `~/.cursor/skills/layered-review-here/` if you want it to fire from other repos.

## Tool home

`$LRA_HOME` is the clone of this repository (the directory that contains `config/agent.yaml` and `.venv/bin/layered-review-agent`).

- If env `LRA_HOME` is set, use it.
- Else if the current workspace is this repo, use `git rev-parse --show-toplevel`.
- Else stop and ask the user to set `LRA_HOME`.

CLI: `$LRA_HOME/.venv/bin/layered-review-agent`  
Config: `$LRA_HOME/config/agent.yaml` (or `$LRA_CONFIG`)

## Steps

1. Resolve git root of the current workspace: `git rev-parse --show-toplevel`. If this fails, stop and say the folder is not a git repo.
2. Start or rebind the board (same command either way; a live server on 8765 is rebound, not duplicated):

```bash
"$LRA_HOME/.venv/bin/layered-review-agent" \
  -c "$LRA_HOME/config/agent.yaml" \
  serve --repo "$GIT_ROOT"
```

If the CLI is on `PATH`, `layered-review-agent -c "$LRA_HOME/config/agent.yaml" serve --repo "$GIT_ROOT"` is equivalent. Prefer the venv binary when unsure.

3. If the command starts uvicorn, leave it running in the background. If it prints `rebound existing board`, the existing process is enough.
4. Open `http://127.0.0.1:8765/` (or the host/port the CLI printed). Tell the user: 顶栏已填当前仓库；有变更时 Inbox 会多一张卡，自行点 Run。看板「刷新」不会重载 JS，改过静态文件需硬刷新。

## Do not

- Click Run or advance L1–L5
- Pass `--repo` as the tool repo unless that is the workspace
- Copy `config/agent.yaml` or `data/` into the reviewed repo
- Kill an already-running board just to change repo
