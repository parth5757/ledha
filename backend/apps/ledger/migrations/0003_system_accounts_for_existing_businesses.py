"""Give businesses created before the ledger existed (Task 3) their system accounts.

New businesses get them from create_business. Uses the historical models and a copy
of the list, so later changes to apps.ledger.chart do not change this migration.
"""

from django.db import migrations

ACCOUNTS = [
    ("cash", "1000", "Cash", "asset"),
    ("bank", "1100", "Bank", "asset"),
    ("inventory", "1200", "Inventory", "asset"),
    ("input_cgst", "1300", "Input CGST", "asset"),
    ("input_sgst", "1310", "Input SGST", "asset"),
    ("input_igst", "1320", "Input IGST", "asset"),
    ("input_cess", "1330", "Input Cess", "asset"),
    ("loans_receivable", "1400", "Loans Receivable", "asset"),
    ("output_cgst", "2100", "Output CGST", "liability"),
    ("output_sgst", "2110", "Output SGST", "liability"),
    ("output_igst", "2120", "Output IGST", "liability"),
    ("output_cess", "2130", "Output Cess", "liability"),
    ("salary_payable", "2200", "Salary Payable", "liability"),
    ("loans_payable", "2300", "Loans Payable", "liability"),
    ("capital", "3000", "Capital", "equity"),
    ("opening_balance_equity", "3100", "Opening Balance Equity", "equity"),
    ("sales", "4000", "Sales", "income"),
    ("interest_income", "4100", "Interest Income", "income"),
    ("purchases", "5000", "Purchases", "expense"),
    ("cogs", "5100", "Cost of Goods Sold", "expense"),
    ("salary_expense", "5200", "Salary Expense", "expense"),
    ("interest_expense", "5300", "Interest Expense", "expense"),
    ("stock_adjustment", "5400", "Stock Adjustment", "expense"),
    ("round_off", "5900", "Round Off", "expense"),
]


def create(apps, schema_editor):
    Business = apps.get_model("tenancy", "Business")
    Account = apps.get_model("ledger", "Account")
    for business in Business.objects.all():
        for key, code, name, type_ in ACCOUNTS:
            Account.objects.get_or_create(
                business=business,
                system_key=key,
                defaults={"code": code, "name": name, "type": type_, "is_system": True},
            )


class Migration(migrations.Migration):
    dependencies = [("ledger", "0002_journal_triggers"), ("tenancy", "0002_business_details_invite")]

    operations = [migrations.RunPython(create, migrations.RunPython.noop)]
