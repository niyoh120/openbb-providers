"""Core-extension router for HiThink-exclusive commands (``hithink.*``).

All capabilities with an official OpenBB V5 standard model are served through
the official shared routers (``equity.*``, ``index.*``, ``etf.*``,
``derivatives.futures.*``, ``news.*`` with ``--provider hithink``). This router
exposes only the remaining public HiThink REST endpoints grouped by domain:

- ``hithink.meta.*``
- ``hithink.a_share.*``
- ``hithink.index.*``
- ``hithink.hk_share.*``
- ``hithink.fund.*``
- ``hithink.futures.*``
- ``hithink.options.*``
- ``hithink.news.*``
- ``hithink.dumps.*``

NOTE: Do NOT add ``from __future__ import annotations`` to this module.
OpenBB's ``SignatureInspector.validate_signature`` compares annotations against
the live ``CommandContext`` / ``ProviderChoices`` / ``StandardParams`` /
``ExtraParams`` / ``OBBject`` classes.

Every command also carries an explicit ``operation_id`` of the form
``hithink_{domain}_{name}``: OpenBB's fallback derives the id solely from
``func.__module__ + func.__name__`` and ignores sub-router include prefixes,
so same-named commands in different domains (``futures.intraday`` vs
``options.intraday``) collided into one FastAPI operation id.
"""

from openbb_core.app.model.command_context import CommandContext
from openbb_core.app.model.obbject import OBBject
from openbb_core.app.provider_interface import ExtraParams, ProviderChoices, StandardParams
from openbb_core.app.query import Query
from openbb_core.app.router import Router


def _register_command(subrouter: Router, domain: str, name: str, model: str, doc: str) -> None:
    async def _endpoint(
        cc: CommandContext,
        provider_choices: ProviderChoices,
        standard_params: StandardParams,
        extra_params: ExtraParams,
    ) -> OBBject:
        return await OBBject.from_query(Query(**locals()))

    _endpoint.__name__ = name
    _endpoint.__qualname__ = name
    _endpoint.__doc__ = doc
    # Explicit operation_id: the OpenBB fallback keys on the defining module
    # plus the function name only, which collides across domains.
    subrouter.command(model=model, operation_id=f"hithink_{domain}_{name}")(_endpoint)


def _build_subrouter(domain: str, description: str, commands: list[tuple[str, str, str]]) -> Router:
    sub = Router(prefix="", description=description)
    for name, model, doc in commands:
        _register_command(sub, domain, name, model, doc)
    return sub


router = Router(prefix="", description="HiThink (Tonghuashun) exclusive financial data commands.")

meta_router = _build_subrouter(
    "meta",
    "HiThink metadata & A-share trading calendar.",
    [
        ("tickers_list", "HithinkTickersList", "List tickers paginated by asset_type."),
        ("tickers_search", "HithinkTickersSearch", "Search tickers across all HiThink asset types."),
        ("trading_days", "HithinkTradingDays", "Get A-share trading calendar dates."),
    ],
)

a_share_router = _build_subrouter(
    "a_share",
    "HiThink A-share special data, call auction, and raw corporate actions.",
    [
        ("adjustment_factors", "HithinkAdjustmentFactors", "Raw A-share cash dividend & bonus adjustment events."),
        ("auction_snapshot", "HithinkAuctionSnapshot", "A-share call auction snapshot (1-100 thscodes)."),
        ("auction_benchmark", "HithinkAuctionBenchmark", "Short-term call auction benchmark snapshot."),
        ("auction_opportunities", "HithinkAuctionOpportunities", "Screen call auction stock opportunities."),
        (
            "auction_opportunity_dates",
            "HithinkAuctionOpportunityDates",
            "Available trade dates for auction opportunities.",
        ),
        ("limit_up_pool", "HithinkLimitUpPool", "A-share limit-up stock pool."),
        ("limit_down_pool", "HithinkLimitDownPool", "A-share limit-down stock pool."),
        ("limit_break_pool", "HithinkLimitBreakPool", "A-share limit-up break (炸板) stock pool."),
        ("limit_up_ladder", "HithinkLimitUpLadder", "30-day consecutive limit-up ladder matrix."),
        ("limit_up_statistics", "HithinkLimitUpStatistics", "Limit-up market summary and board promotion statistics."),
        ("hot_stock_list", "HithinkHotStockList", "HiThink A-share hot stock ranking."),
        ("hot_stock_list_history", "HithinkHotStockHistory", "Historical daily A-share hot stock ranking."),
        ("hot_stock_rank_trend", "HithinkHotStockRankTrend", "Single-stock hot-rank trend over a date range."),
        ("skyrocket_list", "HithinkSkyrocketList", "HiThink A-share skyrocket (飙升榜) ranking."),
        ("dragon_tiger_list", "HithinkDragonTigerList", "A-share dragon-tiger list (all / org / hot_money)."),
        ("dragon_tiger_institution", "HithinkDragonTigerInstitution", "Per-stock institutional seat trading details."),
        (
            "dragon_tiger_department_record",
            "HithinkDragonTigerDeptRecord",
            "Brokerage department profile & classic record.",
        ),
        (
            "dragon_tiger_department_history",
            "HithinkDragonTigerDeptHistory",
            "Brokerage department historical appearances.",
        ),
        ("abnormal_monitor", "HithinkAbnormalMonitor", "Severe abnormal fluctuation & key surveillance stocks."),
        ("anomaly_list", "HithinkAnomalyList", "Intraday stock anomaly reason list."),
        ("anomaly_stock", "HithinkAnomalyStock", "Per-stock intraday anomaly reasons."),
    ],
)

