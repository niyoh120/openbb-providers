"""Build every workspace member's wheel into the unified ``dist/``.

The wheels are the deliverable: each ``openbb-<source>`` package installs
alone, registers its own provider, and declares the official OpenBB V5 router
package(s) (``openbb-equity``, ``openbb-derivatives``, ``openbb-news``,
``openbb-economy``, ``openbb-fixedincome``, ``openbb-etf``, ``openbb-index``)
that carry its shared commands. Run from the repository root::

    uv run python scripts/build_wheels.py

The script enumerates the workspace members from ``pyproject.toml`` — the
same list the lockfile and the acceptance checks read — so a new package is
picked up without editing three places. Stale wheels are removed first, so
the directory always holds exactly the current build.

It also writes ``constraints.txt`` next to the wheels via ``uv export``:
the locked third-party closure (no workspace paths, no dev groups) including
the official CLI and all of its runtime dependencies, with every environment
marker preserved, so a user outside the repository installs the wheels plus
``openbb-cli==2.0.1`` against exactly the versions this project locked::

    uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_*.whl

Wheel filename note: distribution names use hyphens (``openbb-akshare``),
wheel files use underscores for both the distribution and the import package
(``openbb_akshare-0.1.0-*.whl``); the globs below match on the underscore
form.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist"
CONSTRAINTS = ROOT / "constraints.txt"

#: ``uv export`` flags for the constraints file. ``--frozen`` exports from
#: ``uv.lock`` as-is (read-only, no re-resolve and no freshness check — pair
#: it with ``uv lock --check`` in CI to catch a stale lock);
#: ``--all-packages`` unions every workspace member's closure;
#: ``--no-emit-workspace`` drops the virtual root package; ``--no-dev`` keeps
#: dev groups (pytest tooling) out. Markers stay intact, so forked pins such
#: as NumPy (2.4.6 on Python < 3.12, 2.5.5 on >= 3.12) remain two
#: marker-scoped lines instead of one unsolvable pair.
EXPORT_FLAGS = [
    "--frozen",
    "--all-packages",
    "--no-emit-workspace",
    "--no-dev",
    "--no-hashes",
    "--no-annotate",
    "--no-header",
]

HEADER = """\
# Generated from uv.lock by scripts/build_wheels.py (uv export) — do not edit.
# Reproduce: uv run python scripts/build_wheels.py
# Install the wheels + the official CLI with these versions pinned:
#   uv pip install --constraint constraints.txt openbb-cli==2.0.1 dist/openbb_*.whl
# openbb-cli==2.0.1, the official V5 router packages (openbb-equity,
# openbb-derivatives, openbb-news, openbb-economy, openbb-fixedincome,
# openbb-etf, openbb-index) and their runtime closure are pinned by this
# file; each openbb_<source> wheel can still be installed alone against it.

"""

#: The wheels' direct dependencies whose locked version is highlighted in the
#: build output (the constraints file itself pins the full closure).
WATCH_DIRECT = (
    "openbb-core",
    "openbb-equity",
    "openbb-economy",
    "openbb-fixedincome",
    "openbb-etf",
    "openbb-index",
    "openbb-derivatives",
    "openbb-news",
    "akshare",
    "asyncpg",
    "pandas",
    "httpx",
    "idna",
    "pydantic",
)


def workspace_members() -> list[Path]:
    """The workspace member directories declared in ``pyproject.toml``."""
    with (ROOT / "pyproject.toml").open("rb") as file:
        config = tomllib.load(file)
    return [ROOT / member for member in config["tool"]["uv"]["workspace"]["members"]]


def write_constraints() -> list[str]:
    """Pin the locked third-party closure into ``constraints.txt``.

    ``uv export`` reads ``uv.lock`` natively: workspace members, the virtual
    root and dev-only packages are excluded, every environment marker from the
    lock is preserved verbatim, and the output is directly valid as
    ``uv pip install --constraint`` input. ``openbb-cli`` is a declared
    dependency of the root project (``openbb-cli==2.0.1``), so the official
    CLI and its transitive runtime dependencies (prompt-toolkit, pyyaml, rich,
    markdown-it-py, mdurl, wcwidth, ...) are pinned by the file itself.
    """
    completed = subprocess.run(
        ["uv", "export", *EXPORT_FLAGS, "--output-file", str(CONSTRAINTS)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"uv export failed while writing constraints.txt: {completed.stderr[-2000:]}")
    body = CONSTRAINTS.read_text(encoding="utf-8")
    pinned: dict[str, str] = {}
    for line in body.splitlines():
        name, sep, version = line.partition("==")
        if sep:
            pinned[name.strip().lower()] = f"{name.strip()}=={version.strip()}"
    CONSTRAINTS.write_text(HEADER + body, encoding="utf-8")
    return [pinned[name] for name in WATCH_DIRECT if name in pinned]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for stale in OUT.glob("*.whl"):
        stale.unlink()
    failures: list[str] = []
    built: list[Path] = []
    for package_dir in workspace_members():
        print(f"building {package_dir.name} ...", flush=True)
        result = subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(OUT)],
            cwd=package_dir,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            failures.append(package_dir.name)
            print(result.stdout[-800:], result.stderr[-800:], sep="\n")
            continue
        # Match this member's wheel by its underscore-normalized distribution
        # name (openbb-akshare -> openbb_akshare-*): wheels name the
        # distribution with underscores, the directory with hyphens.
        dist_name = package_dir.name.replace("-", "_")
        built.extend(sorted(OUT.glob(f"{dist_name}-*.whl")))
    if failures:
        print("FAILED:", ", ".join(failures), file=sys.stderr)
        return 1
    # Build isolation may leave an sdist next to the wheel: the deliverable is
    # the wheel set only.
    for archive in OUT.glob("*.tar.gz"):
        archive.unlink()
    for wheel in sorted({path for path in built if path.exists()}):
        print(f"  {wheel.name}")
    highlighted = write_constraints()
    print(f"  constraints.txt (key pins: {', '.join(highlighted)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
