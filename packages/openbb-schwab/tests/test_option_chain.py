"""Option chains: dte/strike_count request, official OptionsChains mapping and metadata.

The command answers with the official ``OptionsChainsData``: one row per
contract on the CLI/REST wire, a columnar pandas-ready model in Python.
The regressions here are the official-model hazards: a real ``0`` cell and a
missing cell side by side must both survive (null stays null, zero stays
zero, nothing is zipped away), and an empty chain is a success.
"""

from __future__ import annotations

import pytest
from openbb_schwab.errors import SchwabError
from openbb_schwab.flatten import flatten_schwab_chain
from openbb_schwab.models.option_chain import SchwabOptionsChainsFetcher, SchwabOptionsChainsQueryParams
from pydantic import ValidationError

from .conftest import INDEX_ALIAS_CASES, json_response

CHAIN_PATH = "/api/v1/options/chains"


def contract(**overrides):
    base = {
        "putCall": "CALL",
        "symbol": "AAPL  260909C00317500",
        "bid": 5.0,
        "ask": 5.3,
        "last": 5.07,
        "mark": 5.15,
        "bidSize": 57,
        "askSize": 16,
        "volatility": 25.62,
        "delta": 0.606,
        "gamma": 0.041,
        "theta": -0.382,
        "vega": 0.143,
        "openInterest": 360,
        "totalVolume": 1976,
        "quoteTimeInLong": 1788551999923,
        "strikePrice": 317.5,
        "daysToExpiration": 3,
        "multiplier": 100.0,
        "exerciseType": "A",
    }
    base.update(overrides)
    return base


CHAIN_PAYLOAD = {
    "symbol": "AAPL",
    "underlyingPrice": 319.97,
    "numberOfContracts": 2,
    "callExpDateMap": {"2026-09-09:3": {"317.5": [contract()]}},
    "putExpDateMap": {
        "2026-09-09:3": {
            "317.5": [contract(putCall="PUT", symbol="AAPL  260909P00317500", volatility=0.0, delta=-0.39)]
        }
    },
}


@pytest.mark.anyio
async def test_chain_request_uses_confirmed_filters(wire):
    wire.add(CHAIN_PATH, json_response(CHAIN_PAYLOAD))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": "aapl", "dte": 30, "strike_count": 10})

    assert wire.requests == [{"path": CHAIN_PATH, "params": {"symbol": "AAPL", "dte": "30", "strike_count": "10"}}]
    assert result.metadata == {"returned": 2, "contract_count": 2}


@pytest.mark.anyio
async def test_chain_result_is_the_official_model_with_two_aligned_rows(wire):
    """Two contracts, one with a quoted put (real 0 volatility sentinel -> null) and the null cells aligned."""
    wire.add(CHAIN_PATH, json_response(CHAIN_PAYLOAD))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL"})

    model = result.result
    # The provider identity of the official model: a Schwab instance of the
    # standard OptionsChainsData (shared model key, same type across rows).
    from openbb_core.provider.standard_models.options_chains import OptionsChainsData

    assert isinstance(model, OptionsChainsData)
    assert len(model.contract_symbol) == len(model.expiration) == len(model.strike) == len(model.option_type) == 2
    call, put = model.contract_symbol
    assert call == "AAPL260909C00317500" and put == "AAPL260909P00317500"
    assert model.option_type == ["call", "put"]
    assert model.underlying_symbol == ["AAPL", "AAPL"]
    assert model.underlying_price == [319.97, 319.97]
    # IV percent -> decimal (Schwab prints 25.62); the put's 0.0 is Schwab's
    # "no IV" sentinel -> None (translated in the flattener).
    assert model.implied_volatility[0] == pytest.approx(0.2562)
    assert model.implied_volatility[1] is None
    # Greeks: the call quoted, the put missing where Schwab sent none.
    assert model.delta[0] == pytest.approx(0.606)
    assert model.delta[1] == pytest.approx(-0.39)
    # Provider-only cells ride along, one cell per contract.
    assert model.break_even_price[0] is None or isinstance(model.break_even_price[0], float)
    assert model.source == ["schwab", "schwab"]
    assert model.exercise_style == ["american", "american"]


@pytest.mark.anyio
async def test_chain_cli_wire_is_one_row_per_contract(wire):
    """The serialized contract: one record per contract, official field names."""
    wire.add(CHAIN_PATH, json_response(CHAIN_PAYLOAD))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL"})

    rows = result.result.model_dump(exclude_unset=True, exclude_none=True)
    assert len(rows) == 2
    first = rows[0]
    assert first["contract_symbol"] == "AAPL260909C00317500"
    assert first["option_type"] == "call"
    assert first["source"] == "schwab"
    assert first["implied_volatility"] == pytest.approx(0.2562)
    assert "strike" in first and "expiration" in first


