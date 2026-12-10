"""Shared pytest fixtures: sandbox guard + simulated upstreams (no network, no credentials)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Unique harness module name per package keeps concurrent pytest runs collision-free.
sys.path.insert(0, str(Path(__file__).resolve().parent))

os.environ.setdefault("MARKET_FIXTURE", "1")

from tickflow_harness import install_fixture, install_guard
from tickflow_harness import wire_log as _wire_log

install_guard()
if os.environ.get("MARKET_FIXTURE") == "1":
    install_fixture()


@pytest.fixture(autouse=True)
def _clear_wire_log():
    _wire_log.reset()
    yield
    _wire_log.reset()


@pytest.fixture()
def wire_log():
    """Callable returning the recorded upstream requests as list entries."""
    return _wire_log.read_lines
