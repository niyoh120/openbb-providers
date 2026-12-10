"""Request log shared by fixture transports and stub SDKs (per test package)."""

from __future__ import annotations

import json
from pathlib import Path

_LOG_PATH = Path(__file__).resolve().parent.parent.parent / "requests.ndjson"


def reset() -> None:
    _LOG_PATH.write_text("")


def append(entry: list) -> None:
    with _LOG_PATH.open("a") as file:
        print(json.dumps(entry), file=file)


def read_lines() -> list[list]:
    text = _LOG_PATH.read_text()
    return [json.loads(line) for line in text.splitlines() if line]
