"""Chain command: the 32-field request body, positional flattening, empty chains.

``derivatives.options.chains`` answers with the official ``OptionsChainsData`` (built
from the CV flattening). The regressions here are the official-model
hazards: a real ``0`` cell and a missing cell side by side must both survive
(null stays null, zero stays zero, nothing is zipped away), and an empty
chain is a success with ``[]``.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from openbb_convexvalue.errors import ConvexValueError
from openbb_convexvalue.fields import CHAIN_FIELDS
from openbb_convexvalue.models.option_chains import OptionsChainsFetcher
from pydantic import ValidationError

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


# --------------------------------------------------------------------------- #
# The client-side slicing filters (CV's upstream takes no server-side filter).
# --------------------------------------------------------------------------- #


def _multi_chain_payload() -> dict:
    """Two expirations x three strikes x both sides, all quoting 600.0.

    The expirations are computed from the current UTC day so the DTE windows
    stay stable: the near one is inside the next 10 days, the back one 100+
    days out.
    """
    from datetime import timedelta

    today = datetime.now(timezone.utc).date()
    near = (today + timedelta(days=5)).isoformat()
    back = (today + timedelta(days=120)).isoformat()
    strikes = [595.0, 600.0, 605.0]
    rows_near = [
        [
            strike,
            _fields(ticker=f"T{strike}C", contract_type="call"),
            _fields(ticker=f"T{strike}P", contract_type="put"),
        ]
        for strike in strikes
    ]
    rows_back = [
        [
            strike,
            _fields(ticker=f"T{strike}C", contract_type="call", underlying_price=610.0),
            _fields(ticker=f"T{strike}P", contract_type="put", underlying_price=610.0),
        ]
        for strike in strikes
    ]
    return {
        "symbol": "SPY",
        "params": list(CHAIN_FIELDS),
        "contract_count": 12,
        "chain": [
            {"expiration": near, "strikes": rows_near},
            {"expiration": back, "strikes": rows_back},
        ],
    }


@pytest.mark.anyio
async def test_chain_without_filters_is_the_unfiltered_read(wire):
    """All filters unset: the whole chain and the raw contract_count pass through."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY"})

    assert result.metadata == {"returned": 12, "contract_count": 12}
    assert len(result.result.strike) == 12


@pytest.mark.anyio
async def test_chain_expiration_filter_keeps_only_the_asked_dates(wire):
    payload = _multi_chain_payload()
    back = payload["chain"][1]["expiration"]
    wire.add(CHAINS_PATH, json_response(payload))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY", "expiration": back})

    assert result.metadata == {"returned": 6, "contract_count": 12}
    assert set(map(str, result.result.expiration)) == {back}


@pytest.mark.anyio
async def test_chain_dte_option_type_and_strike_filters_and_together(wire):
    """dte_max keeps only the near expiration; option_type and the strike
    window slice the remaining rows; metadata keeps the raw count."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = await OptionsChainsFetcher.fetch_data(
        {"symbol": "SPY", "dte_max": 10, "option_type": "call", "strike_min": 596, "strike_max": 604}
    )

    assert result.metadata == {"returned": 1, "contract_count": 12}
    assert result.result.strike == [600.0]
    assert result.result.option_type == ["call"]


@pytest.mark.anyio
async def test_chain_strike_count_keeps_the_strikes_nearest_the_money_per_expiration(wire):
    """strike_count=1: one strike per expiration, nearest that chain's own
    underlying price (600 wins at 600.0, 605 wins at 610.0)."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY", "strike_count": 1})

    assert result.metadata == {"returned": 4, "contract_count": 12}
    assert sorted(set(result.result.strike)) == [600.0, 605.0]


@pytest.mark.anyio
async def test_chain_strike_count_without_a_usable_underlying_price_uses_the_strike_midpoint(wire):
    """The reference ATM price falls back to the expiration's remaining unique
    strike midpoint when no row prints a finite positive underlying price."""
    payload = _multi_chain_payload()
    for block in payload["chain"]:
        for row in block["strikes"]:
            row[1] = _fields(ticker="T", contract_type="call", underlying_price=None)
            row[2] = _fields(ticker="T", contract_type="put", underlying_price=None)
    wire.add(CHAINS_PATH, json_response(payload))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY", "strike_count": 1})

    # midpoint(595, 605) = 600 -> 600 is the nearest strike of both expirations
    assert result.metadata == {"returned": 4, "contract_count": 12}
    assert sorted(set(result.result.strike)) == [600.0]


@pytest.mark.anyio
async def test_chain_zero_matching_filters_is_an_empty_success_with_the_raw_count(wire):
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = await OptionsChainsFetcher.fetch_data({"symbol": "SPY", "expiration": "2020-01-01"})

    assert result.metadata == {"returned": 0, "contract_count": 12}
    assert result.result.model_dump(exclude_unset=True, exclude_none=True) == []


@pytest.mark.parametrize(
    "filters",
    [
        {"expiration": 20260918},
        {"expiration": True},
        {"expiration": ""},
        {"expiration": "2026-09-18,,2026-12-18"},
        {"expiration": "2026/09/18"},
        {"expiration": "20260918"},
        {"expiration": "2026-W37-5"},
        {"expiration": "2026-02-30"},
        {"dte_min": True},
        {"dte_max": False},
        {"dte_min": 30, "dte_max": 5},
        {"option_type": 1},
        {"option_type": "straddle"},
        {"strike_min": True},
        {"strike_min": float("nan")},
        {"strike_max": float("inf")},
        {"strike_min": 600, "strike_max": 400},
        {"strike_count": True},
        {"strike_count": 0},
        {"strike_count": "true"},
        {"strike_count": "False"},
        {"dte_min": "true"},
        {"strike_min": "FALSE"},
        {"option_type": True},
    ],
)
def test_chain_filters_reject_invalid_values_before_any_request(wire, filters):
    with pytest.raises(ValidationError):
        OptionsChainsFetcher.transform_query({"symbol": "SPY", **filters})
    assert wire.requests == []


