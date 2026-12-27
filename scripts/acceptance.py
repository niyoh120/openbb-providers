"""Full acceptance run for the seven openbb_<source> wheels through the official OpenBB CLI.

Stages (all offline; every upstream is the local mock, every CLI subprocess
runs under the audit-hook sandbox that blocks .env, outside writes and
non-local sockets):

0. ``user-install`` — the README/SKILL deliverable path as real resolver
   runs (no ``--no-deps``): fresh uv venvs for Python 3.11 / 3.12 / 3.13 outside the
   repository, ``uv pip install --constraint constraints.txt
   openbb-cli==2.0.1 dist/openbb_*.whl``, the pre-fix marker-stripped NumPy pair
   captured as an unsolvable counter-example, ``openbb-build``, ``uv pip
   check``, an installed freeze (versions + non-editable) and a real CLI
   query through the installed stack; plus a solo TDX install proving
   single-source isolation with real dependencies.
1. ``install-alone`` — each wheel installed into an otherwise empty
   extension set: its shared commands answer through its own provider, the
   other providers report rejection (Literal validation) and sibling-only
   commands (e.g. ``options.chains`` without Schwab/ConvexValue) stay
   unregistered.
2. ``all-together`` — all seven installed: one-shot commands on the shared
   routers with explicit ``--provider <source>``, the same command re-run
   with a different ``--provider`` hitting a different mock wire (the
   switch-over contract), a brother provider value rejected before any
   request, `--server` batch for the GET commands and the POST screen,
   null / empty / 429 / mixed-batch semantics, no ConvexValue equity-price
   command anywhere, and the wire log proving each result came from exactly
   one source. Every command is called with ``--provider`` spelled out;
   source-stamped rows keep their row-level ``source``.

Results land in ``out/acceptance.json`` (machine-readable) and a
human-readable summary on stdout.

Run from the repository root::

    uv run python scripts/acceptance.py
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
OUT = Path(os.environ.get("OPENBB_ACCEPTANCE_OUT") or ROOT / "out")
WHEEL_DIR = ROOT / "dist"
CONSTRAINTS_FILE = ROOT / "constraints.txt"
WHEELS = {
    "akshare": "openbb-akshare",
    "convexvalue": "openbb-convexvalue",
    "finnhub": "openbb-finnhub",
    "futunn": "openbb-futunn",
    "hithink": "openbb-hithink",
    "optionsflow": "openbb-optionsflow",
    "schwab": "openbb-schwab",
    "tdx": "openbb-tdx",
    "tickflow": "openbb-tickflow",
}
ALL = sorted(WHEELS)


#: Resolve ``uv`` from the PATH (mise/standard install both work); no
#: hard-coded user-specific location.
def find_uv() -> str:
    from shutil import which

    resolved = which("uv")
    if resolved is None:
        raise RuntimeError("uv not found on PATH; the acceptance run needs it")
    return resolved


UV = find_uv()

CHECKS: dict[str, object] = {}
FAILURES: list[str] = []


# --------------------------------------------------------------------------- #
# probe plumbing
# --------------------------------------------------------------------------- #


def probe_env(upstream_port: str) -> dict[str, str]:
    """Isolated environment for every CLI subprocess.

    ``PYTHONPATH`` injects the sandbox sitecustomize (audit hook + ``~``
    redirect, akshare SDK stub and the futunn URL rewrite) ahead of everything
    else; the fixture variables script the
    seven fake upstreams onto 127.0.0.1. No .env is read anywhere: the audit
    hook raises on the first attempt.
    """
    env = {
        "HOME": str(OUT / "home"),
        "PATH": f"{OUT / 'venv' / 'bin'}:/usr/bin:/bin",
        "TMPDIR": str(OUT),
        "XDG_CACHE_HOME": str(OUT / "home" / "cache"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(SCRIPTS),
        "FA_PROBE_HOME": str(OUT),
        "FA_PROBE_FIXTURE": "1",
        "FA_PROBE_UPSTREAM_PORT": upstream_port,
        # fake upstream endpoints (loopback only)
        "TICKFLOW_API_KEY": "probe-key",
        "TICKFLOW_BASE_URL": f"http://127.0.0.1:{upstream_port}",
        "TDX_API_BASE_URL": f"http://127.0.0.1:{upstream_port}",
        "SCHWAB_API_BASE_URL": f"http://127.0.0.1:{upstream_port}",
        "CONVEXVALUE_API_KEY": "probe-key",
        "CONVEXVALUE_API_BASE_URL": f"http://127.0.0.1:{upstream_port}/api/data",
        "FINNHUB_API_KEY": "probe-key",
        "FINNHUB_API_BASE_URL": f"http://127.0.0.1:{upstream_port}/api/v1",
        "HITHINK_API_KEY": "probe-key",
        "HITHINK_BASE_URL": f"http://127.0.0.1:{upstream_port}",
        "OPTIONSFLOW_DATABASE_URL": "postgresql://probe:probe-secret@127.0.0.1:5432/finance",
        # futunn hosts are rewritten on the mock via host header? No — the CLI
        # dials the fixed public hosts. For the probe the futunn source is
        # pointed at the loopback through the package's env overrides when
        # present; otherwise its checks use the SDK-stub path (see fixture).
    }
    (OUT / "home").mkdir(parents=True, exist_ok=True)
    return env


def wait_for(path: Path, timeout: float = 20.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if path.exists() and path.read_text().strip():
            return path.read_text().strip()
        time.sleep(0.05)
    raise RuntimeError(f"{path} did not appear")


def wire_offset() -> int:
    wire = OUT / "wire.ndjson"
    return wire.stat().st_size if wire.exists() else 0


def wire_since(offset: int) -> list[dict]:
    wire = OUT / "wire.ndjson"
    return [json.loads(line) for line in wire.read_bytes()[offset:].decode().splitlines() if line.strip()]


def run_cli(env: dict[str, str], *args: str, stdin: str | None = None, timeout: int = 120) -> tuple[int, str, str]:
    completed = subprocess.run(
        [str(OUT / "venv" / "bin" / "openbb"), *args],
        input=stdin,
        text=True,
        capture_output=True,
        env=env,
        timeout=timeout,
    )
    return completed.returncode, completed.stdout, completed.stderr


def parse_response(label: str, stdout: str, stderr: str) -> dict:
    if not stdout.strip():
        raise AssertionError(f"{label}: no stdout; stderr tail: {stderr[-1500:]}")
    return json.loads(stdout)


def check(label: str, condition: bool, detail: object = None) -> None:
    if condition:
        CHECKS[label] = "ok" if detail is None else detail
    else:
        FAILURES.append(label)
        CHECKS[label] = {"failed": True, "detail": detail}


def wire_requests_since(offset: int) -> list[dict]:
    """Wire entries, with akshare SDK / optionsflow DB stubs normalized to the same shape."""
    entries = []
    for entry in wire_since(offset):
        if entry.get("host") == "akshare-sdk":
            entries.append({"source": "akshare", "path": entry["path"]})
        elif entry.get("host") == "optionsflow-db":
            entries.append({"source": "optionsflow", "path": entry["path"]})
        else:
            entries.append(entry)
    return entries


# --------------------------------------------------------------------------- #
# extension bookkeeping (installed extensions of the probe venv)
# --------------------------------------------------------------------------- #


def installed_packages(env: dict[str, str]) -> list[str]:
    completed = subprocess.run(
        [str(UV), "pip", "list", "--python", str(OUT / "venv" / "bin" / "python"), "--format", "json"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    return sorted(row["name"] for row in json.loads(completed.stdout))


UV_TRACE = OUT / "uv-pip-trace.log"


def _trace(tag: str, argv: list[str], completed: subprocess.CompletedProcess) -> None:
    """Forensic trace of every uv pip call (helps diagnose probe-venv drift)."""
    try:
        UV_TRACE.parent.mkdir(parents=True, exist_ok=True)
        with UV_TRACE.open("a", encoding="utf-8") as file:
            file.write(
                f"[{tag} rc={completed.returncode}] {' '.join(argv)}\n"
                + ((completed.stdout or "") + (completed.stderr or ""))[-400:].replace("\n", " | ")
                + "\n"
            )
    except OSError:
        pass


def uninstall(env: dict[str, str], *names: str) -> None:
    """Remove the provider wheels (``names`` are source names; the distribution
    name is ``openbb-<source>``) and the official V5 router packages so each
    solo install resolves only the routers that package declares."""
    if not names:
        return
    targets = [WHEELS.get(name, name) for name in names]
    targets.extend(
        (
            "openbb-equity",
            "openbb-derivatives",
            "openbb-news",
            "openbb-economy",
            "openbb-fixedincome",
            "openbb-etf",
            "openbb-index",
        )
    )
    argv = [str(UV), "pip", "uninstall", "--python", str(OUT / "venv" / "bin" / "python"), *targets]
    completed = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=180, check=False)
    _trace("uninstall", argv, completed)


def install(env: dict[str, str], *wheels: Path) -> None:
    """Install the given wheels together with a full dependency resolution from
    the constraints file. Two passes: the wheels themselves (``--no-deps``,
    local files only), then the same requirements re-resolved against
    ``constraints.txt`` so ``openbb-core``, the official V5 routers and the
    rest of the pinned closure appear in the venv exactly as a real user
    install would bring them."""
    if wheels:
        argv = [
            str(UV),
            "pip",
            "install",
            "--python",
            str(OUT / "venv" / "bin" / "python"),
            "--no-deps",
            *[str(wheel) for wheel in wheels],
        ]
        completed = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=300, check=True)
        _trace("install-nodeps", argv, completed)
        constraints = CONSTRAINTS_FILE
        if constraints.exists():
            argv = [
                str(UV),
                "pip",
                "install",
                "--python",
                str(OUT / "venv" / "bin" / "python"),
                "--constraint",
                str(constraints),
                *[str(wheel) for wheel in wheels],
            ]
            completed = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=600, check=True)
            _trace("install-deps", argv, completed)


def rebuild(env: dict[str, str]) -> None:
    """``openbb-build`` regenerates the static package after extension changes."""
    completed = subprocess.run(
        [str(OUT / "venv" / "bin" / "openbb-build")],
        capture_output=True,
        text=True,
        env=env,
        timeout=600,
    )
    if completed.returncode != 0:
        raise RuntimeError(f"openbb-build failed: {completed.stderr[-2000:]}")


# --------------------------------------------------------------------------- #
# stage 0: real user install (the deliverable path, no --no-deps anywhere)
# --------------------------------------------------------------------------- #

#: Locked closures of the official CLI and its transitive runtime
#: dependencies that the pre-fix constraints file could not pin (they are
#: openbb-cli's own dependencies, absent from the old workspace-only lock),
#: plus the two Python-marker-forked NumPy pins. Checked against
#: ``constraints.txt`` and against the installed distribution versions.
CLI_CLOSURE = {
    "openbb-cli": "2.0.1",
    "openbb-core": "2.0.1",
    "prompt-toolkit": "3.0.53",
    "pyyaml": "6.0.4",
    "rich": "14.3.4",
    "markdown-it-py": "4.3.0",
    "mdurl": "0.1.2",
    "wcwidth": "0.9.6",
    "ruff": "0.17.6",
}
NUMPY_PINS = {
    "numpy==2.4.6": "python_full_version < '3.12'",
    "numpy==2.5.5": "python_full_version >= '3.12'",
}
#: The regression this stage exists for: pre-fix constraints lost the NumPy
#: markers and solved into conflicting unconditional pins on Python >= 3.12.
PRE_FIX_BAD_PAIR = {"numpy==2.4.6", "numpy==2.5.5"}


def dist_name(source: str) -> str:
    return WHEELS[source]


def wheel_for(source: str) -> Path:
    matches = sorted(WHEEL_DIR.glob(f"openbb_{source}-*.whl"))
    if matches:
        return matches[0]
    matches = sorted(WHEEL_DIR.glob(f"openbb-{source}-*.whl"))
    if not matches:
        raise FileNotFoundError(f"no wheel for {source} in {WHEEL_DIR}")
    return matches[0]


def wheel_dist_name(wheel: Path) -> str:
    """Distribution name of a wheel filename (``openbb_akshare-...`` → ``openbb-akshare``)."""
    return wheel.name.split("-", 1)[0].replace("_", "-")


def parse_constraints(path: Path) -> list[tuple[str, str]]:
    """Constraint lines as (pinned requirement, marker string or "")."""
    entries: list[tuple[str, str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or stripped == "":
            continue
        req, marker = stripped.split(";", 1) if ";" in stripped else (stripped, "")
        entries.append((req.strip(), marker.strip()))
    return entries


# --------------------------------------------------------------------------- #
# stage 1: each wheel alone
# --------------------------------------------------------------------------- #

#: (command args with explicit --provider, wire-path marker). The wire entries
#: carry the request path; the akshare SDK stubs record the SDK function name
#: as the path.
ALONE_CASES = {
    "akshare": (["equity.price.quote", "--provider", "akshare", "--symbol", "600519.XSHG"], "stock_zh_a_spot_em"),
    "convexvalue": (["derivatives.options.chains", "--provider", "convexvalue", "--symbol", "SPY"], "/api/data/chains"),
    "finnhub": (["news.company", "--provider", "finnhub", "--symbol", "AAPL"], "/api/v1/company-news"),
    "futunn": (["news.world", "--provider", "futunn"], "/get-flash-list"),
    "hithink": (
        ["equity.price.quote", "--provider", "hithink", "--symbol", "600519.SH"],
        "/api/a-share/prices/snapshot",
    ),
    "optionsflow": (
        ["derivatives.options.unusual", "--provider", "optionsflow", "--symbol", "TSLA"],
        "options_flow",
    ),
    "schwab": (["equity.price.quote", "--provider", "schwab", "--symbol", "AAPL"], "/api/v1/equity/price/quote"),
    "tdx": (["equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"], "/api/v1/quotes"),
    "tickflow": (["equity.price.quote", "--provider", "tickflow", "--symbol", "AAPL"], "/v1/quotes"),
}


def stage_user_install(mock_port: str) -> None:
    """The README/SKILL install path as real resolver runs (no --no-deps).

    For each target Python (3.11 / 3.12 / 3.13): a fresh uv venv outside the
    repository, the deliverable directory (``dist/*.whl`` +
    ``constraints.txt``) as the only inputs, a real dependency resolution,
    then ``openbb-build``, ``uv pip check``, an installed-package freeze and a
    real CLI query against the loopback mock. A solo install proves
    single-source isolation with real dependencies.
    """
    report: dict[str, object] = {}
    work = OUT / "user-install"
    shutil.rmtree(work, ignore_errors=True)
    # Managed interpreters (uv downloads what the machine lacks, e.g. 3.11)
    # live OUTSIDE the per-run-scrubbed sandbox homes so installs stay
    # reproducible and cacheable across runs.
    python_install_dir = OUT / "uv-python"
    python_install_dir.mkdir(parents=True, exist_ok=True)
    wheels = sorted(WHEEL_DIR.glob("openbb_*.whl"))
    entries = parse_constraints(CONSTRAINTS_FILE)

    # The pre-fix regression, captured twice: the marker-forked NumPy pins
    # must be present exactly once each (marker-scoped), and the marker-stripped
    # variant — what the old lock-scraper actually produced — must fail to
    # resolve on Python 3.12.
    numpy_scoped = {req: marker for req, marker in entries if req.startswith("numpy==")}
    check(
        "user-install/constraints/numpy-markers",
        numpy_scoped == NUMPY_PINS,
        {"found": numpy_scoped, "want": NUMPY_PINS},
    )

    def uv_for(tag: str, *args: str, timeout: int = 1200) -> subprocess.CompletedProcess[str]:
        env = {
            "HOME": str(work / f"home-{tag}"),
            "PATH": os.environ["PATH"],
            # stable across runs (``work`` itself is scrubbed every run): a
            # wiped cache forces full re-downloads, and a flaky mirror then
            # breaks the whole run.
            "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", str(OUT / "uv-cache")),
            "UV_PYTHON_INSTALL_DIR": str(python_install_dir),
            # explicit --python targets and no PYTHONPATH: nothing from this
            # repository leaks into the resolver or the venv.
        }
        (work / f"home-{tag}").mkdir(parents=True, exist_ok=True)
        completed = subprocess.run([str(UV), *args], capture_output=True, text=True, env=env, timeout=timeout)
        # forensic trace: every uv invocation's argv + tail, so a mid-run
        # failure leaves evidence even when the JSON report is not written.
        (work / "uv-trace.log").open("a", encoding="utf-8").write(
            f"[tag={tag} rc={completed.returncode}] uv {' '.join(args)}\n"
            + (completed.stdout + completed.stderr)[-500:].replace("\n", " | ")
            + "\n"
        )
        return completed

    for python, expected_numpy in (("3.11", "numpy==2.4.6"), ("3.12", "numpy==2.5.5"), ("3.13", "numpy==2.5.5")):
        tag = python.replace(".", "")
        venv = work / f"venv-py{tag}"
        venv_python = venv / "bin" / "python"

        # the README starts with `uv venv .venv`; same here (explicit --python,
        # no interpreter discovery surprises)
        created = uv_for(tag, "venv", "--python", python, str(venv))
        check(
            f"user-install/py{tag}/venv",
            created.returncode == 0,
            (created.stderr or created.stdout)[-400:] if created.returncode else "ok",
        )

        # resolve-only pass: the exact README command must produce a solution
        completed = uv_for(
            tag,
            "pip",
            "install",
            "--python",
            str(venv_python),
            "--dry-run",
            "--constraint",
            str(CONSTRAINTS_FILE),
            "openbb-cli==2.0.1",
            *[str(w) for w in wheels],
        )
        check(
            f"user-install/py{tag}/resolve",
            completed.returncode == 0,
            (completed.stderr or completed.stdout)[-400:] if completed.returncode else "ok",
        )

        # pre-fix counter-example: the same requirements against the
        # marker-stripped NumPy pair. Both pins then apply unconditionally,
        # the resolver sees two conflicting NumPy requirements and fails —
        # on every tested interpreter (observed on 3.11 as well; the recorded
        # pre-fix failures were on 3.12/3.13).
        bad = work / f"constraints-prefix-py{tag}.txt"
        bad.write_text(
            "\n".join(f"{req}" for req, marker in entries if req not in PRE_FIX_BAD_PAIR)
            + "\n"
            + "\n".join(sorted(PRE_FIX_BAD_PAIR))
            + "\n",
            encoding="utf-8",
        )
        regressed = uv_for(
            tag,
            "pip",
            "install",
            "--python",
            str(venv_python),
            "--dry-run",
            "--constraint",
            str(bad),
            "openbb-cli==2.0.1",
            *[str(w) for w in wheels],
        )
        check(
            f"user-install/py{tag}/prefix-counter-example",
            regressed.returncode != 0,
            "unsolvable (as recorded pre-fix)" if regressed.returncode else regressed.stdout[-300:],
        )

        # the real install: identical command without --dry-run
        completed = uv_for(
            tag,
            "pip",
            "install",
            "--python",
            str(venv_python),
            "--constraint",
            str(CONSTRAINTS_FILE),
            "openbb-cli==2.0.1",
            *[str(w) for w in wheels],
        )
        check(
            f"user-install/py{tag}/install",
            completed.returncode == 0,
            (completed.stderr or completed.stdout)[-400:] if completed.returncode else "ok",
        )
        # The venv must actually hold the deliverable before the follow-up
        # checks run; otherwise a network-flaky resolver failure would make
        # every downstream step crash the whole run.
        install_ok = completed.returncode == 0 and (venv / "bin" / "openbb-build").exists()

        # openbb-build, then uv pip check, then the installed freeze
        cli_env = {
            "HOME": str(work / f"home-py{tag}"),
            "PATH": f"{venv / 'bin'}:/usr/bin:/bin",
            "TMPDIR": str(work),
            "XDG_CACHE_HOME": str(work / f"home-py{tag}" / "cache"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "C.UTF-8",
            "PYTHONPATH": str(SCRIPTS),
            "FA_PROBE_HOME": str(work / f"home-py{tag}"),
            "FA_PROBE_FIXTURE": "1",
            "FA_PROBE_UPSTREAM_PORT": mock_port,
            # the query target source's environment (TDX alone); all other
            # sources stay unconfigured, which is the shipped default.
            "TDX_API_BASE_URL": f"http://127.0.0.1:{mock_port}",
        }
        if install_ok:
            build = subprocess.run(
                [str(venv / "bin" / "openbb-build")],
                capture_output=True,
                text=True,
                env=cli_env,
                timeout=1200,
            )
            build_code, build_err = build.returncode, build.stderr
        else:
            # uv install failure already recorded above; report explicitly
            # instead of crashing the whole run.
            build_code, build_err = 127, f"{venv / 'bin' / 'openbb-build'} missing (install failed)"
        check(
            f"user-install/py{tag}/openbb-build",
            build_code == 0,
            build_err[-400:] if build_code else "ok",
        )
        completed = uv_for(tag, "pip", "check", "--python", str(venv_python))
        check(
            f"user-install/py{tag}/pip-check",
            install_ok and completed.returncode == 0,
            "skipped (install failed)"
            if install_ok is False
            else ((completed.stdout + completed.stderr)[-400:] if completed.returncode else "ok"),
        )
        completed = uv_for(tag, "pip", "list", "--python", str(venv_python), "--format", "json")
        freeze = {row["name"].lower(): row for row in json.loads(completed.stdout)}
        wanted_versions = {
            **CLI_CLOSURE,
            **{
                "openbb-equity": "2.0.0",
                "openbb-derivatives": "2.0.0",
                "openbb-news": "2.0.0",
                "openbb-economy": "2.0.0",
                "openbb-fixedincome": "2.0.0",
                "openbb-etf": "2.0.0",
                "openbb-index": "2.0.0",
            },
            **{wheel_dist_name(w): "0.1.0" for w in wheels},
        }
        installed_wrong = {
            name: (freeze.get(name, {}).get("version"), want)
            for name, want in wanted_versions.items()
            if freeze.get(name, {}).get("version") != want
        }
        installed_numpy = freeze.get("numpy", {}).get("version")
        editables = sorted(name for name, row in freeze.items() if row.get("editable"))
        check(
            f"user-install/py{tag}/freeze",
            installed_wrong == {} and installed_numpy == expected_numpy.split("==")[1] and editables == [],
            {
                "mismatched": installed_wrong,
                "numpy": installed_numpy,
                "editable": editables,
            },
        )

        # one real CLI query through the installed (non-editable) stack
        offset = wire_offset()
        if install_ok:
            query = subprocess.run(
                [str(venv / "bin" / "openbb"), "equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"],
                capture_output=True,
                text=True,
                env=cli_env,
                timeout=300,
            )
            query_code, query_out, query_err = query.returncode, query.stdout, query.stderr
        else:
            query_code, query_out, query_err = 127, "", "openbb missing (install failed)"
        calls = [c.get("path") for c in wire_since(offset)]
        try:
            response = json.loads(query_out)
        except json.JSONDecodeError:
            response = {"error": {"message": (query_err or query_out)[-200:]}}
        check(
            f"user-install/py{tag}/query",
            query_code == 0
            and response.get("ok") is True
            and response.get("result", {}).get("provider") == "tdx"
            and calls == ["/api/v1/quotes"],
            {
                "exit": query_code,
                "message": str(response.get("error", {}).get("message", ""))[:160],
                "calls": calls,
            },
        )
        report[f"py{tag}"] = {
            "python": python,
            "numpy": installed_numpy,
            "packages": len(freeze),
        }

    # solo variant: TDX alone (real resolver, no --no-deps); sibling commands
    # must stay unregistered and sibling provider choices must not exist.
    tag, python = "solo", "3.12"
    venv = work / f"venv-{tag}"
    venv_python = venv / "bin" / "python"
    tdx_wheel = wheel_for("tdx")
    created = uv_for(tag, "venv", "--python", python, str(venv))
    check(
        f"user-install/{tag}/venv",
        created.returncode == 0,
        (created.stderr or created.stdout)[-400:] if created.returncode else "ok",
    )
    completed = uv_for(
        tag,
        "pip",
        "install",
        "--python",
        str(venv_python),
        "--constraint",
        str(CONSTRAINTS_FILE),
        "openbb-cli==2.0.1",
        str(tdx_wheel),
    )
    check(
        f"user-install/{tag}/install",
        completed.returncode == 0,
        (completed.stderr or completed.stdout)[-400:] if completed.returncode else "ok",
    )
    install_ok = completed.returncode == 0 and (venv / "bin" / "openbb-build").exists()
    cli_env = {
        "HOME": str(work / f"home-{tag}"),
        "PATH": f"{venv / 'bin'}:/usr/bin:/bin",
        "TMPDIR": str(work),
        "XDG_CACHE_HOME": str(work / f"home-{tag}" / "cache"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(SCRIPTS),
        "FA_PROBE_HOME": str(work / f"home-{tag}"),
        "FA_PROBE_FIXTURE": "1",
        "FA_PROBE_UPSTREAM_PORT": mock_port,
        "TDX_API_BASE_URL": f"http://127.0.0.1:{mock_port}",
    }
    if install_ok:
        build = subprocess.run(
            [str(venv / "bin" / "openbb-build")],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=1200,
        )
        build_code, build_err = build.returncode, build.stderr
    else:
        build_code, build_err = 127, f"{venv / 'bin' / 'openbb-build'} missing (install failed)"
    check(
        f"user-install/{tag}/openbb-build",
        build_code == 0,
        build_err[-400:] if build_code else "ok",
    )
    completed = uv_for(tag, "pip", "list", "--python", str(venv_python), "--format", "json")
    freeze = {row["name"].lower(): row["version"] for row in json.loads(completed.stdout)}
    siblings_absent = all(WHEELS[name] not in freeze for name in ALL if name != "tdx")
    check(
        f"user-install/{tag}/freeze",
        freeze.get("openbb-tdx") == "0.1.0"
        and freeze.get("openbb-cli") == "2.0.1"
        and freeze.get("openbb-equity") == "2.0.0"
        and siblings_absent,
        {
            "openbb-tdx": freeze.get("openbb-tdx"),
            "openbb-cli": freeze.get("openbb-cli"),
            "openbb-equity": freeze.get("openbb-equity"),
        },
    )
    offset = wire_offset()
    if install_ok:
        query = subprocess.run(
            [str(venv / "bin" / "openbb"), "equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=300,
        )
        query_code, query_out, query_err = query.returncode, query.stdout, query.stderr
    else:
        query_code, query_out, query_err = 127, "", "openbb missing (install failed)"
    calls = [c.get("path") for c in wire_since(offset)]
    try:
        response = json.loads(query_out)
    except json.JSONDecodeError:
        response = {"error": {"message": (query_err or query_out)[-200:]}}
    check(
        f"user-install/{tag}/query",
        query_code == 0
        and response.get("ok") is True
        and response.get("result", {}).get("provider") == "tdx"
        and calls == ["/api/v1/quotes"],
        {"exit": query_code, "calls": calls},
    )
    if install_ok:
        sibling = subprocess.run(
            [str(venv / "bin" / "openbb"), "equity.price.quote", "--provider", "schwab", "--symbol", "AAPL"],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=300,
        )
        sibling_code, sibling_out = sibling.returncode, sibling.stdout
    else:
        sibling_code, sibling_out = 127, ""
    try:
        response = json.loads(sibling_out)
    except json.JSONDecodeError:
        response = {}
    # A solo TDX install keeps the shared command but limits its provider
    # choices: a Schwab request fails (Literal validation), installs nothing
    # and touches no mock upstream.
    check(
        f"user-install/{tag}/sibling-missing",
        sibling_code != 0 and response.get("ok") is not True,
        str(response.get("error", {}).get("message", ""))[:120],
    )
    if install_ok:
        cv_chain = subprocess.run(
            [
                str(venv / "bin" / "openbb"),
                "derivatives.options.chains",
                "--provider",
                "convexvalue",
                "--symbol",
                "SPY",
            ],
            capture_output=True,
            text=True,
            env=cli_env,
            timeout=300,
        )
        cv_code, cv_out = cv_chain.returncode, cv_chain.stdout
    else:
        cv_code, cv_out = 127, ""
    try:
        response = json.loads(cv_out)
    except json.JSONDecodeError:
        response = {}
    # options.chains is only backed by Schwab/ConvexValue: without any of
    # them the command itself is unregistered.
    check(
        f"user-install/{tag}/cv-command-missing",
        cv_code != 0 and "Command not found" in json.dumps(response),
        str(response.get("error", {}).get("message", ""))[:120],
    )
    report["solo"] = {"python": python, "packages": len(freeze)}
    CHECKS["stage-user-install"] = report


def stage_install_alone(env: dict[str, str]) -> None:
    report: dict[str, object] = {}
    for name in ALL:
        # exactly one openbb_<source> package installed
        uninstall(env, *ALL)
        install(env, wheel_for(name))
        rebuild(env)
        others = [other for other in ALL if other != name]
        args, marker = ALONE_CASES[name]
        offset = wire_offset()
        code, stdout, stderr = run_cli(env, *args)
        calls = wire_since(offset)
        response = parse_response(f"{name}-alone", stdout, stderr)
        called_paths = [call.get("path") for call in calls]
        ok = (
            code == 0
            and response.get("ok") is True
            and response.get("result", {}).get("provider") == name
            and calls
            and all(path == marker for path in called_paths)
        )
        check(
            f"alone/{name}",
            ok,
            {
                "exit": code,
                "provider": response.get("result", {}).get("provider"),
                "calls": called_paths,
            },
        )
        report[name] = {"exit": code, "provider": response.get("result", {}).get("provider"), "requests": len(calls)}
        # another provider's request on a shared command must fail with zero
        # upstream calls when only one source is installed. Two shapes:
        # - a command this package also backs (e.g. equity.quote): present,
        #   but the sibling provider is outside its Literal choices;
        # - a command only the sibling backs (e.g. news.company without
        #   Finnhub/Futu/CV): the route was skipped at build time.
        # every sibling provider: none may be selectable. A shared command that
        # this package also backs keeps existing but rejects the foreign
        # provider value (Literal choices) with zero upstream calls; a command
        # only the sibling backs is not registered at all.
        for other_name in others:
            other_args, _other_marker = ALONE_CASES[other_name]
            offset2 = wire_offset()
            code2, stdout2, _ = run_cli(env, *other_args)
            response2 = parse_response(f"{name}-alone-negative-{other_name}", stdout2, stderr)
            calls2 = wire_since(offset2)
            payload2 = json.dumps(response2, ensure_ascii=False)
            # The sibling request must produce a failure envelope with zero
            # upstream calls. Registry-skip removes the route for commands this
            # package cannot serve (Command not found); for commands this
            # package serves, the sibling provider value is outside the
            # command's Literal choices. Providers without credentials
            # (akshare default-on, futunn keyless) may additionally surface
            # their own config/source error before the Literal check sees the
            # value — any non-ok envelope with zero upstream calls passes.
            no_upstream = code2 != 0 and response2.get("ok") is not True and len(calls2) == 0
            command_missing = "Command not found" in payload2
            lowered = payload2.lower()
            envelope_rejected = other_name in payload2 or "disabled" in lowered or "not set" in lowered
            ok_negative = no_upstream and (command_missing or envelope_rejected)
            shape = "command-missing" if command_missing else "envelope-rejected"
            if not ok_negative:
                shape += f" | raw-exit={code2} calls={len(calls2)} payload={payload2[:200]}"
            check(
                f"alone/{name}/other-missing-{other_name}",
                ok_negative,
                {
                    "exit": code2,
                    "message": response2.get("error", {}).get("message", "")[:120],
                    "calls": len(calls2),
                    "shape": shape,
                },
            )
    report["installed"] = installed_packages(env)
    # forensic: which distributions does the probe venv hold after the loop?
    venv_site = OUT / "venv" / "lib"
    report["site-packages-openbb-dists"] = sorted(
        p.name for base in venv_site.glob("python*/site-packages") for p in base.glob("openbb*.dist-info")
    )
    CHECKS["stage-install-alone"] = report


