"""Steps of business setup that belong to other modules.

``create_business`` calls these inside its transaction; if one fails, nothing is created.
"""


def create_chart_of_accounts(*, business, user) -> None:
    """Create the system accounts of a new business (development plan 3.3 Money).

    Task 4 fills this in: Cash, Bank, Sales, Purchases, GST input/output accounts,
    Inventory, COGS, Capital and the rest.
    """
    return None