@pytest.mark.anyio
async def test_empty_chain_is_an_empty_success(wire):
    payload = {"symbol": "AAPL", "numberOfContracts": 0, "callExpDateMap": {}, "putExpDateMap": {}}
    wire.add(CHAIN_PATH, json_response(payload))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL"})

    assert result.metadata == {"returned": 0, "contract_count": 0}
    rows = result.result.model_dump(exclude_unset=True, exclude_none=True)
    assert rows == []


def test_flatten_conventions_and_null_sentinel():
    rows = flatten_schwab_chain(CHAIN_PAYLOAD)

    call, put = rows
    assert call["option_type"] == "call" and put["option_type"] == "put"
    assert call["implied_volatility"] == pytest.approx(0.2562)
    assert put["implied_volatility"] is None  # Schwab's <= 0 sentinel is missing data
    assert call["exercise_style"] == "american"
    assert call["contract_symbol"] == "AAPL260909C00317500"
    assert call["symbol"] == "AAPL" and call["source"] == "schwab"
    assert call["expiration"].isoformat() == "2026-09-09"
    assert call["dte"] == 3


@pytest.mark.anyio
async def test_chain_requires_positive_filters_before_any_request(wire):
    with pytest.raises(Exception):
        await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL", "dte": 0})
    assert wire.requests == []


@pytest.mark.anyio
async def test_chain_non_numeric_cell_is_a_fixed_source_error(wire):
    """bid="NaN" in one cell fails the command with the fixed message; the raw value never ships."""
    payload = {
        "symbol": "AAPL",
        "underlyingPrice": 319.97,
        "numberOfContracts": 1,
        "callExpDateMap": {"2026-09-09:3": {"317.5": [contract(bid="NaN")]}},
        "putExpDateMap": {},
    }
    wire.add(CHAIN_PATH, json_response(payload))

    with pytest.raises(SchwabError, match="Schwab option chain returned a non-numeric value"):
        await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_chain_out_of_range_cell_is_the_same_fixed_source_error(wire):
    """ask="1e999" overflows float(): same fixed error, no bare OverflowError."""
    payload = {
        "symbol": "AAPL",
        "underlyingPrice": 319.97,
        "numberOfContracts": 1,
        "callExpDateMap": {"2026-09-09:3": {"317.5": [contract(ask="1e999")]}},
        "putExpDateMap": {},
    }
    wire.add(CHAIN_PATH, json_response(payload))

    with pytest.raises(SchwabError, match="Schwab option chain returned a non-numeric value"):
        await SchwabOptionsChainsFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.parametrize("bad_symbol", [123, True])
def test_non_string_symbol_is_rejected_with_the_quoting_hint(bad_symbol):
    """Pure digits arrive as int (CLI ast.literal_eval); bool is an int subclass."""
    with pytest.raises(ValidationError, match="symbol must be a string"):
        SchwabOptionsChainsQueryParams(symbol=bad_symbol)


# ---- wire-symbol normalization (share class & index underlyings) ------------


@pytest.mark.anyio
async def test_chain_share_class_underlying_dials_the_slash_spelling(wire):
    """BRK.B dials BRK/B on /options/chains; rows keep the requested BRK.B."""
    payload = dict(CHAIN_PAYLOAD)
    payload["symbol"] = "BRK/B"
    wire.add(CHAIN_PATH, json_response(payload))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": "brk.b", "dte": 30, "strike_count": 10})

    assert wire.requests == [{"path": CHAIN_PATH, "params": {"symbol": "BRK/B", "dte": "30", "strike_count": "10"}}]
    model = result.result
    # The flattened rows carry the caller's requested spelling, not the wire form.
    assert model.underlying_symbol == ["BRK.B", "BRK.B"]


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "expected_wire"), INDEX_ALIAS_CASES[:2] + [("^VIX", "$VIX")])
async def test_chain_index_underlying_dials_the_dollar_wire_form(wire, requested, expected_wire):
    """An index alias underlying dials its $-spelling; rows keep the alias."""
    payload = dict(CHAIN_PAYLOAD)
    payload["symbol"] = expected_wire
    wire.add(CHAIN_PATH, json_response(payload))

    result = await SchwabOptionsChainsFetcher.fetch_data({"symbol": requested, "dte": 30, "strike_count": 10})

    assert wire.requests[0]["params"]["symbol"] == expected_wire
    assert result.result.underlying_symbol[0] == requested.upper()
