"""Quote command: request shape, null preservation and redacted failures."""

from __future__ import annotations

import pytest
from openbb_schwab.errors import EmptyResponseError, SchwabError, redact_text
from openbb_schwab.models.quote import SchwabQuoteFetcher, SchwabQuoteQueryParams
from pydantic import ValidationError

from .conftest import INDEX_ALIAS_CASES, json_response

QUOTE_PATH = "/api/v1/equity/price/quote"

QUOTE_PAYLOAD = {
    "AAPL": {
        "assetMainType": "EQUITY",
        "symbol": "AAPL",
        "description": "Apple Inc.",
        "quote": {
            "lastPrice": 255.25,
            "bidPrice": 255.2,
            "bidSize": 3,
            "askPrice": 255.3,
            "askSize": 2,
            "openPrice": 254.0,
            "highPrice": 257.0,
            "lowPrice": 253.5,
            "closePrice": 254.8,
            "totalVolume": 41_000_000,
            "netChange": 0.45,
            "netPercentChange": 0.18,
            "52WeekHigh": 280.0,
            "52WeekLow": 170.0,
        },
    }
}


@pytest.mark.anyio
async def test_quote_request_and_row(wire):
    wire.add(QUOTE_PATH, json_response(QUOTE_PAYLOAD))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "aapl"})

    assert wire.requests == [{"path": QUOTE_PATH, "params": {"symbols": "AAPL"}}]
    assert len(rows) == 1
    row = rows[0].model_dump()
    assert row["symbol"] == "AAPL"
    assert row["last_price"] == 255.25
    assert row["change_percent"] == pytest.approx(0.0018)
    assert row["year_low"] == 170.0
    assert row["source"] == "schwab"


@pytest.mark.anyio
async def test_quote_null_cells_are_data_not_errors(wire):
    payload = {"AAPL": {"symbol": "AAPL", "description": None, "quote": {"lastPrice": None}}}
    wire.add(QUOTE_PATH, json_response(payload))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})

    assert len(rows) == 1  # the symbol answered; a null quote is still its row
    assert rows[0].last_price is None
    assert rows[0].name is None


@pytest.mark.anyio
async def test_quote_invalid_symbols_is_an_error(wire):
    wire.add(QUOTE_PATH, json_response({"errors": {"invalidSymbols": ["$NDX"]}}))

    with pytest.raises(SchwabError, match="invalid symbols"):
        await SchwabQuoteFetcher.fetch_data({"symbol": "NDX"})


@pytest.mark.anyio
async def test_quote_missing_entry_is_an_empty_response(wire):
    wire.add(QUOTE_PATH, json_response({"symbol": "AAPL"}))

    with pytest.raises(EmptyResponseError):
        await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_service_503_has_an_actionable_message(wire):
    wire.add(QUOTE_PATH, json_response({"detail": "unauthenticated"}, status=503))

    with pytest.raises(SchwabError, match="not authenticated"):
        await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
async def test_error_message_is_redacted(wire, monkeypatch):
    monkeypatch.setenv("SCHWAB_API_KEY", "secret-service-key")
    wire.add(
        QUOTE_PATH,
        json_response({"detail": 'bad key "secret-service-key" plus https://u:p@gw.example/x?token=zz'}, status=500),
    )

    with pytest.raises(SchwabError) as excinfo:
        await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})

    message = str(excinfo.value)
    assert "secret-service-key" not in message
    assert "token" not in message and "u:p" not in message
    assert "***" in message


def test_userinfo_and_queries_are_stripped_at_any_position():  # noqa: C901
    message = redact_text(
        "dial https://alice:pass@gw.example/x failed, fallback http://bob:hush@10.0.0.1:8080/y?z=1 too"
    )

    assert "alice" not in message and "PASSWORD" not in message
    assert "bob" not in message and "hush" not in message
    assert "?z=1" not in message and "z=1" not in message
    assert "gw.example/x" in message and "10.0.0.1:8080/y" in message