index_router = _build_subrouter(
    "index",
    "HiThink index & sector extended queries.",
    [
        ("by_stock", "HithinkIndexByStock", "Reverse-lookup HiThink concepts/industries/regions for A-share stocks."),
    ],
)

hk_share_router = _build_subrouter(
    "hk_share",
    "HiThink Hong Kong IPO applications, calendar, and issue details.",
    [
        ("ipo_applications", "HithinkHkIpoApplications", "HK IPO filing / application records."),
        ("ipo_calendar", "HithinkHkIpoCalendar", "HK IPO subscription & awaiting-listing calendar."),
        ("ipo_detail", "HithinkHkIpoDetail", "HK IPO issue detail by issue_code."),
    ],
)

fund_router = _build_subrouter(
    "fund",
    "HiThink public mutual fund & ETF extended data.",
    [
        ("company_detail", "HithinkFundCompanyDetail", "Fund management company details."),
        ("market_snapshot", "HithinkFundMarketSnapshot", "Exchange-traded ETF/LOF real-time quote snapshot."),
        ("nav", "HithinkFundNav", "Fund unit and adjusted NAV time series."),
        ("nav_snapshot", "HithinkFundNavSnapshot", "Latest NAV snapshot for up to 20 funds."),
        ("returns", "HithinkFundReturns", "Fund trailing return metrics (single or up to 20 funds)."),
        ("performance_indicators", "HithinkFundPerformanceIndicators", "Historical fund risk/performance indicators."),
        ("drawdowns", "HithinkFundDrawdowns", "Fund max drawdown metrics (single or up to 20 funds)."),
        ("stock_history", "HithinkFundStockHistory", "Historical disclosed stock holdings by report period."),
        ("bond_history", "HithinkFundBondHistory", "Historical disclosed bond holdings by report period."),
        ("stock_report_dates", "HithinkFundStockReportDates", "Available stock holdings report dates."),
        ("bond_report_dates", "HithinkFundBondReportDates", "Available bond holdings report dates."),
        ("asset_allocation", "HithinkFundAssetAllocation", "Fund asset class allocation breakdown."),
        ("holders_detail", "HithinkFundHoldersDetail", "Institutional vs individual holder structure."),
        ("holders_top", "HithinkFundHoldersTop", "Top 10 fund holders."),
        ("manager_detail", "HithinkFundManagerDetail", "Fund manager profile and radar metrics."),
        ("manager_experience", "HithinkFundManagerExperience", "Fund manager career history and awards."),
        ("manager_performance", "HithinkFundManagerPerformance", "Fund manager return series vs peer and benchmark."),
        ("manager_style", "HithinkFundManagerStyle", "Fund manager investment style and preferences."),
        ("financial_indicators", "HithinkFundFinancialIndicators", "Fund key financial indicators."),
        ("income", "HithinkFundIncome", "Fund income statement."),
        ("balance", "HithinkFundBalance", "Fund balance sheet."),
        ("diagnostics", "HithinkFundDiagnostics", "Fund multi-dimensional diagnostic scores."),
        ("dividends", "HithinkFundDividends", "Fund historical dividend distributions."),
        ("offerings", "HithinkFundOfferings", "Funds currently open or upcoming for subscription."),
        ("news", "HithinkFundNews", "Fund-related news articles."),
        ("quota_summary", "HithinkFundQuotaSummary", "QDII category quota summary."),
        ("quota_list", "HithinkFundQuotaList", "QDII fund quota detail list."),
        ("backtest_indicators", "HithinkFundBacktestIndicators", "Available online fund backtest indicators."),
        ("backtest_result", "HithinkFundBacktestResult", "Run HiThink online fund backtest."),
    ],
)

