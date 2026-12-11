"""Single-source ConvexValue provider: options, FMP fundamentals, estimates, reference and news.

The provider is registered through the ``openbb_provider_extension`` entry
point (``convexvalue``); ``openbb_convexvalue.routes`` exposes the CV-only
commands. Every command answers with ConvexValue data or fails with
ConvexValue's own error: nothing here routes to another source, and FMP
equity prices are deliberately not part of this package.

Fetcher registry:
- Official shared standard models serve the public OpenBB V5 commands under
  ``derivatives.options.chains``, ``news.{company,world}``, and ``equity.*``
  (statements, growth, ratios, metrics, reported financials, revenue segments,
  earnings/transcripts, estimates, profile, peers, executives, compensation,
  employees, historical market cap, share statistics).
- CV-only commands keep internal unique models exposed through the
  ``convexvalue`` router's ``options`` / ``news`` / ``equity`` sub-routers
  (``convexvalue.options.{historical,open_close,query,screen}``,
  ``convexvalue.news.{press_releases,forex,crypto,articles}``,
  ``convexvalue.equity.lookup``).
"""

from openbb_core.provider.abstract.provider import Provider

from .models import (
    CompanyNewsFetcher,
    ConvexvalueAnalystEstimatesFetcher,
    ConvexvalueBalanceGrowthFetcher,
    ConvexvalueBalanceSheetFetcher,
    ConvexvalueCashFlowFetcher,
    ConvexvalueCashGrowthFetcher,
    ConvexvalueEarningsTranscriptFetcher,
    ConvexvalueEquityInfoFetcher,
    ConvexvalueEquityLookupFetcher,
    ConvexvalueEquityPeersFetcher,
    ConvexvalueExecutiveCompensationFetcher,
    ConvexvalueFinancialRatiosFetcher,
    ConvexvalueHistoricalEmployeesFetcher,
    ConvexvalueHistoricalEpsFetcher,
    ConvexvalueHistoricalMarketCapFetcher,
    ConvexvalueIncomeGrowthFetcher,
    ConvexvalueIncomeStatementFetcher,
    ConvexvalueKeyExecutivesFetcher,
    ConvexvalueKeyMetricsFetcher,
    ConvexvalueNewsArticlesFetcher,
    ConvexvalueNewsCryptoFetcher,
    ConvexvalueNewsForexFetcher,
    ConvexvalueNewsPressReleasesFetcher,
    ConvexvalueOptionBarsFetcher,
    ConvexvalueOptionDailyFetcher,
    ConvexvalueOptionsQueryFetcher,
    ConvexvalueOptionsScreenerFetcher,
    ConvexvalueReportedFinancialsFetcher,
    ConvexvalueRevenueBusinessLineFetcher,
    ConvexvalueRevenueGeographicFetcher,
    ConvexvalueShareStatisticsFetcher,
    OptionsChainsFetcher,
    WorldNewsFetcher,
)

provider = Provider(
    name="convexvalue",
    description=(
        "Single source: ConvexValue options data and FMP fundamentals, estimates, reference and news through its proxy."
    ),
    credentials=["api_key", "api_base_url"],
    fetcher_dict={
        # shared standard models: options & news
        "OptionsChains": OptionsChainsFetcher,
        "CompanyNews": CompanyNewsFetcher,
        "WorldNews": WorldNewsFetcher,
        # shared standard models: financial statements & growth
        "IncomeStatement": ConvexvalueIncomeStatementFetcher,
        "BalanceSheet": ConvexvalueBalanceSheetFetcher,
        "CashFlowStatement": ConvexvalueCashFlowFetcher,
        "IncomeStatementGrowth": ConvexvalueIncomeGrowthFetcher,
        "BalanceSheetGrowth": ConvexvalueBalanceGrowthFetcher,
        "CashFlowStatementGrowth": ConvexvalueCashGrowthFetcher,
        # shared standard models: ratios, metrics, reported financials & revenue segments
        "FinancialRatios": ConvexvalueFinancialRatiosFetcher,
        "KeyMetrics": ConvexvalueKeyMetricsFetcher,
        "ReportedFinancials": ConvexvalueReportedFinancialsFetcher,
        "RevenueGeographic": ConvexvalueRevenueGeographicFetcher,
        "RevenueBusinessLine": ConvexvalueRevenueBusinessLineFetcher,
        # shared standard models: earnings & analyst estimates
        "HistoricalEps": ConvexvalueHistoricalEpsFetcher,
        "EarningsCallTranscript": ConvexvalueEarningsTranscriptFetcher,
        "AnalystEstimates": ConvexvalueAnalystEstimatesFetcher,
        # shared standard models: company reference & share statistics
        "EquityInfo": ConvexvalueEquityInfoFetcher,
        "EquityPeers": ConvexvalueEquityPeersFetcher,
        "KeyExecutives": ConvexvalueKeyExecutivesFetcher,
        "ExecutiveCompensation": ConvexvalueExecutiveCompensationFetcher,
        "HistoricalEmployees": ConvexvalueHistoricalEmployeesFetcher,
        "HistoricalMarketCap": ConvexvalueHistoricalMarketCapFetcher,
        "ShareStatistics": ConvexvalueShareStatisticsFetcher,
        # CV-only commands (convexvalue.{options,news,equity}.*)
        "ConvexvalueOptionBars": ConvexvalueOptionBarsFetcher,
        "ConvexvalueOptionDaily": ConvexvalueOptionDailyFetcher,
        "ConvexvalueOptionQuery": ConvexvalueOptionsQueryFetcher,
        "ConvexvalueOptionScreen": ConvexvalueOptionsScreenerFetcher,
        "ConvexvalueNewsPressReleases": ConvexvalueNewsPressReleasesFetcher,
        "ConvexvalueNewsForex": ConvexvalueNewsForexFetcher,
        "ConvexvalueNewsCrypto": ConvexvalueNewsCryptoFetcher,
        "ConvexvalueNewsArticles": ConvexvalueNewsArticlesFetcher,
        "ConvexvalueEquityLookup": ConvexvalueEquityLookupFetcher,
    },
)

__all__ = ["provider"]
