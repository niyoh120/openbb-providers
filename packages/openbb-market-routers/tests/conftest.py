"""Shared fixtures: synthetic providers installed into the real OpenBB registry machinery.

``openbb_market_routers`` imports no provider package; an installed
``openbb-<source>`` wheel contributes an ``openbb_provider_extension`` entry
point that OpenBB core loads into its provider registry. These tests emulate
exactly that contribution with synthetic providers whose fetchers are
registered under the official standard model names.

The router is built lazily (first ``router`` attribute access), so each
factory call runs in a fresh subprocess: the ``@router.command`` decorators
evaluate at import/attribute time against that interpreter's registry — the
same way core loads them at startup. Subprocess isolation also keeps the
process-wide singletons (ProviderInterface, RouterLoader cache) from leaking
between cases.
"""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parent.parent

#: The synthetic-provider preamble injected into every subprocess test:
#: builds ``fake_provider(name, models)`` whose fetchers pass core's
#: RegistryMap inspection (query_params_type/data_type via Fetcher generics).
FAKE_PROVIDER_PREAMBLE = """
# The fetcher classes live in an on-disk module: RegistryMap._extract_info
# calls inspect.getfile on every class in the MRO, which fails for classes
# defined via exec/stdin ("source code not available").
from tests_tmp.fake_provider_module import FakeFetcher, FakeData, FakeQueryParams
from openbb_core.provider.abstract.provider import Provider


def fake_provider(name: str, models: tuple[str, ...]) -> Provider:
    return Provider(
        name=name,
        description=f"synthetic provider {name}",
        fetcher_dict={model: FakeFetcher for model in models},
    )
"""


def run_router_scenario(code: str, providers: list[tuple[str, tuple[str, ...]]]) -> dict:
    """Run a router scenario in a fresh interpreter and return its JSON result.

    The subprocess patches ``RegistryLoader.from_extensions`` to return a
    registry holding the synthetic providers, then mimics RouterLoader's
    startup: it includes each namespace router (the core-extension entry-point
    load path) under ``/<entry-point-name>`` and hands the combined router plus
    the module to the scenario snippet.
    """
    provider_lines = "\n".join(
        f"registry.include_provider(provider=fake_provider({name!r}, {models!r}))" for name, models in providers
    )
    # Assembled without textwrap.dedent: the preamble lines carry no leading
    # whitespace, so a common-prefix dedent over the whole template would be a
    # no-op and leave the template indentation in place (IndentationError).
    body = "\n".join(
        [
            "import json, sys",
            f"sys.path.insert(0, {str(PACKAGE_ROOT.parent.parent)!r})",
            f"sys.path.insert(0, {str(PACKAGE_ROOT / 'tests')!r})",
            FAKE_PROVIDER_PREAMBLE.strip(),
            "from openbb_core.provider.registry import Registry, RegistryLoader",
            "registry = Registry()",
            provider_lines,
            "RegistryLoader.from_extensions = classmethod(lambda cls: registry)",
            "",
            "import openbb_market_routers  # lazy: no registry work happens here",
            "from openbb_core.app.router import Router as _Router",
            "# Mimic RouterLoader.from_extensions: include each core-extension entry-point",
            "# router under /<entry-point-name> (the entry points are equity/options/news).",
            "router = _Router(prefix='', description='combined')",
            "for _name in ('equity', 'options', 'news'):",
            "    router.include_router(router=getattr(openbb_market_routers, _name), prefix=f'/{_name}')",
            "",
            "def __scenario(router, package):",
            textwrap.indent(code, "    "),  # scenario body runs as statements
            "try:",
            "    result = __scenario(router, openbb_market_routers)",
            "except Exception as exc:  # noqa: BLE001 - report the failure as data",
            '    result = "__error__ " + type(exc).__name__ + ": " + str(exc)',
            'print("RESULT-JSON-START")',
            "print(json.dumps(result))",
            'print("RESULT-JSON-END")',
            "",
        ]
    )
    completed = subprocess.run(
        [sys.executable, "-c", body],
        capture_output=True,
        text=True,
        timeout=180,
    )
    output = completed.stdout
    if "RESULT-JSON-START" not in output:
        tail = completed.stdout[-2000:] + "\n" + completed.stderr[-2000:]
        raise AssertionError(f"scenario crashed before producing a result:\n{tail}")
    payload = output.split("RESULT-JSON-START")[1].split("RESULT-JSON-END")[0].strip()
    result = json.loads(payload)
    if isinstance(result, str) and result.startswith("__error__ "):
        raise AssertionError(f"scenario raised: {result.removeprefix('__error__ ')}")
    return result


@pytest.fixture
def router_scenario():
    """Expose the subprocess scenario runner plus the package root path."""
    return run_router_scenario
