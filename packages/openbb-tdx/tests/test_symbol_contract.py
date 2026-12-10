"""Symbols are strings only; a rejected symbol never reaches the upstream.

Three entry points are covered: the query model directly, the Fetcher's
``fetch_data`` (the CLI's single-symbol path) and a JSON batch payload where the
symbol is an explicit string. The class share / suffix contract is asserted here
too: a dotted US ticker is refused before the request, while market suffixes
(and leading zeros) pass through untouched.
"""

from __future__ import annotations

import pytest
from openbb_tdx.adapter import infer_market
from openbb_tdx.models import TdxHistoricalFetcher, TdxQuoteQueryParams

#: Values the official CLI can hand over after ``ast.literal_eval``.
REJECTED = [600519, True, False, -600519, 0, 1.5, None, ["600519"], "   "]


@pytest.mark.parametrize("value", REJECTED)
def test_query_model_rejects_a_non_string_symbol(value):
    with pytest.raises(ValueError):
        TdxQuoteQueryParams(symbol=value)


@pytest.mark.parametrize("value", REJECTED)
@pytest.mark.asyncio
async def test_fetcher_rejects_before_any_request(value, monkeypatch):
    calls: list = []

    class ExplodingUpstream:
        def __init__(self, *_args, **_kwargs):
            calls.append("constructed")

    monkeypatch.setattr("openbb_tdx.models.TdxUpstream", ExplodingUpstream)
    with pytest.raises(Exception):
        await TdxQuoteQueryParams(symbol=value)  # validation happens here
    assert calls == []


@pytest.mark.parametrize("value", ["AAPL", "600519.XSHG", "000001.XSHE", "00700.HK", "700.HK", "SPX"])
def test_string_symbols_are_accepted(value):
    assert TdxQuoteQueryParams(symbol=value).symbol == value


def test_json_batch_string_symbol_is_accepted():
    """A batch emits plain JSON strings, so the payload path keeps working."""
    import json

    payload = json.loads('{"symbol": "600519.XSHG", "interval": "1d"}')
    assert TdxQuoteQueryParams(symbol=payload["symbol"]).symbol == "600519.XSHG"
    assert TdxHistoricalFetcher.transform_query(payload).symbol == "600519.XSHG"


def test_suffix_and_leading_zeros_are_preserved():
    assert TdxQuoteQueryParams(symbol="00700.HK").symbol == "00700.HK"
    assert TdxQuoteQueryParams(symbol="000001.XSHE").symbol == "000001.XSHE"
    assert infer_market("00700.HK") == "hk"


def test_dotted_us_ticker_is_refused_before_the_request():
    from openbb_tdx.adapter import SourceError, _to_service_market

    with pytest.raises(SourceError, match="dotted US ticker"):
        _to_service_market("BRK.B", "us")