@pytest.mark.parametrize("bad_symbol", [123, True])
def test_non_string_symbol_is_rejected_with_the_quoting_hint(bad_symbol):
    """Pure digits arrive as int (CLI ast.literal_eval); bool is an int subclass."""
    with pytest.raises(ValidationError, match="symbol must be a string"):
        SchwabQuoteQueryParams(symbol=bad_symbol)


REDACT_CASES = [
    # (label, message, forbidden substrings, kept substrings)
    (
        "uppercase scheme userinfo",
        "failed HTTPS://alice:pass@GW.example/x",
        ("alice", "PASSWORD", "jeucdygj"),
        ("GW.example/x",),
    ),
    (
        "prefixed message",
        "upstream said https://bob:hush@gw.example/a?token=zz please retry",
        ("bob", "PASSWORD", "ncq3cq7a", "token"),
        ("gw.example/a", "upstream said"),
    ),
    (
        "several urls in one body",
        "see https://u1:p1@a.example/1 and https://u2:p2@b.example/2?q=1 later",
        ("u1", "p1", "u2", "p2", "q=1"),
        ("a.example/1", "b.example/2"),
    ),
    (
        "spliced exception chain",
        "outer: inner https://carol:{{PASSWORD_fvkbdddg}}@c.example/z",
        ("carol", "PASSWORD", "fvkbdddg"),
        ("c.example/z",),
    ),
    (
        "mangled base url",
        "base ht!tp:///bad, retry https://u:p@h.example/y",
        ("u:p",),
        ("h.example/y",),
    ),
    (
        "schemeless credentials blob",
        "connect user:{{PASSWORD_dnvbmnlv}}@host.example failed",
        ("PASSWORD", "dnvbmnlv"),
        ("***@host.example",),
    ),
    (
        "benign colons stay untouched",
        "ratio 1:2, time 12:30:00, port 127.0.0.1:8080",
        (),
        ("1:2", "12:30:00", "127.0.0.1:8080"),
    ),
]


@pytest.mark.parametrize(
    ("label", "message", "forbidden", "kept"), REDACT_CASES, ids=[case[0] for case in REDACT_CASES]
)
def test_redaction_boundaries(label, message, forbidden, kept):
    cleaned = redact_text(message)

    for fragment in forbidden:
        assert fragment not in cleaned, (label, cleaned)
    for fragment in kept:
        assert fragment in cleaned, (label, cleaned)


def test_configured_key_masked_at_every_occurrence(monkeypatch):
    monkeypatch.setenv("SCHWAB_API_KEY", "Vt21fixturekey")

    cleaned = redact_text("key Vt21fixturekey at https://k:Vt21fixturekey@h/x and Vt21fixturekey again")

    assert "Vt21fixturekey" not in cleaned
    assert cleaned.count("***") >= 2  # the two plaintext occurrences; the userinfo one lost its segment entirely


# ---- wire-symbol normalization (share classes & index aliases) --------------


