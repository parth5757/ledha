"""Steps of business setup that belong to other modules.

``create_business`` calls these inside its transaction; if one fails, nothing is created.
"""


def create_chart_of_accounts(*, business, user) -> None:
    """Create the system accounts of a new business (development plan 3.3 Money):
    Cash, Bank, Sales, Purchases, GST input/output, Inventory, COGS, Capital and the rest
    (``apps.ledger.chart``)."""
    from apps.ledger.services import ensure_system_accounts

    ensure_system_accounts(business=business, user=user)


def create_default_units(*, business, user) -> None:
    """Pieces, Kilogram, Litre and the other common units (``catalog.services``)."""
    from apps.catalog.services import ensure_default_units

    ensure_default_units(business=business, user=user)
