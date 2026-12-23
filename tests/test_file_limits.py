"""Source files stay under the 800-line red line."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 800
PATTERNS = (
    "src/**/*.py",
    "src/**/*.js",
    "src/**/*.html",
    "src/**/*.css",
    "tests/**/*.py",
    "scripts/**/*.py",
)


def oversized_source_files(root: Path = ROOT, limit: int = LIMIT) -> list[str]:
    found: list[str] = []
    for pattern in PATTERNS:
        for path in sorted(root.glob(pattern)):
            lines = len(path.read_text(encoding="utf-8").splitlines())
            if lines > limit:
                found.append(f"{path.relative_to(root).as_posix()}: {lines}")
    return found


def test_source_files_stay_under_the_line_limit():
    oversized = oversized_source_files()
    assert oversized == [], "files over the 800-line red line:\n" + "\n".join(oversized)


def test_checker_flags_an_oversized_file(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "too_long.py").write_text("x = 1\n" * (LIMIT + 1), encoding="utf-8")
    assert oversized_source_files(tmp_path) == ["src/too_long.py: 801"]
