"""Map vendor line-item names onto the platform's canonical chart of accounts.

The first candidate present in a vendor statement wins. Add vendors as new dicts.
"""

from __future__ import annotations

# canonical -> (statement, [Yahoo Finance candidates in priority order])
YAHOO_LINE_ITEMS: dict[str, tuple[str, list[str]]] = {
    # income statement (flows)
    "revenue": ("income", ["Total Revenue", "Operating Revenue"]),
    "gross_profit": ("income", ["Gross Profit"]),
    "operating_income": ("income", ["Operating Income"]),
    "ebit": ("income", ["EBIT"]),
    "ebitda": ("income", ["EBITDA", "Normalized EBITDA"]),
    "pretax_income": ("income", ["Pretax Income"]),
    "net_income": ("income", ["Net Income Common Stockholders", "Net Income",
                              "Net Income From Continuing Operation Net Minority Interest"]),
    "eps_diluted": ("income", ["Diluted EPS", "Basic EPS"]),
    "interest_expense": ("income", ["Interest Expense", "Interest Expense Non Operating"]),
    # balance sheet (stocks)
    "total_assets": ("balance", ["Total Assets"]),
    "total_equity": ("balance", ["Stockholders Equity", "Common Stock Equity"]),
    "total_debt": ("balance", ["Total Debt"]),
    "current_assets": ("balance", ["Current Assets"]),
    "current_liabilities": ("balance", ["Current Liabilities"]),
    "cash": ("balance", ["Cash And Cash Equivalents", "Cash Cash Equivalents And Short Term Investments"]),
    "shares_outstanding": ("balance", ["Ordinary Shares Number", "Share Issued"]),
    # cash flow (flows)
    "operating_cash_flow": ("cashflow", ["Operating Cash Flow"]),
    "capex": ("cashflow", ["Capital Expenditure"]),
    "free_cash_flow": ("cashflow", ["Free Cash Flow"]),
}

CANONICAL_ITEMS = sorted(YAHOO_LINE_ITEMS)