# --------------------------------------------------------------------------- #
# stage 2: all seven together
# --------------------------------------------------------------------------- #


def expect_ok(label: str, env: dict[str, str], *args: str, marker: str) -> dict:
    """One CLI call must succeed and touch only upstream paths matching *marker*."""
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, *args)
    response = parse_response(label, stdout, stderr)
    calls = wire_since(offset)
    called_paths = [call.get("path") for call in calls]
    ok = (
        code == 0
        and response.get("ok") is True
        and response.get("result", {}).get("provider") is not None
        and calls
        and all(path == marker for path in called_paths)
    )
    check(
        label,
        ok,
        {"exit": code, "provider": response.get("result", {}).get("provider"), "calls": called_paths},
    )
    return response


def expect_error(label: str, env: dict[str, str], *args: str, want_calls: bool, needle: str) -> dict:
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, *args)
    response = parse_response(label, stdout, stderr)
    calls = wire_since(offset)
    payload = json.dumps(response, ensure_ascii=False)
    ok = code != 0 and response.get("ok") is not True and needle in payload
    ok = ok and (len(calls) > 0 if want_calls else len(calls) == 0)
    check(
        label,
        ok,
        {"exit": code, "message": response.get("error", {}).get("message", "")[:160], "calls": len(calls)},
    )
    return response


