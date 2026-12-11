"""Chain command: the 32-field request body, positional flattening, empty chains.

``derivatives.options.chains`` answers with the official ``OptionsChainsData`` (built
from the CV flattening). The regressions here are the official-model
hazards: a real ``0`` cell and a missing cell side by side must both survive
(null stays null, zero stays zero, nothing is zipped away), and an empty
chain is a success with ``[]``.
"""

from __future__ import annotations

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.fields import CHAIN_FIELDS
from openbb_convexvalue.models.option_chains import OptionsChainsFetcher

from .conftest import json_response

CHAINS_PATH = "/api/data/chains"


def _fields(**overrides):
    """A positional field array ordered like CHAIN_FIELDS."""
    values = {name: None for name in CHAIN_FIELDS}
    values.update(
        {
            "ticker": "SPY   260918C00600000",
            "contract_type": "call",
            "exercise_style": "american",
            "shares_per_contract": 100,
            "delta": 0.52,
            "gamma": 0.02,
            "theta": -0.11,
            "vega": 0.21,
            "implied_volatility": 0.18,
            "bid": 3.1,
            "ask": 3.2,
            "midpoint": 3.15,
            "fair_market_value": 3.12,
            "break_even_price": 603.15,
            "open_interest": 1200,
            "day_volume": 340,
            "day_open": 3.0,
            "day_high": 3.4,
            "day_low": 2.9,
            "day_close": 3.15,
            "day_previous_close": 3.05,
            "day_change": 0.1,
            "day_change_percent": 3.28,
            "day_vwap": 3.18,
            "underlying_symbol": "SPY",
            "underlying_price": 600.0,
            "underlying_change_to_break_even": 3.15,
            "trade_price": 3.13,
            "fetched_at": "1789000000000000000",
        }
    )
    values.update(overrides)
    return [values[name] for name in CHAIN_FIELDS]


CHAIN_PAYLOAD = {
    "symbol": "SPY",
    "params": list(CHAIN_FIELDS),
    "contract_count": 2,
    "chain": [
        {
            "expiration": "2026-09-18",
            "strikes": [
                [600.0, _fields(), [None] * len(CHAIN_FIELDS)],
                [605.0, [None] * len(CHAIN_FIELDS), _fields(contract_type="put", ticker="SPY   260918P00605000")],
            ],
        }
    ],
}


@pytest.mark.anyio
async def test_chain_request_has_the_32_field_contract(wire):
    wire.add(CHAINS_PATH, json_response(CHAIN_PAYLOAD))

    await OptionsChainsFetcher.fetch_data({"symbol": "spy"})

    assert len(wire.requests) == 1
    request = wire.requests[0]
    assert request["path"] == CHAINS_PATH
    assert request["body"]["symbol"] == "SPY"
    assert request["body"]["params"] == list(CHAIN_FIELDS)
    assert len(request["body"]["params"]) == 32


@pytest.mark.anyio
async def test_empty_chain_is_an_empty_result_not_an_error(wire):
    wire.add(CHAINS_PATH, json_response({"symbol": "SPY", "chain": [], "contract_count": 0}))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    assert result.metadata == {"returned": 0, "contract_count": 0}
    assert result.result.model_dump(exclude_unset=True, exclude_none=True) == []


# --------------------------------------------------------------------------- #
# The public standard OptionsChains command (official OptionsChainsData).


@pytest.mark.anyio
async def test_standard_chains_maps_to_the_official_model(wire):
    """Two contracts: quoted call + put with a real 0 volume; every column aligned."""
    wire.add(CHAINS_PATH, json_response(CHAIN_PAYLOAD))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    model = result.result
    from openbb_core.provider.standard_models.options_chains import OptionsChainsData

    assert isinstance(model, OptionsChainsData)
    assert len(model.contract_symbol) == len(model.expiration) == len(model.strike) == len(model.option_type) == 2
    call, put = model.contract_symbol
    assert call == "SPY   260918C00600000" and put == "SPY   260918P00605000"  # CV prints the OCC symbol space-padded
    assert model.option_type == ["call", "put"]
    assert model.underlying_symbol == ["SPY", "SPY"]
    # CV prints IV/change_percent as decimals: passthrough, no double conversion.
    assert model.implied_volatility[0] == pytest.approx(0.18)
    # Provider-only cells ride along, one cell per contract.
    assert model.break_even_price[0] == pytest.approx(603.15)
    assert model.vwap[0] == pytest.approx(3.18)
    assert model.source == ["convexvalue", "convexvalue"]


