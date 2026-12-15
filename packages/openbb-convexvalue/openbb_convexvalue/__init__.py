"""Single-source ConvexValue provider: options, FMP fundamentals, ownership, calendars, macro, ETF, index and news.

The provider is registered through the ``openbb_provider_extension`` entry
point (``convexvalue``); ``openbb_convexvalue.routes`` exposes only the
CV-exclusive commands without an official OpenBB V5 shared route. Every command
answers with ConvexValue data or fails with ConvexValue's own error: nothing
here routes to another source, and the FMP chart endpoints are the only
equity/ETF/index prices in this package (served through the official shared
``*Historical`` models, never a CV-only price route).

Fetcher registry:
- Official shared standard models serve the public OpenBB V5 commands under
  ``derivatives.options.chains``, ``news.{company,world}``, ``equity.*``,
  ``economy.*``, ``fixedincome.government.*``, ``etf.*``, and ``index.*``.
- CV-only commands keep internal unique models exposed through the
  ``convexvalue`` router's ``options`` / ``equity`` / ``ownership`` /
  ``market`` / ``fundamental`` sub-routers (``convexvalue.options.{historical,open_close,query,screen}``,
  ``convexvalue.equity.lookup``,
  ``convexvalue.ownership.{filings,beneficial_ownership,holder_performance,holder_industry_breakdown,industry_summary,fund_holders,fund_holders_search}``,
  ``convexvalue.market.{hours,holidays}``,
  ``convexvalue.fundamental.{dcf,custom_dcf,owner_earnings,enterprise_values,financial_scores}``).
"""

from openbb_core.provider.abstract.provider import Provider

from .models import (
    CompanyNewsFetcher,
    ConvexvalueAnalystEstimatesFetcher,
    ConvexvalueAvailableIndicesFetcher,
    ConvexvalueBalanceGrowthFetcher,
    ConvexvalueBalanceSheetFetcher,
    ConvexvalueBeneficialOwnershipFetcher,
    ConvexvalueCashFlowFetcher,
    ConvexvalueCashGrowthFetcher,
    ConvexvalueCompanyFilingsFetcher,
    ConvexvalueCustomDcfFetcher,
    ConvexvalueDcfFetcher,
    ConvexvalueDiscoveryFilingsFetcher,
    ConvexvalueEarningsCalendarFetcher,
    ConvexvalueEarningsTranscriptFetcher,
    ConvexvalueEconomicCalendarFetcher,
    ConvexvalueEconomicIndicatorsFetcher,
    ConvexvalueEnterpriseValuesFetcher,
    ConvexvalueEquityHistoricalFetcher,
    ConvexvalueEquityInfoFetcher,
    ConvexvalueEquityLookupFetcher,
    ConvexvalueEquityOwnershipFetcher,
    ConvexvalueEquityPeersFetcher,
    ConvexvalueEquityScreenerFetcher,
    ConvexvalueEquitySearchFetcher,
    ConvexvalueEtfCountriesFetcher,
    ConvexvalueEtfExposureFetcher,
    ConvexvalueEtfHistoricalFetcher,
    ConvexvalueEtfHoldingsFetcher,
    ConvexvalueEtfInfoFetcher,
    ConvexvalueEtfSearchFetcher,
    ConvexvalueEtfSectorsFetcher,
    ConvexvalueExecutiveCompensationFetcher,
    ConvexvalueFinancialRatiosFetcher,
    ConvexvalueFinancialScoresFetcher,
    ConvexvalueForm13FFetcher,
    ConvexvalueForwardEbitdaEstimatesFetcher,
    ConvexvalueForwardEpsEstimatesFetcher,
    ConvexvalueForwardSalesEstimatesFetcher,
    ConvexvalueFundHoldersFetcher,
    ConvexvalueFundHoldersSearchFetcher,
    ConvexvalueGovernmentTradesFetcher,
    ConvexvalueHistoricalEmployeesFetcher,
    ConvexvalueHistoricalEpsFetcher,
    ConvexvalueHistoricalMarketCapFetcher,
    ConvexvalueHolderIndustryBreakdownFetcher,
    ConvexvalueHolderPerformanceFetcher,
    ConvexvalueIncomeGrowthFetcher,
    ConvexvalueIncomeStatementFetcher,
    ConvexvalueIndexConstituentsFetcher,
    ConvexvalueIndexHistoricalFetcher,
    ConvexvalueIndexSearchFetcher,
    ConvexvalueIndexSnapshotsFetcher,
    ConvexvalueIndustrySummaryFetcher,
    ConvexvalueInsiderTradingFetcher,
    ConvexvalueInstitutionalOwnershipFetcher,
    ConvexvalueKeyExecutivesFetcher,
    ConvexvalueKeyMetricsFetcher,
    ConvexvalueMarketHolidaysFetcher,
    ConvexvalueMarketHoursFetcher,
    ConvexvalueNportDisclosureFetcher,
    ConvexvalueOptionBarsFetcher,
    ConvexvalueOptionDailyFetcher,
    ConvexvalueOptionsQueryFetcher,
    ConvexvalueOptionsScreenerFetcher,
    ConvexvalueOwnerEarningsFetcher,
    ConvexvalueOwnershipFilingsFetcher,
    ConvexvalueReportedFinancialsFetcher,
    ConvexvalueRevenueBusinessLineFetcher,
    ConvexvalueRevenueGeographicFetcher,
    ConvexvalueRiskPremiumFetcher,
    ConvexvalueShareStatisticsFetcher,
    ConvexvalueTreasuryRatesFetcher,
    ConvexvalueYieldCurveFetcher,
    OptionsChainsFetcher,
    WorldNewsFetcher,
)