def _quote_entry(symbol: str) -> dict:
    entry = dict(QUOTE_PAYLOAD["AAPL"])
    entry["symbol"] = symbol
    return entry


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("requested", "expected_wire"),
    [("brk.b", "BRK/B"), ("bf.b", "BF/B"), ("hei.a", "HEI/A"), ("BRK.B", "BRK/B")],
)
async def test_share_class_ticker_dials_the_slash_spelling_and_rows_keep_the_request(wire, requested, expected_wire):
    """Multi-class US tickers travel as BRK/B; the row's symbol stays BRK.B."""
    wire.add(QUOTE_PATH, json_response({expected_wire: _quote_entry(expected_wire)}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": requested})

    assert wire.requests == [{"path": QUOTE_PATH, "params": {"symbols": expected_wire}}]
    assert len(rows) == 1
    assert rows[0].symbol == requested.upper()  # the caller's spelling round-trips


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "expected_wire"), [("0700.HK", "0700.HK"), ("600519.SH", "600519.SH")])
async def test_exchange_suffixes_are_never_share_classes(wire, requested, expected_wire):
    """Multi-letter suffixes are exchange codes and pass through untouched."""
    wire.add(QUOTE_PATH, json_response({expected_wire: _quote_entry(expected_wire)}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": requested})

    assert wire.requests == [{"path": QUOTE_PATH, "params": {"symbols": expected_wire}}]
    assert rows[0].symbol == expected_wire


@pytest.mark.anyio
@pytest.mark.parametrize(("requested", "expected_wire"), INDEX_ALIAS_CASES)
async def test_index_aliases_dial_the_dollar_wire_form(wire, requested, expected_wire):
    """Every alias (SPX/^GSPC/^SPX/...) dials the $-spelling with indicative=true."""
    wire.add(QUOTE_PATH, json_response({expected_wire: _quote_entry(expected_wire)}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": requested})

    assert wire.requests == [{"path": QUOTE_PATH, "params": {"symbols": expected_wire, "indicative": "true"}}]
    assert rows[0].symbol == requested.upper()


# ---- extended-hours rollover, regular/reference blocks and warning ----------


@pytest.mark.anyio
async def test_quote_exposes_reference_name_regular_and_extended_fields_and_warns_before_rollover(wire):
    """Before Schwab's ~03:30 ET closePrice rollover, extended hours mixes two sessions; warn and expose both."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from openbb_core.app.model.abstract.warning import OpenBBWarning

    et = ZoneInfo("America/New_York")
    regular_ms = int(datetime(2026, 12, 17, 16, 0, 0, tzinfo=et).timestamp() * 1000)
    premarket_ms = int(datetime(2026, 12, 18, 3, 20, 0, tzinfo=et).timestamp() * 1000)
    payload = {
        "DELL": {
            "symbol": "DELL",
            "reference": {"description": "DELL TECHNOLOGIES IN C"},
            "quote": {
                "lastPrice": 336.79,
                "closePrice": 322.70,
                "netChange": 14.09,
                "netPercentChange": 4.37,
                "postMarketChange": -12.97,
                "postMarketPercentChange": -3.71,
                "tradeTime": premarket_ms,
                "securityStatus": "Normal",
            },
            "regular": {
                "regularMarketLastPrice": 349.76,
                "regularMarketNetChange": 27.06,
                "regularMarketPercentChange": 8.39,
                "regularMarketTradeTime": regular_ms,
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    with pytest.warns(OpenBBWarning, match=r"closePrice rollover.*\+4\.37%.*extended_change_percent.*-3\.71%"):
        rows = await SchwabQuoteFetcher.fetch_data({"symbol": "DELL"})

    row = rows[0]
    assert row.name == "DELL TECHNOLOGIES IN C"
    assert row.last_price == 336.79
    assert row.close == 349.76
    assert row.prev_close == 322.70
    assert row.change == 14.09
    assert row.change_percent == pytest.approx(0.0437)
    assert row.regular_change == 27.06
    assert row.regular_change_percent == pytest.approx(0.0839)
    assert row.extended_change == -12.97
    assert row.extended_change_percent == pytest.approx(-0.0371)
    assert row.market_status == "pre_market"
    assert row.last_timestamp == datetime(2026, 12, 18, 3, 20, 0)
    assert row.regular_timestamp == datetime(2026, 12, 17, 16, 0, 0)


@pytest.mark.anyio
async def test_quote_after_rollover_does_not_warn_when_close_matches_prev_close(wire):
    """After rollover (closePrice == regularMarketLastPrice), netPercentChange == postMarketPercentChange: no warn."""
    import warnings
    from datetime import datetime
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    regular_ms = int(datetime(2026, 12, 17, 19, 0, 0, tzinfo=et).timestamp() * 1000)
    premarket_ms = int(datetime(2026, 12, 18, 3, 38, 23, tzinfo=et).timestamp() * 1000)
    payload = {
        "DELL": {
            "symbol": "DELL",
            "reference": {"description": "DELL TECHNOLOGIES IN C"},
            "quote": {
                "lastPrice": 333.0,
                "closePrice": 349.76,
                "netChange": -16.76,
                "netPercentChange": -4.79,
                "postMarketChange": -16.76,
                "postMarketPercentChange": -4.79,
                "tradeTime": premarket_ms,
                "securityStatus": "Normal",
            },
            "regular": {
                "regularMarketLastPrice": 349.76,
                "regularMarketNetChange": 27.06,
                "regularMarketPercentChange": 8.39,
                "regularMarketTradeTime": regular_ms,
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        rows = await SchwabQuoteFetcher.fetch_data({"symbol": "DELL"})

    assert caught == []
    assert rows[0].market_status == "pre_market"
    assert rows[0].close == 349.76
    assert rows[0].prev_close == 349.76
    assert rows[0].extended_change_percent == pytest.approx(-0.0479)


@pytest.mark.anyio
async def test_quote_regular_session_and_closed_status_do_not_warn(wire):
    """Regular-session prints and closed indices classify accurately without spurious rollover warnings."""
    import warnings
    from datetime import datetime
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    midday_ms = int(datetime(2026, 12, 17, 11, 30, 0, tzinfo=et).timestamp() * 1000)
    regular_payload = {
        "AAPL": {
            "symbol": "AAPL",
            "reference": {"description": "Apple Inc."},
            "quote": {
                "lastPrice": 260.0,
                "closePrice": 255.0,
                "netChange": 5.0,
                "netPercentChange": 1.96,
                "postMarketChange": 0.0,
                "postMarketPercentChange": 0.0,
                "tradeTime": midday_ms,
                "securityStatus": "Normal",
            },
            "regular": {
                "regularMarketLastPrice": 260.0,
                "regularMarketNetChange": 5.0,
                "regularMarketPercentChange": 1.96,
                "regularMarketTradeTime": midday_ms,
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(regular_payload))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        rows = await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})
    assert caught == []
    assert rows[0].market_status == "regular"

    closed_payload = {
        "$SPX": {
            "symbol": "$SPX",
            "reference": {"description": "S&P 500"},
            "quote": {
                "lastPrice": 7196.6,
                "closePrice": 7196.6,
                "netChange": 0.0,
                "netPercentChange": 0.0,
                "tradeTime": midday_ms,
                "securityStatus": "Closed",
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(closed_payload))
    with warnings.catch_warnings(record=True) as caught_closed:
        warnings.simplefilter("always")
        rows_closed = await SchwabQuoteFetcher.fetch_data({"symbol": "SPX"})
    assert caught_closed == []
    assert rows_closed[0].market_status == "closed"
    assert rows_closed[0].name == "S&P 500"


@pytest.mark.anyio
async def test_after_hours_trade_before_19_et_regular_settlement_stays_after_hours(wire):
    """If regularMarketTradeTime settles at 19:00 ET after an earlier 16:30 ET after-hours print, keep after_hours."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from openbb_core.app.model.abstract.warning import OpenBBWarning

    et = ZoneInfo("America/New_York")
    after_hours_ms = int(datetime(2026, 12, 17, 16, 30, 0, tzinfo=et).timestamp() * 1000)
    regular_settle_ms = int(datetime(2026, 12, 17, 19, 0, 0, tzinfo=et).timestamp() * 1000)
    payload = {
        "DELL": {
            "symbol": "DELL",
            "reference": {"description": "DELL TECHNOLOGIES IN C"},
            "quote": {
                "lastPrice": 336.79,
                "closePrice": 322.70,
                "netChange": 14.09,
                "netPercentChange": 4.37,
                "postMarketChange": -12.97,
                "postMarketPercentChange": -3.71,
                "tradeTime": after_hours_ms,
                "securityStatus": "Normal",
            },
            "regular": {
                "regularMarketLastPrice": 349.76,
                "regularMarketNetChange": 27.06,
                "regularMarketPercentChange": 8.39,
                "regularMarketTradeTime": regular_settle_ms,
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    with pytest.warns(OpenBBWarning, match="after_hours"):
        rows = await SchwabQuoteFetcher.fetch_data({"symbol": "DELL"})

    assert rows[0].market_status == "after_hours"


@pytest.mark.anyio
async def test_ex_dividend_premarket_warns_without_overwriting_prev_close(wire):
    """On an ex-dividend morning, prev_close (ex-div adjusted) != close (raw): keep both and warn."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from openbb_core.app.model.abstract.warning import OpenBBWarning

    et = ZoneInfo("America/New_York")
    regular_ms = int(datetime(2026, 12, 17, 19, 0, 0, tzinfo=et).timestamp() * 1000)
    premarket_ms = int(datetime(2026, 12, 18, 3, 38, 0, tzinfo=et).timestamp() * 1000)
    payload = {
        "SPY": {
            "symbol": "SPY",
            "reference": {"description": "SPDR S&P 500 ETF Trust"},
            "quote": {
                "lastPrice": 714.24,
                "closePrice": 716.803475,
                "netChange": -2.563475,
                "netPercentChange": -0.3576,
                "postMarketChange": -4.90,
                "postMarketPercentChange": -0.6814,
                "tradeTime": premarket_ms,
                "securityStatus": "Normal",
            },
            "regular": {
                "regularMarketLastPrice": 719.14,
                "regularMarketNetChange": 0.61,
                "regularMarketPercentChange": 0.0849,
                "regularMarketTradeTime": regular_ms,
            },
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    with pytest.warns(OpenBBWarning, match="ex-dividend"):
        rows = await SchwabQuoteFetcher.fetch_data({"symbol": "SPY"})

    assert rows[0].prev_close == pytest.approx(716.803475)
    assert rows[0].close == pytest.approx(719.14)
    assert rows[0].change_percent == pytest.approx(-0.003576)
    assert rows[0].extended_change_percent == pytest.approx(-0.006814)


@pytest.mark.anyio
async def test_empty_payload_object_has_no_entries_is_an_empty_response(wire):
    """An 'errors'-only payload carries no symbol entries: fail as an empty response."""
    wire.add(QUOTE_PATH, json_response({"errors": {}}))

    with pytest.raises(EmptyResponseError):
        await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})


@pytest.mark.anyio
@pytest.mark.parametrize("quote_overrides", [{"closePrice": 0.0}, {"closePrice": None}])
async def test_futures_zero_or_null_prev_close_yields_null_change_percent(wire, quote_overrides):
    """No usable closePrice baseline (0 or null) means no derived change_percent."""
    entry = {**FUTURES_PAYLOAD["/ESH27"], "quote": {**FUTURES_PAYLOAD["/ESH27"]["quote"], **quote_overrides}}
    wire.add(QUOTE_PATH, json_response({"/ESH27": entry}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "/ESH27"})

    assert rows[0].change_percent is None
    assert rows[0].contract_symbol is None  # answered under the requested key


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("requested", "payload_key", "asset_main_type"),
    [("SPX", "$SPX", "INDEX"), ("BRK.B", "BRK/B", "EQUITY")],
)
async def test_wire_normalized_non_futures_keys_never_become_contract_symbols(
    wire, requested, payload_key, asset_main_type
):
    """Index/share-class wire normalizations are not resolved contracts: contract_symbol stays null."""
    entry = {**_quote_entry(payload_key), "assetMainType": asset_main_type}
    wire.add(QUOTE_PATH, json_response({payload_key: entry}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": requested})

    assert rows[0].symbol == requested
    assert rows[0].contract_symbol is None
    assert rows[0].asset_type == asset_main_type


@pytest.mark.anyio
async def test_case_only_key_difference_on_an_equity_is_not_a_contract_symbol(wire):
    """A differently-cased payload key on an equity is not a resolved futures contract."""
    entry = {**_quote_entry("aapl"), "assetMainType": "EQUITY"}
    wire.add(QUOTE_PATH, json_response({"aapl": entry}))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})

    assert rows[0].symbol == "AAPL"
    assert rows[0].contract_symbol is None
    assert rows[0].asset_type == "EQUITY"


def test_percent_fields_declare_normalized_percent_schema_extra():
    """Percent columns declare OpenBB normalized percent metadata (0.0437 = 4.37%, x-frontend_multiply=100)."""
    from openbb_schwab.models.quote import SchwabQuoteData

    schema = SchwabQuoteData.model_json_schema(by_alias=False)["properties"]
    for field_name in ("change_percent", "regular_change_percent", "extended_change_percent"):
        assert schema[field_name]["x-unit_measurement"] == "percent"
        assert schema[field_name]["x-frontend_multiply"] == 100


# ---- futures root quotes (upstream resolves the root to the front month) ---


FUTURES_PAYLOAD = {
    "/ESH27": {
        "assetMainType": "FUTURE",
        "symbol": "/ESH27",
        "reference": {"description": "E-mini S&P 500 Index Futures,Mar-2027,ETH"},
        "quote": {
            "lastPrice": 6900.25,
            "bidPrice": 6900.0,
            "bidSize": 12,
            "askPrice": 6900.5,
            "askSize": 9,
            "closePrice": 6875.5,
            "totalVolume": 152_340,
            "netChange": 24.75,
            "netPercentChange": None,
            "52WeekHigh": None,
            "52WeekLow": None,
        },
    }
}


@pytest.mark.anyio
async def test_futures_root_quote_resolves_contract_and_derives_change_percent(wire):
    """'/ES' dials the root; upstream answers keyed by '/ESH27': symbol stays '/ES', contract rides along."""
    wire.add(QUOTE_PATH, json_response(FUTURES_PAYLOAD))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "/ES"})

    assert wire.requests == [{"path": QUOTE_PATH, "params": {"symbols": "/ES"}}]
    assert len(rows) == 1
    row = rows[0]
    assert row.symbol == "/ES"  # the requested root, never the resolved contract
    assert row.contract_symbol == "/ESH27"
    assert row.asset_type == "FUTURE"
    assert row.name == "E-mini S&P 500 Index Futures,Mar-2027,ETH"
    assert row.change == 24.75
    assert row.change_percent == pytest.approx(24.75 / 6875.5)  # derived: netChange / closePrice
    assert row.year_high is None and row.year_low is None


@pytest.mark.anyio
async def test_futures_contract_key_answered_under_requested_key_has_null_contract_symbol(wire):
    """When upstream answers under the requested key itself, contract_symbol stays null."""
    payload = {"/ESH27": dict(FUTURES_PAYLOAD["/ESH27"])}
    payload["/ESH27"]["quote"] = {**FUTURES_PAYLOAD["/ESH27"]["quote"], "netPercentChange": 0.36}
    wire.add(QUOTE_PATH, json_response(payload))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "/ESH27"})

    assert rows[0].symbol == "/ESH27"
    assert rows[0].contract_symbol is None
    assert rows[0].asset_type == "FUTURE"
    assert rows[0].change_percent == pytest.approx(0.0036)  # upstream value, not derived


@pytest.mark.anyio
async def test_multi_entry_payload_without_requested_key_is_an_empty_response(wire):
    """Several entries and none matching the request: never guess, fail as empty."""
    payload = {"AAPL": QUOTE_PAYLOAD["AAPL"], "MSFT": QUOTE_PAYLOAD["AAPL"]}
    wire.add(QUOTE_PATH, json_response(payload))

    with pytest.raises(EmptyResponseError):
        await SchwabQuoteFetcher.fetch_data({"symbol": "GOOG"})


@pytest.mark.anyio
async def test_equity_null_net_percent_change_is_not_derived(wire):
    """The netChange/closePrice derivation is futures-only: an equity null stays null."""
    payload = {
        "AAPL": {
            "assetMainType": "EQUITY",
            "symbol": "AAPL",
            "description": "Apple Inc.",
            "quote": {"lastPrice": 255.25, "closePrice": 254.8, "netChange": 0.45, "netPercentChange": None},
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})

    assert rows[0].asset_type == "EQUITY"
    assert rows[0].contract_symbol is None
    assert rows[0].change == 0.45
    assert rows[0].change_percent is None  # not derived for equities


@pytest.mark.anyio
async def test_empty_reference_description_falls_back_to_entry_description(wire):
    """An empty-string reference.description is no description: use entry.description."""
    payload = {
        "AAPL": {
            "assetMainType": "EQUITY",
            "symbol": "AAPL",
            "description": "Apple Inc. - Common Stock",
            "reference": {"description": ""},
            "quote": {"lastPrice": 255.25},
        }
    }
    wire.add(QUOTE_PATH, json_response(payload))

    rows = await SchwabQuoteFetcher.fetch_data({"symbol": "AAPL"})

    assert rows[0].name == "Apple Inc. - Common Stock"
