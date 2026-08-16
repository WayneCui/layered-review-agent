"""CLI entry: serve / init."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path


def rebind_running_server(
    host: str,
    port: int,
    repo_path: str,
    *,
    auto_import: bool = False,
    timeout: float = 0.6,
) -> dict | None:
    """If a board is already listening, bind default_repo on it.

    Returns the /api/session/repo payload on success, or None if nothing is listening.
    """
    base = f"http://{host}:{port}"
    try:
        with urllib.request.urlopen(f"{base}/api/health", timeout=timeout) as resp:
            if resp.status != 200:
                return None
    except OSError:
        return None
    body = json.dumps(
        {"repo_path": repo_path, "auto_import": auto_import}
    ).encode()
    req = urllib.request.Request(
        f"{base}/api/session/repo",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        raise SystemExit(
            f"board already on {base} but refused --repo: {detail}\n"
            "restart serve to pick up this CLI"
        ) from exc


def _print_import(kind: str, card: dict | None) -> None:
    if kind == "empty":
        print("auto-import: nothing to import (clean tree, no commits ahead)", flush=True)
        return
    title = (card or {}).get("title") or ""
    cid = (card or {}).get("id") or ""
    print(f"auto-import: {kind}  {cid}  {title}", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="layered-review-agent")
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=None,
        help="path to agent.yaml (default: LRA_CONFIG, ./config/agent.yaml, or the tool install)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve_p = sub.add_parser("serve", help="start FastAPI kanban server")
    serve_p.add_argument("--host", default=None)
    serve_p.add_argument("--port", type=int, default=None)
    serve_p.add_argument(
        "--repo",
        default=None,
        help="git repo to bind as the board default (e.g. .); also auto-imports unless --no-import",
    )
    serve_p.add_argument(
        "--no-import",
        action="store_true",
        help="with --repo, only bind the path; do not create a card",
    )

    sub.add_parser("init-db", help="create SQLite schema")

    args = parser.parse_args(argv)

    from layered_review_agent.config import find_default_config, load_config
    from layered_review_agent.db.migrations import connect, init_db

    if args.config is not None:
        if not args.config.is_file():
            print(f"config not found: {args.config}", file=sys.stderr)
            return 2
        cfg_path = args.config
    else:
        cfg_path = find_default_config()
    cfg = load_config(cfg_path)

    if args.cmd == "init-db":
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        conn = connect(cfg.resolved_db_path())
        init_db(conn)
        print(f"initialized {cfg.resolved_db_path()}")
        conn.close()
        return 0

    if args.cmd == "serve":
        host = args.host or cfg.host
        port = args.port or cfg.port
        if args.repo:
            from layered_review_agent.git_source import GitSourceError, resolve_repo

            try:
                cfg.default_repo = str(resolve_repo(args.repo))
            except GitSourceError as exc:
                print(str(exc), file=sys.stderr)
                return 2
            do_import = not args.no_import
            rebound = rebind_running_server(
                host, port, cfg.default_repo, auto_import=do_import
            )
            if rebound is not None:
                print(
                    f"rebound existing board → http://{host}:{port}/  "
                    f"repo={rebound.get('default_repo') or cfg.default_repo}",
                    flush=True,
                )
                if do_import:
                    _print_import(
                        str(rebound.get("import_kind") or "empty"),
                        rebound.get("imported"),
                    )
                return 0

        import uvicorn

        from layered_review_agent.api.app import create_app

        app = create_app(cfg)
        print(f"Layered Review Agent → http://{host}:{port}/", flush=True)
        if cfg.default_repo:
            print(f"default repo: {cfg.default_repo}", flush=True)
            if not args.no_import:
                result = app.state.orch.auto_import(cfg.default_repo)
                _print_import(result.kind, result.card)
        if cfg_path is not None:
            print(f"config: {cfg_path}", flush=True)
        print(f"db: {cfg.resolved_db_path()}", flush=True)
        print("starting uvicorn…", flush=True)
        # Pure-Python stack: uvloop/httptools/websockets native imports can
        # hang on some macOS setups before the port is bound (Ctrl+C also stuck).
        uvicorn.run(
            app,
            host=host,
            port=port,
            log_level="info",
            loop="asyncio",
            http="h11",
            ws="none",
            lifespan="on",
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
