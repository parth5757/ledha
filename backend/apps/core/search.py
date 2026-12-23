"""Fuzzy name search (development plan 3.2: Postgres trigram, ``pg_trgm``).

A row matches when one of its codes is exactly the term (SKU, barcode, GSTIN, phone),
its name contains the term, or its name is similar enough to the term to catch typos
("aashirwad" finds "Aashirvaad"). Exact codes come first, then the most similar names.
The models have a trigram index on ``UPPER(name)``.
"""

from django.contrib.postgres.search import TrigramWordSimilarity
from django.db.models import Case, IntegerField, Q, Value, When
from django.db.models.functions import Upper
from drf_spectacular.utils import OpenApiParameter

MAX_TERM = 100
MIN_SIMILARITY = 0.5


def search_parameter(codes: str) -> OpenApiParameter:
    return OpenApiParameter(
        "search",
        str,
        description=f"Name (fuzzy, typos allowed), or exact {codes}. Best matches first.",
    )


def fuzzy_search(queryset, term: str, *, exact: Q | None = None, name_field: str = "name"):
    term = (term or "").strip()[:MAX_TERM]
    if not term:
        return queryset
    exact_match = exact if exact is not None else Q(pk__in=[])
    return (
        queryset.annotate(
            similarity=TrigramWordSimilarity(Value(term.upper()), Upper(name_field)),
            exact_code=Case(
                When(exact_match, then=Value(1)), default=Value(0), output_field=IntegerField()
            ),
        )
        .filter(
            Q(exact_code=1)
            | Q(**{f"{name_field}__icontains": term})
            | Q(similarity__gte=MIN_SIMILARITY)
        )
        .order_by("-exact_code", "-similarity", name_field, "pk")
    )
