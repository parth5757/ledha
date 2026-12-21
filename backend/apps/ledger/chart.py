"""The system accounts every business gets (development plan 3.3 Money).

Plain data, so services, migrations and tests share one list. Other services find these
accounts by ``key`` (``ledger.services.system_account(business, "output_cgst")``), never
by code or name: owners may rename accounts, and frontends translate names by key.
Party accounts are created per party (Task 5).
"""

from dataclasses import dataclass

ASSET, LIABILITY, EQUITY, INCOME, EXPENSE = "asset", "liability", "equity", "income", "expense"


@dataclass(frozen=True)
class SystemAccount:
    key: str
    code: str
    name: str
    type: str


SYSTEM_ACCOUNTS: tuple[SystemAccount, ...] = (
    SystemAccount("cash", "1000", "Cash", ASSET),
    SystemAccount("bank", "1100", "Bank", ASSET),
    SystemAccount("inventory", "1200", "Inventory", ASSET),
    SystemAccount("input_cgst", "1300", "Input CGST", ASSET),
    SystemAccount("input_sgst", "1310", "Input SGST", ASSET),
    SystemAccount("input_igst", "1320", "Input IGST", ASSET),
    SystemAccount("input_cess", "1330", "Input Cess", ASSET),
    SystemAccount("loans_receivable", "1400", "Loans Receivable", ASSET),
    SystemAccount("output_cgst", "2100", "Output CGST", LIABILITY),
    SystemAccount("output_sgst", "2110", "Output SGST", LIABILITY),
    SystemAccount("output_igst", "2120", "Output IGST", LIABILITY),
    SystemAccount("output_cess", "2130", "Output Cess", LIABILITY),
    SystemAccount("salary_payable", "2200", "Salary Payable", LIABILITY),
    SystemAccount("loans_payable", "2300", "Loans Payable", LIABILITY),
    SystemAccount("capital", "3000", "Capital", EQUITY),
    SystemAccount("opening_balance_equity", "3100", "Opening Balance Equity", EQUITY),
    SystemAccount("sales", "4000", "Sales", INCOME),
    SystemAccount("interest_income", "4100", "Interest Income", INCOME),
    SystemAccount("purchases", "5000", "Purchases", EXPENSE),
    SystemAccount("cogs", "5100", "Cost of Goods Sold", EXPENSE),
    SystemAccount("salary_expense", "5200", "Salary Expense", EXPENSE),
    SystemAccount("interest_expense", "5300", "Interest Expense", EXPENSE),
    SystemAccount("stock_adjustment", "5400", "Stock Adjustment", EXPENSE),
    # Can hold either balance (rounding up or down); listed with expenses.
    SystemAccount("round_off", "5900", "Round Off", EXPENSE),
)

SYSTEM_KEYS = frozenset(account.key for account in SYSTEM_ACCOUNTS)