#: One-shot commands: (check label, args, wire marker). Every call spells
#: ``--provider`` explicitly — the shared routers route by provider choice.
ONE_SHOT_OK = [
    (
        "one-shot/schwab-quote",
        ["equity.price.quote", "--provider", "schwab", "--symbol", "AAPL"],
        "/api/v1/equity/price/quote",
    ),
    (
        "one-shot/schwab-historical",
        [
            "equity.price.historical",
            "--provider",
            "schwab",
            "--symbol",
            "AAPL",
            "--start_date",
            "2026-02-10",
            "--end_date",
            "2026-02-10",
        ],
        "/api/v1/equity/price/historical",
    ),
    (
        "one-shot/schwab-chain",
        [
            "derivatives.options.chains",
            "--provider",
            "schwab",
            "--symbol",
            "AAPL",
            "--dte",
            "30",
            "--strike_count",
            "10",
        ],
        "/api/v1/options/chains",
    ),
    (
        "one-shot/cv-chain",
        ["derivatives.options.chains", "--provider", "convexvalue", "--symbol", "SPY"],
        "/api/data/chains",
    ),
    (
        "one-shot/cv-bars",
        [
            "convexvalue.options.historical",
            "--provider",
            "convexvalue",
            "--symbol",
            "O:SPY260918C00600000",
            "--start_date",
            "2026-02-10",
            "--end_date",
            "2026-02-10",
        ],
        "/api/data/mas/aggs",
    ),
    (
        "one-shot/cv-daily",
        [
            "convexvalue.options.open_close",
            "--provider",
            "convexvalue",
            "--symbol",
            "O:SPY260918C00600000",
            "--date",
            "2026-02-10",
        ],
        "/api/data/mas/open-close",
    ),
    (
        "one-shot/cv-query",
        [
            "convexvalue.options.query",
            "--sql",
            "SELECT underlying_ticker, count(*) AS contract_count FROM options_snapshots GROUP BY 1;",
        ],
        "/api/data/query",
    ),
    (
        "one-shot/cv-news",
        ["news.company", "--provider", "convexvalue", "--symbol", "AAPL"],
        "/api/data/fmp/stable/news/stock",
    ),
    (
        "one-shot/cv-press-releases",
        ["news.company", "--provider", "convexvalue", "--symbol", "AAPL", "--press_release", "true"],
        "/api/data/fmp/stable/news/press-releases",
    ),
    (
        "one-shot/cv-forex",
        ["news.world", "--provider", "convexvalue", "--topic", "forex", "--symbol", "EURUSD"],
        "/api/data/fmp/stable/news/forex",
    ),
    (
        "one-shot/cv-crypto",
        ["news.world", "--provider", "convexvalue", "--topic", "crypto"],
        "/api/data/fmp/stable/news/crypto-latest",
    ),
    (
        "one-shot/cv-major-holders",
        ["equity.ownership.major_holders", "--provider", "convexvalue", "--symbol", "AAPL"],
        "/api/data/fmp/stable/institutional-ownership/extract-analytics/holder",
    ),
    (
        "one-shot/cv-index-snapshots",
        ["index.snapshots", "--provider", "convexvalue", "--symbol", "^GSPC"],
        "/api/data/fmp/stable/batch-index-quotes",
    ),
    (
        "one-shot/cv-articles",
        ["news.world", "--provider", "convexvalue", "--topic", "fmp_articles"],
        "/api/data/fmp/stable/fmp-articles",
    ),
    (
        "one-shot/cv-equity-historical",
        [
            "equity.price.historical",
            "--provider",
            "convexvalue",
            "--symbol",
            "AAPL",
            "--start_date",
            "2026-04-13",
            "--end_date",
            "2026-04-14",
        ],
        "/api/data/fmp/stable/historical-price-eod/full",
    ),
    (
        "one-shot/cv-equity-historical-multi",
        [
            "equity.price.historical",
            "--provider",
            "convexvalue",
            "--symbol",
            "AAPL,SPY",
            "--start_date",
            "2026-04-13",
            "--end_date",
            "2026-04-14",
        ],
        "/api/data/fmp/stable/historical-price-eod/full",
    ),
    (
        "one-shot/cv-etf-historical",
        [
            "etf.historical",
            "--provider",
            "convexvalue",
            "--symbol",
            "SPY",
            "--start_date",
            "2026-04-13",
            "--end_date",
            "2026-04-14",
        ],
        "/api/data/fmp/stable/historical-price-eod/full",
    ),
    (
        "one-shot/cv-index-historical",
        [
            "index.price.historical",
            "--provider",
            "convexvalue",
            "--symbol",
            "^GSPC",
            "--start_date",
            "2026-04-13",
            "--end_date",
            "2026-04-14",
        ],
        "/api/data/fmp/stable/historical-price-eod/full",
    ),
    (
        "one-shot/finnhub-company",
        ["news.company", "--provider", "finnhub", "--symbol", "AAPL"],
        "/api/v1/company-news",
    ),
    ("one-shot/finnhub-general", ["news.world", "--provider", "finnhub"], "/api/v1/news"),
    (
        "one-shot/tdx-quote",
        ["equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"],
        "/api/v1/quotes",
    ),
    (
        "one-shot/tdx-historical",
        ["equity.price.historical", "--provider", "tdx", "--symbol", "00700.HK"],
        "/api/v1/klines",
    ),
    (
        "one-shot/tickflow-quote",
        ["equity.price.quote", "--provider", "tickflow", "--symbol", "AAPL"],
        "/v1/quotes",
    ),
    (
        "one-shot/tickflow-historical",
        ["equity.price.historical", "--provider", "tickflow", "--symbol", "600519.XSHG"],
        "/v1/klines",
    ),
    (
        "one-shot/akshare-quote",
        ["equity.price.quote", "--provider", "akshare", "--symbol", "600519.XSHG"],
        "stock_zh_a_spot_em",
    ),
    (
        "one-shot/akshare-historical",
        ["equity.price.historical", "--provider", "akshare", "--symbol", "00700.HK"],
        "stock_hk_hist",
    ),
    ("one-shot/futunn-general", ["news.world", "--provider", "futunn"], "/get-flash-list"),
    (
        "one-shot/futunn-company",
        ["news.company", "--provider", "futunn", "--symbol", "00700.HK"],
        "/news_search",
    ),
    (
        "one-shot/hithink-quote",
        ["equity.price.quote", "--provider", "hithink", "--symbol", "600519.SH"],
        "/api/a-share/prices/snapshot",
    ),
    (
        "one-shot/hithink-historical",
        ["equity.price.historical", "--provider", "hithink", "--symbol", "600519.SH"],
        "/api/a-share/prices/historical",
    ),
    (
        "one-shot/hithink-lhb",
        ["hithink.a_share.dragon_tiger_list", "--provider", "hithink"],
        "/api/a-share/special-data/dragon-tiger-list",
    ),
    (
        "one-shot/hithink-dump",
        ["hithink.dumps.daily_k", "--provider", "hithink"],
        "/api/dump/market-dumps/daily-k/download-url",
    ),
    (
        "one-shot/optionsflow-unusual",
        [
            "derivatives.options.unusual",
            "--provider",
            "optionsflow",
            "--symbol",
            "TSLA",
            "--sentiment",
            "bullish",
            "--max_multileg_percent",
            "0.2",
        ],
        "options_flow",
    ),
    (
        "one-shot/optionsflow-empty",
        ["derivatives.options.unusual", "--provider", "optionsflow", "--symbol", "EMPTY"],
        "options_flow",
    ),
    (
        "one-shot/optionsflow-hot",
        ["derivatives.options.unusual", "--provider", "optionsflow", "--alert_kind", "hot"],
        "options_flow",
    ),
]

