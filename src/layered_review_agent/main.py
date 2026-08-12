"""CLI entry: serve / init."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="layered-review-agent")
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path("config/agent.yaml"),
        help="path to agent.yaml",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve_p = sub.add_parser("serve", help="start FastAPI kanban server")
    serve_p.add_argument("--host", default=None)
    serve_p.add_argument("--port", type=int, default=None)

    sub.add_parser("init-db", help="create SQLite schema")

    args = parser.parse_args(argv)

    from layered_review_agent.config import load_config
    from layered_review_agent.db.migrations import connect, init_db

    cfg_path = args.config if args.config.is_file() else None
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
        import uvicorn

        from layered_review_agent.api.app import create_app

        app = create_app(cfg)
        print(f"Layered Review Agent → http://{host}:{port}/")
        uvicorn.run(app, host=host, port=port, log_level="info")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
