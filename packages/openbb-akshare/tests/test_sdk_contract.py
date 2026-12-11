"""The adapter's SDK calls must exist with the expected signature on the *real* akshare.

The function names drifted (``stock_zh_a_hist`` -> ``stock_zh_a_hist_em`` in
1.20.46), so a whole-module stub would hide exactly the regression that broke
the package. The check loads the installed distribution through its own
``__file__`` in a **separate interpreter** (the test process carries the
synthetic stub), then inspects signatures. Nothing is called: no network.

The adapter source is read through the *imported* ``openbb_akshare.adapter``
module (``inspect.getsource``), so the suite also passes against an installed
wheel plus ``tests/`` only — where no sibling source tree exists.
"""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import openbb_akshare.adapter as adapter_module
import pytest

EXPECTED_SIGNATURES = {
    "stock_zh_a_spot_em": [],
    "stock_zh_a_hist_em": ["symbol", "period", "start_date", "end_date", "adjust"],
    "stock_zh_a_hist_min_em": ["symbol", "start_date", "end_date", "period", "adjust"],
    "stock_individual_info_em": ["symbol"],
    "stock_hk_spot_em": [],
    "stock_hk_hist_em": ["symbol", "period", "start_date", "end_date", "adjust"],
    "stock_hk_hist_min_em": ["symbol", "period", "adjust", "start_date", "end_date"],
    # search / futures / macro surface (extended in P4)
    "stock_info_a_code_name": [],
    "stock_hk_main_board_spot_em": [],
    "futures_zh_daily_sina": ["symbol"],
    "macro_china_gdp": [],
    "macro_china_cpi": [],
    "macro_china_ppi": [],
    "macro_china_pmi": [],
    "macro_china_money_supply_em": [],
    "interest_rate_lpr_em": [],
    "interest_rate_shibor_js": [],
}

_PROBE = """
import importlib.util, inspect, json

spec = importlib.util.find_spec("akshare")
if spec is None or not spec.origin:
    raise SystemExit("akshare is not installed")
module = importlib.util.module_from_spec(spec)
# Executing the real package gives the installed module object and __file__.
spec.loader.exec_module(module)
info = {{
    "file": str(module.__file__),
    "version": getattr(module, "__version__", None),
    "params": {{}},
}}
for name in {names!r}:
    function = getattr(module, name, None)
    info["params"][name] = None if function is None else list(inspect.signature(function).parameters)
print(json.dumps(info))
"""


@pytest.fixture(scope="module")
def installed_sdk() -> dict:
    """Signatures of the installed akshare, read from its own module file."""
    code = _PROBE.format(names=sorted(EXPECTED_SIGNATURES))
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
    if completed.returncode != 0:
        pytest.skip(f"installed akshare is not importable here: {completed.stderr.strip()[:200]}")
    return json.loads(completed.stdout)


def test_the_module_is_the_installed_distribution(installed_sdk):
    module_file = Path(installed_sdk["file"])
    assert module_file.is_file(), module_file
    assert "site-packages" in module_file.parts, module_file
    # Not the test stub: the stub has no __file__ inside site-packages.
    assert module_file.name == "__init__.py", module_file


def test_installed_akshare_is_the_locked_version(installed_sdk):
    version = installed_sdk["version"]
    assert version == "1.20.74", version


@pytest.mark.parametrize("name", sorted(EXPECTED_SIGNATURES))
def test_real_sdk_function_exists_with_expected_keywords(name, installed_sdk):
    parameters = installed_sdk["params"][name]
    assert parameters is not None, f"akshare has no {name!r}: the adapter would fail at runtime"
    for keyword in EXPECTED_SIGNATURES[name]:
        assert keyword in parameters, (name, keyword, parameters)


def test_the_market_heuristic_matches_the_installed_sdk(installed_sdk):
    """akshare 1.20.74 derives the market as ``1 if symbol.startswith("6") else 0``.

    Read from the installed module file itself, so a future SDK that changes the
    rule (or adds a market argument) fails this test instead of silently routing
    Shanghai instruments to Shenzhen.
    """
    module_file = Path(installed_sdk["file"])
    hist_source = (module_file.parent / "stock" / "quote" / "stock_hist_em.py").read_text()
    assert 'market_code = 1 if symbol.startswith("6") else 0' in hist_source

    adapter = inspect.getsource(adapter_module)
    assert 'plain.startswith("6")' in adapter
    assert 'plain.startswith(("5", "9"))' in adapter


def test_retired_names_are_not_relied_upon():
    """The pre-1.20.46 spellings are gone: the adapter must not reference them."""
    text = inspect.getsource(adapter_module)
    for retired in ("ak.stock_zh_a_hist(", "ak.stock_hk_hist("):
        assert retired not in text, retired
    assert "stock_zh_a_hist_em" in text and "stock_hk_hist_em" in text