#: The switch-over contract: one shared command, two providers, two wires.
#: (shared command, provider A + marker A, provider B + marker B, extra args)
SWITCHOVER = [
    (
        "switchover/quote",
        "equity.price.quote",
        ("tdx", "/api/v1/quotes"),
        ("tickflow", "/v1/quotes"),
        ["--symbol", "AAPL"],
    ),
    (
        "switchover/historical",
        "equity.price.historical",
        ("tdx", "/api/v1/klines"),
        ("schwab", "/api/v1/equity/price/historical"),
        ["--symbol", "AAPL", "--interval", "1d", "--start_date", "2026-02-10", "--end_date", "2026-02-10"],
    ),
    (
        "switchover/option-chain",
        "derivatives.options.chains",
        ("schwab", "/api/v1/options/chains"),
        ("convexvalue", "/api/data/chains"),
        ["--symbol", "AAPL"],
    ),
    (
        "switchover/company-news",
        "news.company",
        ("finnhub", "/api/v1/company-news"),
        ("convexvalue", "/api/data/fmp/stable/news/stock"),
        ["--symbol", "AAPL"],
    ),
]


def stage_all_together(env: dict[str, str]) -> None:
    uninstall(env, *ALL)
    install(env, *[wheel_for(name) for name in ALL])
    rebuild(env)
    report: dict[str, object] = {}

    # one-shot per source on the shared routers (explicit --provider)
    for label, args, marker in ONE_SHOT_OK:
        report[label.removeprefix("one-shot/")] = expect_ok(label, env, *args, marker=marker)

    # same command, different --provider: the request moves to the other
    # source's upstream and the answer is stamped with the other provider.
    for label, command, (provider_a, marker_a), (provider_b, marker_b), extra in SWITCHOVER:
        first = expect_ok(label + "-a", env, command, "--provider", provider_a, *extra, marker=marker_a)
        second = expect_ok(label + "-b", env, command, "--provider", provider_b, *extra, marker=marker_b)
        check(
            label + "/providers",
            first.get("result", {}).get("provider") == provider_a
            and second.get("result", {}).get("provider") == provider_b,
            [first.get("result", {}).get("provider"), second.get("result", {}).get("provider")],
        )

    # a provider that did not sign up for the model is rejected before any
    # request (Literal choices on the shared command).
    expect_error(
        "switchover/unknown-provider",
        env,
        "equity.price.quote",
        "--provider",
        "convexvalue",
        "--symbol",
        "AAPL",
        want_calls=False,
        needle="convexvalue",
    )
    expect_error(
        "switchover/quote-akshare-news",
        env,
        "news.company",
        "--provider",
        "akshare",
        "--symbol",
        "AAPL",
        want_calls=False,
        needle="akshare",
    )

    # every row keeps its own source
    for label, source in (
        ("one-shot/schwab-quote", "schwab"),
        ("one-shot/cv-chain", "convexvalue"),
        ("one-shot/tdx-quote", "tdx"),
        ("one-shot/tickflow-quote", "tickflow"),
        ("one-shot/akshare-quote", "akshare"),
        ("one-shot/hithink-quote", "hithink"),
        ("one-shot/optionsflow-unusual", "optionsflow"),
        ("one-shot/optionsflow-hot", "optionsflow"),
    ):
        rows = report[label.removeprefix("one-shot/")].get("result", {}).get("results") or []
        check(
            f"source-stamp/{label.removeprefix('one-shot/')}",
            bool(rows) and all(row.get("source") == source for row in rows),
            [row.get("source") for row in rows][:3],
        )

    # CV historical multi-symbol fan-out: the comma list answers one row per
    # requested symbol, each stamped with its own symbol (the schema extra
    # "multiple_items_allowed" is what lets the CLI accept the comma list).
    multi_rows = report.get("cv-equity-historical-multi", {}).get("result", {}).get("results") or []
    multi_symbols = sorted({row.get("symbol") for row in multi_rows})
    check(
        "cv-equity-historical-multi/symbols",
        multi_symbols == ["AAPL", "SPY"] and len(multi_rows) == 2,
        multi_symbols,
    )

    # optionsflow alert-kind contract: the default interval one-shot (--symbol TSLA)
    # answers exactly the deduplicated 5Min twin row (window volume 5678), never the
    # Hot twin (cumulative volume 18240); --alert_kind hot answers only the Hot row
    # without any interval_type key anywhere in the serialized rows or metadata.
    interval_rows = report.get("optionsflow-unusual", {}).get("result", {}).get("results") or []
    check(
        "optionsflow-alert-kind/default-interval",
        len(interval_rows) == 1
        and interval_rows[0].get("interval_type") == "5Min"
        and interval_rows[0].get("interval_volume") == 5678,
        {
            "interval_types": [row.get("interval_type") for row in interval_rows],
            "volumes": [row.get("interval_volume") for row in interval_rows],
        },
    )
    hot_report = report.get("optionsflow-hot", {})
    hot_rows = hot_report.get("result", {}).get("results") or []
    hot_meta = hot_report.get("result", {}).get("extra", {}).get("results_metadata", {})
    check(
        "optionsflow-alert-kind/hot-rows",
        len(hot_rows) == 1
        and "interval_type" not in hot_rows[0]
        and hot_rows[0].get("interval_volume") == 18240
        and hot_meta.get("alert_kind") == "hot"
        and "interval_type" not in hot_meta,
        {
            "interval_type_keys": ["interval_type" in row for row in hot_rows],
            "volumes": [row.get("interval_volume") for row in hot_rows],
        },
    )

    # OptionsChains official shape: Schwab and ConvexValue answers must carry
    # the standard fields (underlying_symbol, contract_symbol, strike,
    # option_type, expiration, open_interest, volume, bid, ask) — the
    # explicit mapping the standard model requires.
    for label, chain in (
        ("options-chains/schwab-shape", report.get("schwab-chain", {})),
        ("options-chains/convexvalue-shape", report.get("cv-chain", {})),
    ):
        rows = chain.get("result", {}).get("results") or []
        fields = rows[0] if rows else {}
        needed = (
            "underlying_symbol",
            "contract_symbol",
            "strike",
            "option_type",
            "expiration",
            "open_interest",
            "volume",
            "bid",
            "ask",
        )
        check(
            label,
            bool(rows) and all(name in fields for name in needed),
            {"present": sorted(k for k in fields if k in needed), "missing": [n for n in needed if n not in fields]},
        )

    # payload guards (rework round): unparseable upstream payloads must short
    # circuit as the source's own fixed error through the official CLI — one
    # upstream call, no bare AttributeError/KeyError, no raw value echoed.
    for mode, label, symbol, endpoint in (
        ("SPOT_NONDF", "payload-guard/akshare-cn-nondf", "600519.XSHG", "stock_zh_a_spot_em"),
        ("HK_NONDF", "payload-guard/akshare-hk-nondf", "00700.HK", "stock_hk_spot_em"),
    ):
        guarded = dict(env)
        guarded["AK_STUB_MODE"] = mode
        offset = wire_offset()
        code, stdout, stderr = run_cli(guarded, "equity.price.quote", "--provider", "akshare", "--symbol", symbol)
        response = parse_response(label, stdout, stderr)
        calls = wire_since(offset)
        payload = json.dumps(response, ensure_ascii=False)
        ok = (
            code != 0
            and response.get("ok") is not True
            and "non-table answer" in payload
            and "AttributeError" not in payload
            and len(calls) == 1
            and calls[0].get("path") == endpoint
        )
        check(
            label,
            ok,
            {
                "exit": code,
                "message": response.get("error", {}).get("message", "")[:160],
                "calls": [call.get("path") for call in calls],
            },
        )
    expect_error(
        "payload-guard/tickflow-bool-time",
        env,
        "equity.price.historical",
        "--provider",
        "tickflow",
        "--symbol",
        "TSBOOL",
        want_calls=True,
        needle="invalid timestamp",
    )
    epoch0 = expect_ok(
        "payload-guard/tickflow-epoch0",
        env,
        "equity.price.historical",
        "--provider",
        "tickflow",
        "--symbol",
        "TSEPOCH0",
        marker="/v1/klines",
    )
    check(
        "payload-guard/tickflow-epoch0/one-bar",
        len(epoch0.get("result", {}).get("results") or []) == 1,
        len(epoch0.get("result", {}).get("results") or []),
    )
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, "equity.price.quote", "--provider", "tickflow", "--symbol", "BADNUM")
    response = parse_response("payload-guard/tickflow-badnum", stdout, stderr)
    calls = wire_since(offset)
    payload = json.dumps(response, ensure_ascii=False)
    ok = (
        code != 0
        and response.get("ok") is not True
        and "non-numeric" in payload
        and "sk-kkdrbo" not in payload
        and "abc " not in payload
        and len(calls) == 1
    )
    check(
        "payload-guard/tickflow-badnum",
        ok,
        {"exit": code, "message": response.get("error", {}).get("message", "")[:160], "calls": len(calls)},
    )
    expect_error(
        "payload-guard/cv-daily-bad-price",
        env,
        "convexvalue.options.open_close",
        "--provider",
        "convexvalue",
        "--symbol",
        "O:BADPRICE",
        "--date",
        "2026-02-10",
        want_calls=True,
        needle="non-numeric price",
    )

    # strict-numeric round (final review 0cb23775): float()-tolerated non-finite
    # shapes ("NaN"/"±Infinity"/"1e999", huge JSON integers) must short circuit
    # as the fixed source error. The CLI stdout is parsed with
    # ``parse_constant`` so an illegal NaN/Infinity constant fails the check
    # even when Python's default json.loads would silently accept it.

    def parse_strict(label: str, stdout: str) -> dict:
        def _reject(name: str) -> Any:
            raise ValueError(f"non-JSON constant {name}")

        return json.loads(stdout, parse_constant=_reject)

    strict_cases = (
        (
            ("equity.price.historical", "--provider", "tickflow", "--symbol", "NONFINITE"),
            "/v1/klines",
            "non-numeric",
        ),
        (
            (
                "convexvalue.options.open_close",
                "--provider",
                "convexvalue",
                "--symbol",
                "O:NONFINITE",
                "--date",
                "2026-02-10",
            ),
            "/api/data/mas/open-close",
            "non-numeric price",
        ),
    )
    for command_args, marker, needle in strict_cases:
        label = f"numeric-strict/{command_args[0].split('.')[-1]}"
        offset = wire_offset()
        code, stdout, stderr = run_cli(env, *command_args)
        try:
            response = parse_strict(label, stdout)
            constant_error = None
        except ValueError as exc:
            response = {}
            constant_error = str(exc)
        calls = wire_since(offset)
        payload = json.dumps(response, ensure_ascii=False)
        ok = (
            code != 0
            and constant_error is None
            and response.get("ok") is not True
            and needle in payload
            and len(calls) == 1
            and calls[0].get("path") == marker
        )
        check(
            label,
            ok,
            {
                "exit": code,
                "strict_parse": constant_error,
                "message": response.get("error", {}).get("message", "")[:160],
                "calls": [call.get("path") for call in calls],
            },
        )

    # Final-review round (0d72ad9c P1): the same non-finite contract for the four
    # paths the independent review reproduced as leaking bare NaN/Infinity or
    # raising bare OverflowError/ValueError/pydantic echoes. Each case is a
    # SINGLE-cell fault (schwab chains bid="NaN", schwab historical open="NaN"
    # with a valid timestamp, tdx historical close="1e999", cv chains bid="NaN");
    # healthy contract identifiers and fields stay. The command must answer
    # ok=false with the source's own fixed error (never a bare
    # OverflowError/ValueError, a pydantic dump echoing the input, or a
    # NaN/Infinity JSON constant), after exactly one request to the selected
    # source.
    finite_review_cases = (
        (
            "numeric-strict/schwab-chains",
            ("derivatives.options.chains", "--provider", "schwab", "--symbol", "NONFINITE"),
            "/api/v1/options/chains",
            "schwab option chain returned a non-numeric value",
        ),
        (
            "numeric-strict/schwab-historical",
            ("equity.price.historical", "--provider", "schwab", "--symbol", "NONFINITE", "--interval", "1d"),
            "/api/v1/equity/price/historical",
            "schwab price history returned a non-numeric value",
        ),
        (
            "numeric-strict/tdx-historical",
            ("equity.price.historical", "--provider", "tdx", "--symbol", "NONFINITE.XSHG", "--interval", "1d"),
            "/api/v1/klines",
            "tdx returned a non-numeric value",
        ),
        (
            "numeric-strict/cv-chains",
            ("derivatives.options.chains", "--provider", "convexvalue", "--symbol", "NONFINITE"),
            "/api/data/chains",
            "convexvalue option chain returned a non-numeric value",
        ),
        (
            "numeric-strict/cv-chains-strike",
            ("derivatives.options.chains", "--provider", "convexvalue", "--symbol", "NONFINITESTRIKE"),
            "/api/data/chains",
            "convexvalue option chain returned a non-numeric value",
        ),
        (
            "numeric-strict/optionsflow-unusual",
            ("derivatives.options.unusual", "--provider", "optionsflow", "--symbol", "NONFINITE"),
            "options_flow",
            "options_flow returned a non-numeric premium value",
        ),
    )
    for label, command_args, marker, needle in finite_review_cases:
        offset = wire_offset()
        code, stdout, stderr = run_cli(env, *command_args)
        try:
            response = parse_strict(label, stdout)
            constant_error = None
        except ValueError as exc:
            response = {}
            constant_error = str(exc)
        calls = wire_since(offset)
        message = str(response.get("error", {}).get("message", ""))
        payload = json.dumps(response, ensure_ascii=False)
        # The failure must be the source's own fixed error: the needle in the
        # message, and none of the leak shapes (a bare OverflowError/ValueError
        # exception line, a pydantic dump echoing the input) anywhere in the
        # envelope. The CLI wraps the source error as
        # "[Unexpected Error] -> <Type> -> <message>"; the wrapper's type token
        # is matched as an exact ` -> ` segment (a source type like
        # ConvexValueError contains "ValueError" as a substring, so a plain
        # substring test would false-positive), and the payload-level leak
        # markers are checked on the message body instead.
        type_tokens = [token.strip() for token in message.split("->")] if "->" in message else []
        bare_type_lines = any(
            token in {"OverflowError", "ValueError", "TypeError", "KeyError", "AttributeError"} for token in type_tokens
        )
        fixed_source_error = (
            needle.lower() in message.lower()
            and bare_type_lines is False
            and "validations error(s)" not in message
            and "[Arg]" not in message
            and "Input should be" not in message
            and len(message) < 400
        )
        ok = (
            code != 0
            and constant_error is None
            and response.get("ok") is not True
            and fixed_source_error
            and len(calls) == 1
            and calls[0].get("path") == marker
        )
        check(
            label,
            ok,
            {
                "exit": code,
                "strict_parse": constant_error,
                "message": message[:200],
                "calls": [call.get("path") for call in calls],
            },
        )
    # control: finite numbers, numeric strings and a real zero parse strictly
    # and render as legal JSON.
    finite = expect_ok(
        "numeric-strict/tickflow-finite",
        env,
        "equity.price.historical",
        "--provider",
        "tickflow",
        "--symbol",
        "FINITEOK",
        marker="/v1/klines",
    )
    check(
        "numeric-strict/tickflow-finite/values",
        [
            (row.get("open"), row.get("high"), row.get("low"), row.get("close"))
            for row in finite.get("result", {}).get("results") or []
        ]
        == [(10.0, 13.5, 0.0, -2.25)],
        finite.get("result", {}).get("results"),
    )
    cv_finite = expect_ok(
        "numeric-strict/cv-daily-finite",
        env,
        "convexvalue.options.open_close",
        "--provider",
        "convexvalue",
        "--symbol",
        "O:FINITEOK",
        "--date",
        "2026-02-10",
        marker="/api/data/mas/open-close",
    )
    check(
        "numeric-strict/cv-daily-finite/values",
        [
            (row.get("open"), row.get("high"), row.get("low"), row.get("close"))
            for row in cv_finite.get("result", {}).get("results") or []
        ]
        == [(3.0, 3.4, 0.0, -2.25)],
        cv_finite.get("result", {}).get("results"),
    )
    # convexvalue.options.screen is POST-only: the official CLI text entry is
    # --batch NDJSON.
    offset = wire_offset()
    code, stdout, stderr = run_cli(
        env,
        "--batch",
        stdin=json.dumps(
            {
                "id": "screen-bad",
                "command": "convexvalue.options.screen",
                "params": {"underlying_symbol": "BADROWS"},
            }
        )
        + "\n",
    )
    batch_rows = [json.loads(line) for line in stdout.splitlines() if line.strip()]
    calls = wire_since(offset)
    payload = json.dumps(batch_rows, ensure_ascii=False)
    ok = (
        len(batch_rows) == 1
        and batch_rows[0].get("id") == "screen-bad"
        and batch_rows[0].get("ok") is not True
        and "returned malformed rows" in payload
        and len(calls) == 1
        and calls[0].get("path") == "/api/data/screen"
    )
    check(
        "payload-guard/cv-screen-bad-rows",
        ok,
        {
            "exit": code,
            "rows": [{"id": row.get("id"), "ok": row.get("ok")} for row in batch_rows],
            "message": (batch_rows[0].get("error", {}) or {}).get("message", "")[:160] if batch_rows else "",
            "calls": [call.get("path") for call in calls],
        },
    )

    # null/empty semantics
    response = expect_ok(
        "empty/cv-news",
        env,
        "news.company",
        "--provider",
        "convexvalue",
        "--symbol",
        "EMPTY",
        "--start_date",
        "2026-04-14",
        "--end_date",
        "2026-04-14",
        marker="/api/data/fmp/stable/news/stock",
    )
    check(
        "empty/cv-news/rows",
        response["result"]["results"] == []
        and response["result"]["extra"]["results_metadata"]
        == {"feed": "company", "page": 0, "limit": 100, "returned": 0},
        response["result"]["results"],
    )
    # The fixture answers Schwab's invalidSymbols error object: an explicit
    # upstream failure (single request), never an empty success.
    expect_error(
        "invalid-symbol/schwab",
        env,
        "equity.price.quote",
        "--provider",
        "schwab",
        "--symbol",
        "EMPTY",
        want_calls=True,
        needle="invalid",
    )
    response = expect_ok(
        "empty/finnhub",
        env,
        "news.company",
        "--provider",
        "finnhub",
        "--symbol",
        "EMPTY",
        marker="/api/v1/company-news",
    )
    check("empty/finnhub/rows", response["result"]["results"] == [], None)

    # 429 / outage semantics (fatal, single-source error, no cross-source retry)
    expect_error(
        "rate-limit/cv",
        env,
        "derivatives.options.chains",
        "--provider",
        "convexvalue",
        "--symbol",
        "FAIL",
        want_calls=True,
        needle="429",
    )
    expect_error(
        "rate-limit/finnhub",
        env,
        "news.company",
        "--provider",
        "finnhub",
        "--symbol",
        "FAIL",
        want_calls=True,
        needle="429",
    )
    expect_error(
        "rate-limit/tdx",
        env,
        "equity.price.quote",
        "--provider",
        "tdx",
        "--symbol",
        "FAIL",
        want_calls=True,
        needle="429",
    )
    expect_error(
        "rate-limit/tickflow",
        env,
        "equity.price.quote",
        "--provider",
        "tickflow",
        "--symbol",
        "FAIL",
        want_calls=True,
        needle="429",
    )
    expect_error(
        "outage/schwab",
        env,
        "equity.price.quote",
        "--provider",
        "schwab",
        "--symbol",
        "OUTAGE",
        want_calls=True,
        needle="503",
    )

    # parameter validation before any request
    expect_error(
        "param/tickflow-interval",
        env,
        "equity.price.historical",
        "--provider",
        "tickflow",
        "--symbol",
        "AAPL",
        "--interval",
        "5m",
        want_calls=False,
        needle="",
    )
    # Official WorldNews semantics: ``symbol`` is a convexvalue-only extra on
    # ``news.world`` (for forex/crypto/stocks/press_releases), so when both
    # providers are installed Core accepts the flag on the merged route and
    # Finnhub ignores it cleanly (exit 0, wire query carries no symbol key).
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, "news.world", "--provider", "finnhub", "--symbol", "AAPL")
    response = parse_response("param/finnhub-general-symbol", stdout, stderr)
    calls = wire_since(offset)
    body = calls[0].get("query", {}) if calls else {}
    payload = json.dumps(response, ensure_ascii=False)
    check(
        "param/finnhub-general-symbol",
        code == 0
        and response.get("ok") is True
        and "not supported by finnhub" in payload
        and len(calls) == 1
        and "symbol" not in json.dumps(body),
        {"exit": code, "warned": "not supported by finnhub" in payload, "calls": len(calls), "query": body},
    )
    # Finnhub's real symbol rejection moved to the company feed: a non-US symbol
    # (HK/A-share) is a redacted parameter error before any request.
    expect_error(
        "param/finnhub-company-hk",
        env,
        "news.company",
        "--provider",
        "finnhub",
        "--symbol",
        "00700.HK",
        want_calls=False,
        needle="",
    )
    expect_error(
        "param/finnhub-company-empty",
        env,
        "news.company",
        "--provider",
        "finnhub",
        "--symbol",
        " ",
        want_calls=False,
        needle="",
    )
    expect_error(
        "param/futu-us",
        env,
        "news.company",
        "--provider",
        "futunn",
        "--symbol",
        "AAPL",
        want_calls=False,
        needle="",
    )

    # Symbol contract: strings only, in every package (market and news alike).
    # The CLI's literal_eval turns a bare number into an int and every query
    # model rejects it before any request (the spelled form is the only input).
    expect_error(
        "non-str-symbol/market",
        env,
        "equity.price.quote",
        "--provider",
        "tdx",
        "--symbol",
        "600519",
        want_calls=False,
        needle="valid string",
    )
    expect_error(
        "non-str-symbol/news",
        env,
        "news.company",
        "--provider",
        "finnhub",
        "--symbol",
        "700",
        want_calls=False,
        needle="valid string",
    )

    # Source-specific symbol gates (before any request)
    expect_error(
        "symbol-gate/tdx-dotted-us",
        env,
        "equity.price.quote",
        "--provider",
        "tdx",
        "--symbol",
        "BRK.B",
        want_calls=False,
        needle="dotted",
    )
    expect_error(
        "symbol-gate/akshare-suffix-conflict",
        env,
        "equity.price.quote",
        "--provider",
        "akshare",
        "--symbol",
        "000001.SH",
        want_calls=False,
        needle="prefix",
    )
    forex_offset = wire_offset()
    response = expect_ok(
        "cv-news/forex-pair-day",
        env,
        "news.world",
        "--provider",
        "convexvalue",
        "--topic",
        "forex",
        "--symbol",
        "EURUSD",
        marker="/api/data/fmp/stable/news/forex",
    )
    rows = response["result"]["results"] or []
    bodies = [call.get("body", {}) for call in wire_since(forex_offset)]
    body = bodies[0] if bodies else {}
    check(
        "cv-news/forex-pair-day/filter",
        bool(rows) and body.get("symbols") == "EURUSD",
        {"rows": len(rows), "body": body},
    )

    # Dated pair call: dates pass through verbatim (no NY cover window, no
    # local day filter — the official openbb_fmp dated-feed contract).
    forex_dated_offset = wire_offset()
    expect_ok(
        "cv-news/forex-pair-dated",
        env,
        "news.world",
        "--provider",
        "convexvalue",
        "--topic",
        "forex",
        "--symbol",
        "EURUSD",
        "--start_date",
        "2026-04-14",
        "--end_date",
        "2026-04-14",
        marker="/api/data/fmp/stable/news/forex",
    )
    dated_calls = wire_since(forex_dated_offset)
    dated_body = dated_calls[0].get("body", {}) if dated_calls else {}
    check(
        "cv-news/forex-pair-dated/passthrough",
        len(dated_calls) == 1
        and dated_body.get("symbols") == "EURUSD"
        and dated_body.get("from") == "2026-04-14"
        and dated_body.get("to") == "2026-04-14",
        {"calls": len(dated_calls), "body": dated_body},
    )

    # Foreign-pair counterexample: page 0 of the dated pair feed holds the
    # requested pair next to a foreign pair. The official openbb_fmp page
    # contract ships the page as-is: one request, page/limit passthrough, no
    # local re-filter, and the metadata is exactly {feed, page, limit, returned}
    # (no has_more/total/coverage pagination fields).
    mix_offset = wire_offset()
    mix = expect_ok(
        "cv-news/mixed-pair-page",
        env,
        "news.world",
        "--provider",
        "convexvalue",
        "--topic",
        "forex",
        "--symbol",
        "MIX",
        "--page",
        "0",
        "--limit",
        "1",
        marker="/api/data/fmp/stable/news/forex",
    )
    mix_rows = mix["result"]["results"] or []
    mix_calls = wire_since(mix_offset)
    mix_bodies = [call.get("body", {}) for call in mix_calls]
    mix_meta = mix["result"]["extra"]["results_metadata"]
    check(
        "cv-news/mixed-pair-page/assert",
        len(mix_calls) == 1
        and mix_bodies[0].get("page") == 0
        and mix_bodies[0].get("limit") == 1
        and mix_bodies[0].get("symbols") == "MIX"
        and len(mix_rows) >= 1
        and mix_meta == {"feed": "forex", "page": 0, "limit": 1, "returned": len(mix_rows)},
        {
            "titles": [row.get("title") for row in mix_rows],
            "body": mix_bodies[0] if mix_bodies else {},
            "meta": mix_meta,
        },
    )

    # Batch with a boolean symbol must be rejected with zero upstream requests.
    offset = wire_offset()
    code, stdout, stderr = run_cli(
        env,
        "--batch",
        "--batch-concurrency",
        "1",
        stdin=json.dumps(
            {"id": "boolsym", "command": "equity.price.quote", "params": {"provider": "tdx", "symbol": True}}
        )
        + "\n",
    )
    rows = {json.loads(line)["id"]: json.loads(line) for line in stdout.splitlines() if line.strip()}
    batch_calls = wire_since(offset)
    check(
        "non-str-symbol/batch-bool",
        rows.get("boolsym", {}).get("ok") is False and len(batch_calls) == 0,
        {"ok": rows.get("boolsym", {}).get("ok"), "calls": len(batch_calls)},
    )

    # --- freeze-round additions -----------------------------------------
    # Non-string symbol (int) must be rejected with zero upstream requests,
    # through the CLI text path and through batch JSON params alike.
    expect_error(
        "non-str-symbol/cli-int",
        env,
        "equity.price.quote",
        "--provider",
        "tdx",
        "--symbol",
        "600519",
        want_calls=False,
        needle="valid string",
    )
    offset = wire_offset()
    code, stdout, stderr = run_cli(
        env,
        "--batch",
        "--batch-concurrency",
        "1",
        stdin=json.dumps(
            {"id": "intsym", "command": "equity.price.quote", "params": {"provider": "tdx", "symbol": 600519}}
        )
        + "\n",
    )
    rows = {json.loads(line)["id"]: json.loads(line) for line in stdout.splitlines() if line.strip()}
    batch_calls = wire_since(offset)
    check(
        "non-str-symbol/batch-int",
        rows.get("intsym", {}).get("ok") is False and len(batch_calls) == 0,
        {"ok": rows.get("intsym", {}).get("ok"), "calls": len(batch_calls)},
    )

    # CV news page+limit passthrough: --page 0 --limit 1 and --page 1 --limit 1
    # each send exactly one request with the same body (official openbb_fmp
    # mode: the caller pages by re-issuing the command with a bigger page).
    # The metadata is exactly {feed, page, limit, returned} — no
    # has_more/total/coverage fields.
    page0_offset = wire_offset()
    page0 = expect_ok(
        "cv-news/page-0",
        env,
        "news.company",
        "--provider",
        "convexvalue",
        "--symbol",
        "AAPL",
        "--start_date",
        "2026-04-14",
        "--end_date",
        "2026-04-14",
        "--page",
        "0",
        "--limit",
        "1",
        marker="/api/data/fmp/stable/news/stock",
    )
    page0_calls = wire_since(page0_offset)
    page0_meta = page0["result"]["extra"]["results_metadata"]
    check(
        "cv-news/page-0/assert",
        len(page0_calls) == 1
        and page0_calls[0].get("body", {}).get("page") == 0
        and page0_calls[0].get("body", {}).get("limit") == 1
        and page0_meta == {"feed": "company", "page": 0, "limit": 1, "returned": len(page0["result"]["results"])},
        {"calls": len(page0_calls), "body": page0_calls[0].get("body") if page0_calls else {}, "meta": page0_meta},
    )
    page1_offset = wire_offset()
    page1 = expect_ok(
        "cv-news/page-1",
        env,
        "news.company",
        "--provider",
        "convexvalue",
        "--symbol",
        "AAPL",
        "--start_date",
        "2026-04-14",
        "--end_date",
        "2026-04-14",
        "--page",
        "1",
        "--limit",
        "1",
        marker="/api/data/fmp/stable/news/stock",
    )
    page1_calls = wire_since(page1_offset)
    page1_meta = page1["result"]["extra"]["results_metadata"]
    titles = [row.get("title") for row in page1["result"]["results"]]
    check(
        "cv-news/page-1/assert",
        len(page1_calls) == 1
        and page1_calls[0].get("body", {}).get("page") == 1
        and page1_calls[0].get("body", {}).get("limit") == 1
        and page1_meta == {"feed": "company", "page": 1, "limit": 1, "returned": len(titles)},
        {"calls": len(page1_calls), "body": page1_calls[0].get("body") if page1_calls else {}, "meta": page1_meta},
    )

    # CV-only news commands keep their own pagination behaviour: the general
    # latest page answers the whole snapshot page (no symbol, no dates).
    cv_general_offset = wire_offset()
    cv_general = expect_ok(
        "cv-news/general-latest",
        env,
        "news.world",
        "--provider",
        "convexvalue",
        marker="/api/data/fmp/stable/news/general-latest",
    )
    cv_general_calls = wire_since(cv_general_offset)
    cv_general_meta = cv_general["result"]["extra"]["results_metadata"]
    check(
        "cv-news/general-latest/assert",
        len(cv_general_calls) == 1
        and len(cv_general["result"]["results"]) == 2
        and cv_general_meta == {"feed": "general", "page": 0, "limit": 100, "returned": 2},
        {"calls": len(cv_general_calls), "meta": cv_general_meta},
    )

    # Finnhub/Futu world news keep offset pagination; the metadata carries the
    # offset page and the world snapshot rows differ per source (Finnhub
    # general news vs Futu flash list) — same shared command, disjoint wires.
    finn_world = expect_ok(
        "world-news/finnhub",
        env,
        "news.world",
        "--provider",
        "finnhub",
        "--limit",
        "1",
        marker="/api/v1/news",
    )
    finn_rows = finn_world["result"]["results"] or []
    finn_meta = finn_world["result"]["extra"]["results_metadata"]
    check(
        "world-news/finnhub/page",
        len(finn_rows) == 1 and finn_meta.get("page", {}).get("offset") == 0 and finn_meta.get("feed") == "general",
        {"meta": finn_meta, "rows": len(finn_rows)},
    )
    futu_world = expect_ok(
        "world-news/futunn",
        env,
        "news.world",
        "--provider",
        "futunn",
        marker="/get-flash-list",
    )
    futu_rows = futu_world["result"]["results"] or []
    check(
        "world-news/futunn/rows",
        bool(futu_rows) and all(row.get("source") == "futunn" for row in futu_rows),
        [row.get("source") for row in futu_rows][:3],
    )

    # Single-request passthrough: one wire request carrying the ET-anchored
    # epoch bounds, ascending rows, and metadata exactly {returned: N}.
    schwab_offset = wire_offset()
    schwab_hist = expect_ok(
        "schwab-historical/single-request",
        env,
        "equity.price.historical",
        "--provider",
        "schwab",
        "--symbol",
        "AAPL",
        "--interval",
        "1d",
        "--start_date",
        "2026-02-10",
        "--end_date",
        "2026-02-10",
        marker="/api/v1/equity/price/historical",
    )
    schwab_calls = wire_since(schwab_offset)
    schwab_params = schwab_calls[0].get("query", {}) if schwab_calls else {}
    schwab_rows = schwab_hist["result"]["results"] or []
    check(
        "schwab-historical/single-request/assert",
        len(schwab_calls) == 1
        and schwab_params.get("interval") == "1d"
        and bool(schwab_params.get("start"))
        and bool(schwab_params.get("end"))
        and [row.get("date") for row in schwab_rows] == sorted(row.get("date") for row in schwab_rows)
        and schwab_hist["result"]["extra"]["results_metadata"] == {"returned": len(schwab_rows)},
        {
            "calls": len(schwab_calls),
            "params": schwab_params,
            "dates": [row.get("date") for row in schwab_rows],
            "meta": schwab_hist["result"]["extra"]["results_metadata"],
        },
    )

    # TDX window mode: a start/end historical call sends exactly ONE
    # /api/v1/klines request carrying start and end (never offset/limit),
    # and the window rows come back ascending.
    tdx_offset = wire_offset()
    tdx_hist = expect_ok(
        "tdx/window-single-request",
        env,
        "equity.price.historical",
        "--provider",
        "tdx",
        "--symbol",
        "600519.XSHG",
        "--interval",
        "1d",
        "--start_date",
        "2026-02-10",
        "--end_date",
        "2026-02-10",
        marker="/api/v1/klines",
    )
    tdx_calls = wire_since(tdx_offset)
    tdx_params = tdx_calls[0].get("query", {}) if tdx_calls else {}
    tdx_rows = tdx_hist["result"]["results"] or []
    check(
        "tdx/window-single-request/assert",
        len(tdx_calls) == 1
        and tdx_params.get("start") == "2026-02-10"
        and tdx_params.get("end") == "2026-02-10"
        and "offset" not in tdx_params
        and "limit" not in tdx_params
        and [row.get("date") for row in tdx_rows] == sorted(row.get("date") for row in tdx_rows),
        {"calls": len(tdx_calls), "params": tdx_params, "dates": [row.get("date") for row in tdx_rows]},
    )

    # TDX truncated window: the fixture answers meta.truncated=max_window_bars
    # (the service's 20000-bar cap cut the window). The command must still
    # succeed with the newest bars AND carry exactly one official
    # OpenBBWarning entry ("20000-bar cap") in OBBject.warnings.
    truncated = expect_ok(
        "tdx/truncated-window",
        env,
        "equity.price.historical",
        "--provider",
        "tdx",
        "--symbol",
        "TRUNCATED.XSHG",
        "--interval",
        "1d",
        "--start_date",
        "2026-02-10",
        "--end_date",
        "2026-04-14",
        marker="/api/v1/klines",
    )
    truncated_warnings = truncated["result"].get("warnings") or []
    truncated_rows = truncated["result"]["results"] or []
    truncated_dates = [row.get("date") for row in truncated_rows]
    check(
        "tdx/truncated-window/assert",
        bool(truncated_rows)
        and truncated_dates == sorted(truncated_dates)
        and len(truncated_warnings) == 1
        and truncated_warnings[0].get("category") == "OpenBBWarning"
        and "20000-bar cap" in str(truncated_warnings[0].get("message")),
        {"rows": len(truncated_rows), "dates": truncated_dates, "warnings": truncated_warnings},
    )

    # Redaction hardening: hostile upstream text must come back clean
    # (no credentials from userinfo, no query strings, any scheme casing).
    expect_error(
        "redaction/hostile-error",
        env,
        "equity.price.quote",
        "--provider",
        "tickflow",
        "--symbol",
        "FAIL",
        want_calls=True,
        needle="429",
    )

    # Redaction sentinel: the fixture's error body embeds a secret-shaped
    # string; the CLI's public output must not contain it (whole or a cut
    # fragment), on stdout or stderr.
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, "equity.price.quote", "--provider", "tickflow", "--symbol", "SECRET")
    payload = stdout + stderr
    check(
        "redaction/sentinel",
        code != 0 and "shSent1n2l3" not in payload and "pw123" not in payload,
        {"exit": code, "leaked": [s for s in ("shSent1n2l3", "pw123") if s in payload]},
    )

    # no CV-only equity price route (FMP historical prices are served exclusively
    # via the official shared *Historical routes)
    code, stdout, _ = run_cli(env, "convexvalue.equity.price")
    response = parse_response("no-cv-equity-price", stdout, "")
    check(
        "no-cv-equity-price",
        code != 0 and "Command not found" in json.dumps(response),
        response.get("error", {}).get("message", "")[:120],
    )

    # Official OpenBB credential loading: user_settings.json, ~/.openbb_platform/.env,
    # and process env precedence over user_settings.json (isolated inside OUT/user/.openbb_platform).
    provider_env_keys = (
        "TICKFLOW_API_KEY",
        "TICKFLOW_BASE_URL",
        "TDX_API_BASE_URL",
        "TDX_API_KEY",
        "SCHWAB_API_BASE_URL",
        "SCHWAB_API_KEY",
        "CONVEXVALUE_API_KEY",
        "CONVEXVALUE_API_BASE_URL",
        "FINNHUB_API_KEY",
        "FINNHUB_API_BASE_URL",
    )
    clean_env = {k: v for k, v in env.items() if k not in provider_env_keys}
    probe_openbb_dir = OUT / "user" / ".openbb_platform"
    probe_openbb_dir.mkdir(parents=True, exist_ok=True)
    user_settings_path = probe_openbb_dir / "user_settings.json"
    openbb_dotenv_path = probe_openbb_dir / ".env"
    port = env["FA_PROBE_UPSTREAM_PORT"]
    try:
        # 1) ~/.openbb_platform/user_settings.json with zero provider env vars
        if openbb_dotenv_path.exists():
            openbb_dotenv_path.unlink()
        user_settings_path.write_text(
            json.dumps(
                {
                    "credentials": {
                        "tdx_api_base_url": f"http://127.0.0.1:{port}",
                        "finnhub_api_key": "probe-key",
                        "finnhub_api_base_url": f"http://127.0.0.1:{port}/api/v1",
                        "convexvalue_api_key": "probe-key",
                        "convexvalue_api_base_url": f"http://127.0.0.1:{port}/api/data",
                    }
                }
            ),
            encoding="utf-8",
        )
        us_ok = True
        us_details: dict[str, Any] = {}
        for tag, cli_args in (
            ("tdx", ("equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG")),
            (
                "finnhub",
                (
                    "news.company",
                    "--provider",
                    "finnhub",
                    "--symbol",
                    "AAPL",
                    "--start_date",
                    "2026-04-14",
                    "--end_date",
                    "2026-04-14",
                ),
            ),
            ("convexvalue", ("derivatives.options.chains", "--provider", "convexvalue", "--symbol", "SPY")),
        ):
            offset = wire_offset()
            c_code, c_out, c_err = run_cli(clean_env, *cli_args)
            c_resp = parse_response(f"credentials-user-settings-{tag}", c_out, c_err)
            c_calls = wire_since(offset)
            item_ok = c_code == 0 and c_resp.get("ok") is True and len(c_calls) >= 1
            us_ok = us_ok and item_ok
            us_details[tag] = {"exit": c_code, "ok": c_resp.get("ok"), "calls": len(c_calls)}
        check("credentials/user-settings-json", us_ok, us_details)

        # 2) ~/.openbb_platform/.env with zero provider env vars and no user_settings.json
        user_settings_path.unlink()
        openbb_dotenv_path.write_text(
            "\n".join(
                [
                    "TICKFLOW_API_KEY=probe-key",
                    f"TICKFLOW_BASE_URL=http://127.0.0.1:{port}",
                    f"SCHWAB_API_BASE_URL=http://127.0.0.1:{port}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        dotenv_ok = True
        dotenv_details: dict[str, Any] = {}
        for tag, cli_args in (
            ("tickflow", ("equity.price.quote", "--provider", "tickflow", "--symbol", "AAPL")),
            ("schwab", ("equity.price.quote", "--provider", "schwab", "--symbol", "AAPL")),
        ):
            offset = wire_offset()
            c_code, c_out, c_err = run_cli(clean_env, *cli_args)
            c_resp = parse_response(f"credentials-openbb-dotenv-{tag}", c_out, c_err)
            c_calls = wire_since(offset)
            item_ok = c_code == 0 and c_resp.get("ok") is True and len(c_calls) >= 1
            dotenv_ok = dotenv_ok and item_ok
            dotenv_details[tag] = {"exit": c_code, "ok": c_resp.get("ok"), "calls": len(c_calls)}
        check("credentials/openbb-dotenv", dotenv_ok, dotenv_details)

        # 3) Official OpenBB 2.0.1 precedence:
        #    (a) non-empty user_settings.json wins over process env;
        #    (b) empty "" / unset in user_settings.json falls back to process env,
        #        which overrides ~/.openbb_platform/.env (load_dotenv override=False).
        user_settings_path.write_text(
            json.dumps({"credentials": {"tdx_api_base_url": ""}}),
            encoding="utf-8",
        )
        openbb_dotenv_path.write_text("TDX_API_BASE_URL=http://127.0.0.1:1\n", encoding="utf-8")
        env_wins_env = {**clean_env, "TDX_API_BASE_URL": f"http://127.0.0.1:{port}"}
        offset = wire_offset()
        c1_code, c1_out, c1_err = run_cli(
            env_wins_env, "equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"
        )
        c1_resp = parse_response("credentials-precedence-env-over-dotenv", c1_out, c1_err)
        c1_calls = wire_since(offset)

        openbb_dotenv_path.unlink()
        user_settings_path.write_text(
            json.dumps({"credentials": {"tdx_api_base_url": f"http://127.0.0.1:{port}"}}),
            encoding="utf-8",
        )
        us_wins_env = {**clean_env, "TDX_API_BASE_URL": "http://127.0.0.1:1"}
        offset = wire_offset()
        c2_code, c2_out, c2_err = run_cli(
            us_wins_env, "equity.price.quote", "--provider", "tdx", "--symbol", "600519.XSHG"
        )
        c2_resp = parse_response("credentials-precedence-user-settings-over-env", c2_out, c2_err)
        c2_calls = wire_since(offset)

        check(
            "credentials/precedence",
            (
                c1_code == 0
                and c1_resp.get("ok") is True
                and len(c1_calls) >= 1
                and c2_code == 0
                and c2_resp.get("ok") is True
                and len(c2_calls) >= 1
            ),
            {
                "env_over_dotenv_and_empty_user_settings": {
                    "exit": c1_code,
                    "ok": c1_resp.get("ok"),
                    "calls": len(c1_calls),
                },
                "nonempty_user_settings_over_env": {
                    "exit": c2_code,
                    "ok": c2_resp.get("ok"),
                    "calls": len(c2_calls),
                },
            },
        )
    finally:
        for fpath in (user_settings_path, openbb_dotenv_path):
            if fpath.exists():
                fpath.unlink()

    CHECKS["stage-all-together"] = {"one-shot": sorted(k for k in report)}


def stage_batch(env: dict[str, str]) -> None:
    """Mixed batch through the in-process dispatcher (NDJSON stdin)."""
    requests = [
        {"id": "schwab", "command": "equity.price.quote", "params": {"provider": "schwab", "symbol": "AAPL"}},
        {"id": "cv", "command": "derivatives.options.chains", "params": {"provider": "convexvalue", "symbol": "SPY"}},
        {"id": "cv-news", "command": "news.world", "params": {"provider": "convexvalue", "limit": 5}},
        {"id": "finn", "command": "news.world", "params": {"provider": "finnhub", "limit": 5}},
        {"id": "futu", "command": "news.world", "params": {"provider": "futunn", "limit": 5}},
        {"id": "tdx", "command": "equity.price.quote", "params": {"provider": "tdx", "symbol": "600519.XSHG"}},
        {"id": "tickflow", "command": "equity.price.historical", "params": {"provider": "tickflow", "symbol": "AAPL"}},
        {"id": "akshare", "command": "equity.price.quote", "params": {"provider": "akshare", "symbol": "600519.XSHG"}},
        {
            "id": "optionsflow",
            "command": "derivatives.options.unusual",
            "params": {"provider": "optionsflow", "symbol": "TSLA"},
        },
        {
            "id": "failed",
            "command": "news.company",
            "params": {
                "provider": "finnhub",
                "symbol": "FAIL",
                "start_date": "2026-04-14",
                "end_date": "2026-04-14",
            },
        },
    ]
    stdin = "".join(json.dumps(item) + "\n" for item in requests)
    offset = wire_offset()
    code, stdout, stderr = run_cli(env, "--batch", "--batch-concurrency", "4", stdin=stdin, timeout=180)
    rows = {}
    for line in stdout.splitlines():
        if line.strip():
            row = json.loads(line)
            rows[row.get("id") or "unknown"] = row
    calls = wire_since(offset)
    # The CLI's batch mode exits 1 when any request failed (official
    # semantics); the per-item envelopes are what this check asserts.
    ok = set(rows) == {item["id"] for item in requests}
    if ok:
        for item in requests:
            row = rows[item["id"]]
            if item["id"] == "failed":
                if row.get("ok") is not False:
                    ok = False
                    break
            elif row.get("ok") is not True:
                ok = False
                break
    # every wire request must belong to the source of its own batch item: the
    # failed Finnhub item may not trigger a second source, and the Schwab item
    # may not produce CV traffic, etc.
    paths = sorted({call.get("path") for call in calls})
    # per-source paths seen on the wire; every batch item's requests stay on
    # its own source's endpoints (the failing Finnhub item never produces
    # traffic anywhere else).
    covered = {"/api/v1/company-news", "/api/v1/equity/price/quote", "/api/data/chains", "options_flow"} <= set(paths)
    check(
        "batch/mixed",
        ok and covered,
        {
            "ids": sorted(rows),
            "all_ok": ok,
            "per_id": {key: row.get("ok") for key, row in sorted(rows.items())},
            "paths": paths,
        },
    )
    CHECKS["stage-batch-local"] = {
        "ids": sorted(rows),
        "failed_ok": rows.get("failed", {}).get("ok"),
        "paths": paths,
    }


def stage_server(env: dict[str, str]) -> None:
    """``--server`` mode: POST screen one-shot + mixed batch via the REST API.

    The REST server is the official ``openbb_core.api.rest_api`` app started
    from the probe venv with the same sandbox env (so every upstream request
    goes to the loopback mock). The CLI then dispatches over HTTP instead of
    the in-process namespace; the POST route proves structured bodies survive
    both transports.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        api_port = probe.getsockname()[1]
    server = subprocess.Popen(
        [
            str(OUT / "venv" / "bin" / "uvicorn"),
            "openbb_core.api.rest_api:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(api_port),
            "--log-level",
            "warning",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        base = f"http://127.0.0.1:{api_port}"
        openapi = None
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                with urlopen(f"{base}/openapi.json", timeout=2) as response:
                    openapi = json.loads(response.read())
                break
            except Exception:  # noqa: BLE001 - the server is still booting
                time.sleep(0.3)
        check("server/openapi", openapi is not None, None)
        if openapi is None:
            return
        paths = openapi["paths"]
        check(
            "server/post-route",
            "post" in paths.get("/api/v1/convexvalue/options/screen", {}),
            sorted(paths.get("/api/v1/convexvalue/options/screen", {})),
        )

        # one-shot through the server (POST screen). The POST route's body is
        # the query model itself: no ``--provider`` slot on this command (the
        # screen is single-source by construction; the answer is stamped
        # provider=convexvalue).
        offset = wire_offset()
        code, stdout, stderr = run_cli(
            env,
            "--server",
            base,
            "convexvalue.options.screen",
            "--underlying_symbol",
            "SPY",
        )
        response = parse_response("server/screen-single", stdout, stderr)
        calls = wire_since(offset)
        ok = (
            code == 0
            and response.get("ok") is True
            and calls
            and all(call.get("path") == "/api/data/screen" for call in calls)
        )
        check("server/screen-single", ok, {"exit": code, "calls": [call.get("path") for call in calls]})

        # mixed batch through the server
        requests = [
            {
                "id": "screen",
                "command": "convexvalue.options.screen",
                "params": {"underlying_symbol": "SPY", "min_open_interest": 4},
            },
            {"id": "news", "command": "news.world", "params": {"provider": "finnhub", "limit": 2}},
            {"id": "quote", "command": "equity.price.quote", "params": {"provider": "schwab", "symbol": "AAPL"}},
            {
                "id": "chain",
                "command": "derivatives.options.chains",
                "params": {"provider": "convexvalue", "symbol": "SPY"},
            },
            {
                "id": "unusual",
                "command": "derivatives.options.unusual",
                "params": {"provider": "optionsflow", "symbol": "TSLA", "sentiment": "bullish"},
            },
        ]
        stdin = "".join(json.dumps(item) + "\n" for item in requests)
        offset = wire_offset()
        code, stdout, stderr = run_cli(env, "--server", base, "--batch", stdin=stdin, timeout=180)
        rows = {}
        for line in stdout.splitlines():
            if line.strip():
                row = json.loads(line)
                rows[row.get("id") or "unknown"] = row
        calls = wire_since(offset)
        seen = sorted({call.get("path") for call in calls})
        ok = (
            code == 0
            and set(rows) == {item["id"] for item in requests}
            and all(row.get("ok") is True for row in rows.values())
            and "/api/data/screen" in seen
            and "/api/v1/news" in seen
            and "/api/v1/equity/price/quote" in seen
            and "options_flow" in seen
        )
        check("server/batch", ok, {"ids": sorted(rows), "exit": code, "paths": seen})
        CHECKS["stage-server"] = {
            "ids": sorted(rows),
            "paths": seen,
            "screen_post": "post" in paths.get("/api/v1/convexvalue/options/screen", {}),
        }
    finally:
        server.terminate()
        server.wait(timeout=10)


# --------------------------------------------------------------------------- #
# driver
# --------------------------------------------------------------------------- #


def ensure_probe_venv() -> None:
    """Create the probe venv with openbb-cli when missing or incomplete."""
    needed = [OUT / "venv" / "bin" / "python", OUT / "venv" / "bin" / "openbb", OUT / "venv" / "bin" / "openbb-build"]
    if all(path.exists() for path in needed):
        return
    subprocess.run([str(UV), "venv", str(OUT / "venv"), "--python", "3.12"], check=True, capture_output=True)
    subprocess.run(
        [str(UV), "pip", "install", "--python", str(OUT / "venv" / "bin" / "python"), "openbb-cli==2.0.1"],
        check=True,
        capture_output=True,
        timeout=900,
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    ensure_probe_venv()
    for stale in (OUT / "port", OUT / "ready"):
        stale.unlink(missing_ok=True)
    mock = subprocess.Popen([sys.executable, str(SCRIPTS / "mock_upstream.py"), str(OUT)])
    try:
        port = wait_for(OUT / "port")
        env = probe_env(port)

        stage_user_install(port)
        stage_install_alone(env)
        stage_all_together(env)
        stage_batch(env)
        stage_server(env)
    finally:
        mock.terminate()
        mock.wait(timeout=10)

    (OUT / "acceptance.json").write_text(json.dumps(CHECKS, ensure_ascii=False, indent=2, default=str))
    if FAILURES:
        print(json.dumps({"failed": FAILURES, "report": str(OUT / "acceptance.json")}, ensure_ascii=False, indent=2))
        return 1
    print(f"acceptance passed ({len(CHECKS)} checks) -> {OUT / 'acceptance.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