provider = Provider(
    name="convexvalue",
    description=(
        "Single source: ConvexValue options data and FMP fundamentals, ownership, "
        "calendars, macro, ETF, index and news through its proxy."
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
        "ForwardEpsEstimates": ConvexvalueForwardEpsEstimatesFetcher,
        "ForwardEbitdaEstimates": ConvexvalueForwardEbitdaEstimatesFetcher,
        "ForwardSalesEstimates": ConvexvalueForwardSalesEstimatesFetcher,
        # shared standard models: company reference & share statistics
        "EquityInfo": ConvexvalueEquityInfoFetcher,
        "EquityPeers": ConvexvalueEquityPeersFetcher,
        "KeyExecutives": ConvexvalueKeyExecutivesFetcher,
        "ExecutiveCompensation": ConvexvalueExecutiveCompensationFetcher,
        "HistoricalEmployees": ConvexvalueHistoricalEmployeesFetcher,
        "HistoricalMarketCap": ConvexvalueHistoricalMarketCapFetcher,
        "ShareStatistics": ConvexvalueShareStatisticsFetcher,
        # shared standard models: ownership, insider, government & SEC filings
        "EquityOwnership": ConvexvalueEquityOwnershipFetcher,
        "InstitutionalOwnership": ConvexvalueInstitutionalOwnershipFetcher,
        "Form13FHR": ConvexvalueForm13FFetcher,
        "InsiderTrading": ConvexvalueInsiderTradingFetcher,
        "GovernmentTrades": ConvexvalueGovernmentTradesFetcher,
        "CompanyFilings": ConvexvalueCompanyFilingsFetcher,
        "DiscoveryFilings": ConvexvalueDiscoveryFilingsFetcher,
        # shared standard models: calendars, macro & fixed income
        "CalendarEarnings": ConvexvalueEarningsCalendarFetcher,
        "EconomicCalendar": ConvexvalueEconomicCalendarFetcher,
        "RiskPremium": ConvexvalueRiskPremiumFetcher,
        "EconomicIndicators": ConvexvalueEconomicIndicatorsFetcher,
        "TreasuryRates": ConvexvalueTreasuryRatesFetcher,
        "YieldCurve": ConvexvalueYieldCurveFetcher,
        # shared standard models: ETF & index
        "EtfInfo": ConvexvalueEtfInfoFetcher,
        "EtfHoldings": ConvexvalueEtfHoldingsFetcher,
        "EtfSectors": ConvexvalueEtfSectorsFetcher,
        "EtfCountries": ConvexvalueEtfCountriesFetcher,
        "EtfEquityExposure": ConvexvalueEtfExposureFetcher,
        "NportDisclosure": ConvexvalueNportDisclosureFetcher,
        "EtfSearch": ConvexvalueEtfSearchFetcher,
        "IndexConstituents": ConvexvalueIndexConstituentsFetcher,
        "AvailableIndices": ConvexvalueAvailableIndicesFetcher,
        "IndexSnapshots": ConvexvalueIndexSnapshotsFetcher,
        "IndexSearch": ConvexvalueIndexSearchFetcher,
        # shared standard models: equity search & screener
        "EquitySearch": ConvexvalueEquitySearchFetcher,
        "EquityScreener": ConvexvalueEquityScreenerFetcher,
        # shared standard models: equity / ETF / index historical prices (FMP chart endpoints)
        "EquityHistorical": ConvexvalueEquityHistoricalFetcher,
        "EtfHistorical": ConvexvalueEtfHistoricalFetcher,
        "IndexHistorical": ConvexvalueIndexHistoricalFetcher,
        # CV-only commands (convexvalue.{options,equity,ownership,market,fundamental}.*)
        "ConvexvalueOptionBars": ConvexvalueOptionBarsFetcher,
        "ConvexvalueOptionDaily": ConvexvalueOptionDailyFetcher,
        "ConvexvalueOptionQuery": ConvexvalueOptionsQueryFetcher,
        "ConvexvalueOptionScreen": ConvexvalueOptionsScreenerFetcher,
        "ConvexvalueEquityLookup": ConvexvalueEquityLookupFetcher,
        "ConvexvalueBeneficialOwnership": ConvexvalueBeneficialOwnershipFetcher,
        "ConvexvalueHolderPerformance": ConvexvalueHolderPerformanceFetcher,
        "ConvexvalueHolderIndustryBreakdown": ConvexvalueHolderIndustryBreakdownFetcher,
        "ConvexvalueIndustrySummary": ConvexvalueIndustrySummaryFetcher,
        "ConvexvalueFundHolders": ConvexvalueFundHoldersFetcher,
        "ConvexvalueFundHoldersSearch": ConvexvalueFundHoldersSearchFetcher,
        "ConvexvalueMarketHours": ConvexvalueMarketHoursFetcher,
        "ConvexvalueMarketHolidays": ConvexvalueMarketHolidaysFetcher,
        "ConvexvalueOwnershipFilings": ConvexvalueOwnershipFilingsFetcher,
        "ConvexvalueDcf": ConvexvalueDcfFetcher,
        "ConvexvalueCustomDcf": ConvexvalueCustomDcfFetcher,
        "ConvexvalueOwnerEarnings": ConvexvalueOwnerEarningsFetcher,
        "ConvexvalueEnterpriseValues": ConvexvalueEnterpriseValuesFetcher,
        "ConvexvalueFinancialScores": ConvexvalueFinancialScoresFetcher,
    },
)

__all__ = ["provider"]