def test_chain_option_type_accepts_case_insensitive_spelling():
    assert OptionsChainsFetcher.transform_query({"symbol": "SPY", "option_type": "CALL"}).option_type == "call"
    assert OptionsChainsFetcher.transform_query({"symbol": "SPY", "option_type": "Put"}).option_type == "put"


def test_chain_int_or_bool_symbol_is_a_clean_validation_error_not_attributeerror(wire):
    """The strict str-only symbol override: the CLI's typed bare token is a
    parameter error with the quoting hint, never the standard model's raw
    ``AttributeError`` (``int.upper()``)."""
    for bad in (1067983, True):
        with pytest.raises(ValidationError, match="quote pure digits"):
            OptionsChainsFetcher.transform_query({"symbol": bad})
    assert wire.requests == []


# --------------------------------------------------------------------------- #
# End-to-end through the OpenBB Core command runner (obb.derivatives.options.chains):
# Core's ExtraParams dataclass validates/coerces every SDK/CLI value BEFORE
# transform_query, so the strict gates must hold at that layer too.
# --------------------------------------------------------------------------- #


def _run_chains(**extra):
    """One real ``obb.derivatives.options.chains`` call against the mocked wire."""
    import warnings

    from openbb import obb

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return obb.derivatives.options.chains(symbol="SPY", provider="convexvalue", **extra)


@pytest.mark.anyio
async def test_runner_option_type_call_normalizes_and_other_strings_reject(wire):
    """F2: the plain ``str`` annotation lets 'CALL'/' Put ' through Core's
    choice gate; they normalize to 'call'/'put'; an unknown string and a
    non-string fail with 0 upstream requests."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = _run_chains(option_type="CALL")
    assert set(result.results.option_type) == {"call"}
    result = _run_chains(option_type=" Put ")
    assert set(result.results.option_type) == {"put"}
    with pytest.raises(Exception, match="option_type"):
        _run_chains(option_type="straddle")
    with pytest.raises(Exception, match="option_type"):
        _run_chains(option_type=123)
    # the two successful reads were the only upstream calls
    assert len(wire.requests) == 2


@pytest.mark.parametrize(
    "filters",
    [
        {"dte_min": True},
        {"dte_max": False},
        {"strike_min": True},
        {"strike_max": False},
        {"strike_count": True},
        {"strike_count": False},
        {"strike_count": "true"},
        {"strike_count": "False"},
        {"dte_min": "true"},
        {"option_type": True},
    ],
)
def test_runner_bool_filters_fail_before_any_upstream_request(wire, filters):
    """F1: Core's ExtraParams lax int/float would coerce True/False to 1/0
    (inside the ge bounds, firing a request); the trailing exact ``bool``
    union member keeps the bool intact so the fetcher rejects it with 0
    requests."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    with pytest.raises(Exception):
        _run_chains(**filters)
    assert wire.requests == []


@pytest.mark.parametrize(
    "filters",
    [
        {"dte_min": "30"},
        {"strike_min": 500},
        {"strike_min": 500.5},
        {"strike_min": "500.5"},
        {"strike_count": "10"},
        # the REST string forms the bool-first union used to swallow as booleans:
        {"dte_min": "0"},
        {"dte_min": "1"},
        {"dte_max": "1"},
        {"strike_min": "0"},
        {"strike_max": "1"},
        {"strike_count": "1"},
        # and the plain int/float 0/1 forms:
        {"dte_min": 0},
        {"dte_min": 1},
        {"dte_max": 1},
        {"strike_min": 0},
        {"strike_max": 1},
        {"strike_count": 1},
    ],
)
@pytest.mark.anyio
async def test_runner_numeric_string_and_int_inputs_still_validate(wire, filters):
    """The lax companions of the ``bool`` member: REST/SDK string and plain
    int/float forms keep coercing exactly as before — ``0``/``1`` (the REST
    query-string ``dte_min=0`` case) resolve to numbers, never booleans."""
    wire.add(CHAINS_PATH, json_response(_multi_chain_payload()))

    result = _run_chains(**filters)
    assert result.results is not None
    assert len(wire.requests) == 1


def test_reference_json_advertises_numeric_types_for_the_cv_chain_filters():
    """The rebuilt command reference must advertise the numeric types as
    primary (``int``/``float``, not ``bool | None``): the REST layer and the
    docs read these types from ``reference.json``."""
    import inspect
    import json
    from pathlib import Path

    import openbb

    reference = Path(inspect.getfile(openbb)).parent / "assets" / "reference.json"
    with open(reference) as f:
        ref = json.load(f)

    params = ref["paths"]["/derivatives/options/chains"]["parameters"]["convexvalue"]
    types = {entry["name"]: entry["type"] for entry in params}
    assert types["dte_min"] == "int | None"
    assert types["dte_max"] == "int | None"
    assert types["strike_min"] == "float | None"
    assert types["strike_max"] == "float | None"
    assert types["strike_count"] == "int | None"
    assert types["option_type"] == "str | None"
