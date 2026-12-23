"""Rerun-able board verification: Inbox, briefing, locate map, L5.

Starts an isolated board on a free port, binds a fixed sample repo, walks
the human path, asserts key DOM text, and writes four screenshots.
Does not touch a board already listening on 8765.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from layered_review_agent.web.feature_map import feature

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "locate_java"
DEFAULT_OUT = ROOT / "artifacts" / "board-verify"
HOST = "127.0.0.1"
RESERVED_PORTS = {8765}


def _free_port() -> int:
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind((HOST, 0))
            port = int(sock.getsockname()[1])
        if port not in RESERVED_PORTS:
            return port
    raise RuntimeError("could not allocate a free verification port")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def materialize_sample(dest: Path) -> Path:
    """Copy the Java locate fixture into a dirty git repo that stops at 待人工."""
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(FIXTURE, dest)
    login = dest / "src" / "auth" / "login.py"
    login.parent.mkdir(parents=True)
    login.write_text("def login(user):\n    return user\n", encoding="utf-8")
    _git(dest, "init")
    _git(dest, "config", "user.email", "verify@example.com")
    _git(dest, "config", "user.name", "Board Verify")
    _git(dest, "add", ".")
    _git(dest, "commit", "-m", "baseline sample repo")
    _git(dest, "branch", "-M", "main")
    detail = dest / "catalog" / "logic" / "CatalogDetailService.java"
    detail.write_text(
        detail.read_text(encoding="utf-8") + "\n// board verify touch\n",
        encoding="utf-8",
    )
    login.write_text(
        "def login(user):\n    return {'user': user}\n",
        encoding="utf-8",
    )
    return dest


def _write_config(path: Path, data_dir: Path, port: int) -> None:
    path.write_text(
        "\n".join(
            [
                f"data_dir: {data_dir}",
                "server:",
                f"  host: {HOST}",
                f"  port: {port}",
                "gate:",
                "  max_loc: 400",
                "pipeline:",
                "  code_view: true",
                "  plantuml_render: false",
                "  jev:",
                "    enabled: false",
                "llm:",
                "  enabled: false",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _wait_health(port: int, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    url = f"http://{HOST}:{port}/api/health"
    last = ""
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = str(exc)
        time.sleep(0.15)
    raise RuntimeError(f"board did not become healthy on {port}: {last}")


def _start_board(config: Path, port: int) -> subprocess.Popen[str]:
    env = os.environ.copy()
    env["LRA_CONFIG"] = str(config)
    for key in (
        "LRA_LLM_API_KEY",
        "LRA_LLM_BASE_URL",
        "LRA_LLM_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "OPENAI_MODEL",
        "LRA_JEV_API_KEY",
        "TYPESAFE_API_KEY",
    ):
        env.pop(key, None)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "layered_review_agent.main",
            "-c",
            str(config),
            "serve",
            "--host",
            HOST,
            "--port",
            str(port),
            "--no-import",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        _wait_health(port)
    except RuntimeError:
        proc.terminate()
        out = proc.stdout.read() if proc.stdout else ""
        raise RuntimeError(f"failed to start board:\n{out}") from None
    return proc


def _stop_board(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def _require_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "playwright is missing. Run: uv sync --extra dev && "
            "uv run playwright install chromium"
        ) from exc
    return sync_playwright


def _assert_text(page, text: str) -> None:
    loc = page.get_by_text(text, exact=False)
    if loc.count() == 0:
        raise AssertionError(f"missing DOM text: {text}")


def _shot(page, path: Path, locator=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if locator is None:
        page.screenshot(path=str(path), full_page=True)
        return
    locator.screenshot(path=str(path))


def run_browser(base: str, repo: Path, out: Path) -> dict[str, str]:
    sync_playwright = _require_playwright()
    shots = {
        "inbox": out / "01-inbox.png",
        "briefing": out / "02-briefing.png",
        "locate_map": out / "03-locate-map.png",
        "l5": out / "04-l5.png",
    }
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        page.goto(base, wait_until="networkidle")
        page.get_by_role("heading", name="Layered Review").wait_for()
        _assert_text(page, "本机 Git · L1–L5 分层评审看板")

        page.locator(".import-bar label").filter(has_text="Repo").locator("input").fill(
            str(repo)
        )
        page.locator(".import-bar label").filter(has_text="Mode").locator("select").select_option(
            "dirty"
        )
        page.get_by_role("button", name="导入单卡").click()
        inbox = page.locator(".column").filter(has_text="收件箱")
        inbox.locator(".card").first.wait_for()
        _assert_text(page, feature("inbox").name)
        if inbox.locator(".card").count() < 1:
            raise AssertionError("Inbox has no card after import")
        _shot(page, shots["inbox"])

        inbox.locator(".card").first.get_by_role("button", name="Run").click()
        waiting = page.locator(".column").filter(has_text=feature("waiting_human").name)
        try:
            waiting.locator(".card").first.wait_for(timeout=60_000)
        except Exception as exc:
            err = (
                page.locator("p.error").inner_text()
                if page.locator("p.error").count()
                else ""
            )
            raise AssertionError(
                f"card did not reach 待人工. UI error: {err}"
            ) from exc
        waiting.locator(".card").first.click()
        page.get_by_role("heading", name=feature("briefing").name).wait_for()
        page.get_by_role("button", name="最大化").click()
        _assert_text(page, feature("briefing").name)
        _assert_text(page, feature("locate_map").name)
        _assert_text(page, "CatalogController")
        _shot(page, shots["briefing"], page.locator(".drawer-panel"))

        locate = page.locator(".artifact-kind.sub").filter(
            has_text=feature("locate_map").name
        )
        locate.scroll_into_view_if_needed()
        page.locator(".drawer-panel .mermaid-wrap svg").first.wait_for(timeout=15_000)
        locate.get_by_role("button", name="放大").click()
        page.locator(".map-zoom svg").first.wait_for(timeout=15_000)
        _assert_text(page, "CatalogController")
        _shot(page, shots["locate_map"], page.locator(".map-zoom-panel"))
        page.locator(".map-zoom").get_by_role("button", name="关闭").click()

        # Drawer covers the board; finish from the waiting-human card.
        page.get_by_role("button", name="关闭").click()
        waiting.locator(".card").first.locator("button").filter(
            has_text=feature("finish_review").name
        ).or_(
            waiting.locator(".card").first.locator("button").filter(
                has_text=feature("finish_review").aliases[0]
            )
        ).or_(
            waiting.locator(".card").first.locator("button").filter(has_text="有 critical")
        ).click()
        l5 = page.locator(".column").filter(has_text="L5 确认")
        l5.locator(".card").first.wait_for(timeout=15_000)
        l5.locator(".card").first.click()
        page.get_by_role("heading", name=feature("l5").name).wait_for()
        page.get_by_role("button", name="最大化").click()
        page.get_by_role("heading", name=feature("l5").name).scroll_into_view_if_needed()
        _assert_text(page, feature("release_context").aliases[0])
        _assert_text(page, feature("release_context").aliases[1])
        motivation = page.locator(".release-context textarea").nth(0)
        rollback = page.locator(".release-context textarea").nth(1)
        motivation.click()
        motivation.fill("样例仓：详情服务补一行注释，并改登录返回值。")
        rollback.click()
        rollback.fill(
            "git checkout -- catalog/logic/CatalogDetailService.java src/auth/login.py"
        )
        if not motivation.input_value().strip() or not rollback.input_value().strip():
            raise AssertionError("L5 drafts did not take the typed motivation/rollback")
        save = page.get_by_role("button", name=feature("release_context").name)
        if save.is_disabled():
            raise AssertionError("保存发布上下文 stayed disabled after drafts were filled")
        save.click()
        confirm_label = feature("knowledge_ok").name
        page.wait_for_function(
            """(label) => {
              const buttons = [...document.querySelectorAll('button')]
                .filter((el) => el.textContent.trim() === label);
              return buttons.some((el) => !el.disabled);
            }""",
            arg=confirm_label,
            timeout=10_000,
        )
        page.get_by_role("heading", name=feature("l5").name).scroll_into_view_if_needed()
        _shot(page, shots["l5"], page.locator(".drawer-panel"))
        page.get_by_role("button", name="关闭").click()
        confirm = page.locator(".column").filter(has_text="L5 确认").locator(
            ".card"
        ).first.get_by_role("button", name=feature("knowledge_ok").name)
        if confirm.is_disabled():
            raise AssertionError("L5 confirm stayed disabled after rollback was filled")
        confirm.click()
        done = page.locator(".column").filter(has_text="完成")
        done.locator(".card").first.wait_for(timeout=15_000)
        browser.close()
    return {key: str(path) for key, path in shots.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)

    out = args.out if args.out.is_absolute() else (ROOT / args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    port = args.port or _free_port()
    if port in RESERVED_PORTS:
        raise SystemExit(f"refusing reserved port {port}")

    with tempfile.TemporaryDirectory(prefix="lra-board-verify-") as tmp:
        tmp_path = Path(tmp)
        repo = materialize_sample(tmp_path / "sample-repo")
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        config = tmp_path / "agent.yaml"
        _write_config(config, data_dir, port)
        proc = _start_board(config, port)
        try:
            shots = run_browser(f"http://{HOST}:{port}/", repo, out)
        finally:
            _stop_board(proc)

    report = {
        "ok": True,
        "port": port,
        "screenshots": shots,
        "assertions": [
            "Inbox card after dirty import",
            "Waiting human after Run",
            "Briefing and locate map visible",
            "CatalogController on the locate map",
            "L5 requires and accepts rollback",
            "Card reaches Done after human confirm",
        ],
    }
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
