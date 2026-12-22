from decimal import Decimal

from django.db.models import DecimalField, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.exceptions import PermissionDenied

from apps.core.search import fuzzy_search, search_parameter
from apps.core.viewsets import ExcelImportMixin, MasterViewSet
from apps.ledger.models import JournalLine
from apps.tenancy.permissions import (
    CanCreateSales,
    CanManageMasters,
    CanViewParties,
    Capability,
    has_capability,
)

from . import imports, services
from .models import Party, PartyType
from .serializers import PartySerializer


def _balance():
    lines = (
        JournalLine.objects.filter(account_id=OuterRef("ledger_account_id"))
        .order_by()
        .values("account_id")
        .annotate(net=Sum("debit") - Sum("credit"))
        .values("net")
    )
    money = DecimalField(max_digits=18, decimal_places=2)
    return Coalesce(Subquery(lines, output_field=money), Value(Decimal("0.00")), output_field=money)


@extend_schema_view(list=extend_schema(parameters=[search_parameter("GSTIN or phone")]))
class PartyViewSet(ExcelImportMixin, MasterViewSet):
    """Customers and vendors. Every role but delivery may read them; owner and
    accountant change them; billing staff may also add customers at the counter."""

    import_columns = imports.COLUMNS
    import_sheet = "Parties"
    import_permission_classes = (CanManageMasters,)
    queryset = Party.objects.annotate(balance=_balance()).order_by("name", "pk")
    serializer_class = PartySerializer
    permission_classes = (CanManageMasters,)
    read_permission_classes = (CanViewParties,)
    filterset_fields = ("type", "state_code", "is_active")

    def get_permissions(self):
        if self.action == "create":
            return [(CanManageMasters | CanCreateSales)()]
        return super().get_permissions()

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if self.action != "list":
            return queryset
        term = self.request.query_params.get("search", "").strip()
        digits = "".join(ch for ch in term if ch.isdigit())
        exact = Q(gstin=term.upper())
        if len(digits) >= 10:
            exact |= Q(phone__endswith=digits[-10:])
        return fuzzy_search(queryset, term, exact=exact)

    def import_row(self, values):
        return imports.import_party(
            business=self.request.business, user=self.request.user, values=values
        )

    def _reload(self, party):
        return self.get_queryset().get(pk=party.pk)  # with its balance

    def create_object(self, data):
        if not has_capability(self.request.membership, Capability.MANAGE_MASTERS) and (
            data.get("type") != PartyType.CUSTOMER
        ):
            raise PermissionDenied(_("Your role may add customers only."))
        party = services.create_party(
            business=self.request.business, user=self.request.user, data=data
        )
        return self._reload(party)

    def update_object(self, instance, data):
        return self._reload(services.update_party(instance, user=self.request.user, data=data))

    def delete_object(self, instance):
        services.delete_party(instance, user=self.request.user)

    def set_active(self, instance, active):
        party = services.set_party_active(instance, user=self.request.user, active=active)
        return self._reload(party)
