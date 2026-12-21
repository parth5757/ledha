"""Ledger invariants (testing plan A3), used by tests now and the nightly job later.

I1: every journal entry has at least two lines and total debit = total credit.
I2: across the business, total debit = total credit (so the trial balance balances).
Also: no line belongs to a different business or date than its entry (I9, ledger part).
"""

from django.db.models import Count, F, Q, Sum

from .models import JournalEntry, JournalLine


def check_ledger(business) -> list[str]:
    """Every broken invariant, as readable messages. Empty means healthy."""
    problems: list[str] = []

    unbalanced = (
        JournalEntry.objects.for_business(business)
        .annotate(
            n=Count("lines"),
            debit=Sum("lines__debit", default=0),
            credit=Sum("lines__credit", default=0),
        )
        .filter(Q(n__lt=2) | ~Q(debit=F("credit")))
    )
    for entry in unbalanced:
        problems.append(
            f"I1: entry {entry.pk} has {entry.n} lines, debit {entry.debit}, credit {entry.credit}"
        )

    totals = JournalLine.objects.for_business(business).aggregate(
        debit=Sum("debit", default=0), credit=Sum("credit", default=0)
    )
    if totals["debit"] != totals["credit"]:
        problems.append(f"I2: total debit {totals['debit']} != total credit {totals['credit']}")

    mismatched = JournalLine.objects.filter(entry__business=business).filter(
        ~Q(business=F("entry__business"))
        | ~Q(account__business=F("entry__business"))
        | ~Q(date=F("entry__date"))
    )
    for line in mismatched:
        problems.append(f"I9: line {line.pk} does not match its entry's business or date")
    return problems