futures_router = _build_subrouter(
    "futures",
    "HiThink domestic futures extended data (contracts, positions, basis, warehouse receipts, schedule).",
    [
        ("variety_plates", "HithinkFuturesVarietyPlates", "Futures varieties grouped by sector plate."),
        ("contracts_list", "HithinkFuturesContractsList", "Paginated futures contracts reference list."),
        ("main_continuous_list", "HithinkFuturesMainContinuous", "Main continuous futures contracts catalog."),
        ("main_list", "HithinkFuturesMainList", "Dominant (main) futures contracts catalog."),
        ("secondary_main_list", "HithinkFuturesSecondaryMainList", "Sub-dominant futures contracts catalog."),
        ("commodity_index_list", "HithinkFuturesCommodityIndexList", "Futures commodity index contracts catalog."),
        ("intraday", "HithinkFuturesIntraday", "Current trading day intraday prices for a futures contract."),
        ("positions_variety_daily", "HithinkFuturesPosVarietyDaily", "Daily futures positions by variety."),
        (
            "positions_company_variety_daily",
            "HithinkFuturesPosCompanyVarietyDaily",
            "Daily brokerage positions across varieties.",
        ),
        ("positions_contract_daily", "HithinkFuturesPosContractDaily", "Daily brokerage positions for one contract."),
        (
            "positions_contract_historical",
            "HithinkFuturesPosContractHist",
            "Historical brokerage positions for one contract.",
        ),
        ("positions_company_list", "HithinkFuturesPosCompanyList", "Futures brokerage company directory."),
        ("basis_latest", "HithinkFuturesBasisLatest", "Latest main continuous spot-futures basis."),
        ("basis_historical", "HithinkFuturesBasisHist", "Historical spot-futures basis for one contract."),
        ("warehouse_receipts", "HithinkFuturesWarehouseReceipts", "Historical warehouse receipts for one contract."),
        ("trading_schedule", "HithinkFuturesTradingSchedule", "Futures contract trading schedule over a date range."),
        ("session_timeline", "HithinkFuturesSessionTimeline", "Most recent trading day session timeline."),
    ],
)

options_router = _build_subrouter(
    "options",
    "HiThink domestic options varieties, contracts, prices, and session timeline.",
    [
        ("varieties", "HithinkOptionsVarieties", "Domestic option varieties directory."),
        ("contracts", "HithinkOptionsContracts", "Paginated domestic option contracts reference list."),
        ("contract_detail", "HithinkOptionsContractDetail", "Single option contract reference detail."),
        ("daily", "HithinkOptionsDaily", "Daily OHLCV bars for one domestic option contract."),
        ("intraday", "HithinkOptionsIntraday", "Current trading day intraday series for one option contract."),
        ("session_timeline", "HithinkOptionsSessionTimeline", "Most recent trading day session timeline."),
    ],
)

news_router = _build_subrouter(
    "news",
    "HiThink exclusive news, hot topics, anomaly analysis, and notice interpretation.",
    [
        ("article_detail", "HithinkNewsArticleDetail", "Article detail by encoded_seq."),
        ("topics", "HithinkNewsTopics", "Hot in-depth financial topics list."),
        ("anomaly_analysis", "HithinkNewsAnomalyAnalysis", "Date-range stock anomaly interpretation."),
        ("flash_refresh", "HithinkNewsFlashRefresh", "Incremental refresh of flash news items."),
        ("notice_list", "HithinkNewsNoticeList", "Per-stock announcement list with pagination cursor."),
        ("notice_detail", "HithinkNewsNoticeDetail", "Announcement detail and structured interpretation."),
    ],
)

dumps_router = _build_subrouter(
    "dumps",
    "HiThink full-market Parquet presigned download URLs.",
    [
        ("daily_k", "HithinkDumpDailyK", "Presigned URL for 10-year unadjusted A-share daily K Parquet."),
        ("daily_k_10d", "HithinkDumpDailyK10d", "Presigned URL for last 10 trading days A-share daily K Parquet."),
        (
            "adjustment_factors",
            "HithinkDumpAdjustmentFactors",
            "Presigned URL for full-market adjustment factors Parquet.",
        ),
    ],
)

router.include_router(router=meta_router, prefix="/meta")
router.include_router(router=a_share_router, prefix="/a_share")
router.include_router(router=index_router, prefix="/index")
router.include_router(router=hk_share_router, prefix="/hk_share")
router.include_router(router=fund_router, prefix="/fund")
router.include_router(router=futures_router, prefix="/futures")
router.include_router(router=options_router, prefix="/options")
router.include_router(router=news_router, prefix="/news")
router.include_router(router=dumps_router, prefix="/dumps")