@pytest.mark.anyio
async def test_standard_chains_keeps_real_zero_and_missing_cells_aligned(wire):
    """One contract quoted (bid 3.1), one side all-None: null stays null, zero stays zero."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [
            {
                "expiration": "2026-09-18",
                "strikes": [
                    [600.0, _fields(day_volume=0, day_change_percent=None, delta=None), [None] * len(CHAIN_FIELDS)]
                ],
            }
        ],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    model = result.result
    assert len(model.contract_symbol) == 1
    # A real 0 is data.
    assert model.volume == [0]
    # Missing cells stay None on the same column.
    assert model.delta == [None]
    assert model.change_percent == [None]
    assert model.bid == [pytest.approx(3.1)]


@pytest.mark.anyio
async def test_standard_chains_wire_is_one_row_per_contract(wire):
    """The serialized contract: one record per contract, official field names."""
    wire.add(CHAINS_PATH, json_response(CHAIN_PAYLOAD))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    rows = result.result.model_dump(exclude_unset=True, exclude_none=True)
    assert len(rows) == 2
    assert rows[0]["contract_symbol"] == "SPY   260918C00600000"
    assert rows[0]["source"] == "convexvalue"
    assert "strike" in rows[0] and "expiration" in rows[0]


@pytest.mark.anyio
async def test_standard_chains_empty_is_an_empty_success(wire):
    wire.add(CHAINS_PATH, json_response({"symbol": "SPY", "chain": [], "contract_count": 0}))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    assert result.metadata == {"returned": 0, "contract_count": 0}
    assert result.result.model_dump(exclude_unset=True, exclude_none=True) == []


@pytest.mark.anyio
async def test_chain_non_numeric_cell_is_a_fixed_source_error(wire):
    """bid="NaN" in one positional cell fails the command with the fixed message."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [{"expiration": "2026-09-18", "strikes": [[600.0, _fields(bid="NaN"), [None] * len(CHAIN_FIELDS)]]}],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    with pytest.raises(ConvexValueError, match="ConvexValue option chain returned a non-numeric value"):
        await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})


@pytest.mark.anyio
async def test_chain_out_of_range_cell_is_the_same_fixed_source_error(wire):
    """implied_volatility="1e999" overflows float(): same fixed error, no bare OverflowError."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [
            {
                "expiration": "2026-09-18",
                "strikes": [[600.0, _fields(implied_volatility="1e999"), [None] * len(CHAIN_FIELDS)]],
            }
        ],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    with pytest.raises(ConvexValueError, match="ConvexValue option chain returned a non-numeric value"):
        await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})


@pytest.mark.anyio
async def test_chain_finite_values_and_real_zero_stay_data(wire):
    """Control: numeric strings and a real zero keep flowing; null stays null."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [
            {
                "expiration": "2026-09-18",
                "strikes": [[600.0, _fields(bid="3.05", day_volume=0, theta=None), [None] * len(CHAIN_FIELDS)]],
            }
        ],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    model = result.result
    assert model.bid == [pytest.approx(3.05)]  # numeric string is data
    assert model.volume == [0]  # a real zero is data
    assert model.theta == [None]  # null stays null


@pytest.mark.anyio
@pytest.mark.parametrize(
    "bad_strike",
    ["NaN", "Infinity", "-Infinity", "1e999", 10**400, "bad-strike", None, True],
)
async def test_chain_non_numeric_or_non_finite_strike_is_a_fixed_source_error(wire, bad_strike):
    """A malformed or non-finite strike fails with the fixed source error and no raw echo."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [{"expiration": "2026-09-18", "strikes": [[bad_strike, _fields(), [None] * len(CHAIN_FIELDS)]]}],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    with pytest.raises(ConvexValueError, match="ConvexValue option chain returned a non-numeric value") as exc_info:
        await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    assert exc_info.value.__cause__ is None
    assert str(exc_info.value) == "ConvexValue option chain returned a non-numeric value"


@pytest.mark.anyio
async def test_chain_numeric_string_strike_stays_data(wire):
    """Control: a finite numeric string strike parses cleanly."""
    payload = {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 1,
        "chain": [{"expiration": "2026-09-18", "strikes": [["600.5", _fields(), [None] * len(CHAIN_FIELDS)]]}],
    }
    wire.add(CHAINS_PATH, json_response(payload))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    assert result.result.strike == [pytest.approx(600.5)]
