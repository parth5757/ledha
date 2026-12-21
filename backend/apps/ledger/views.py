from django.utils.translation import gettext as _
from drf_spectacular.utils import extend_schema
from rest_framework import mixins
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.core.dates import business_today
from apps.core.viewsets import TenantGenericViewSet, TenantReportView
from apps.numbering.formatting import financial_year_bounds
from apps.tenancy.permissions import CanManageAccounts, CanViewReports

from . import reports
from .models import Account
from .serializers import AccountSerializer, TrialBalanceQuerySerializer, TrialBalanceSerializer


class AccountViewSet(TenantGenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    """The chart of accounts (read-only for now: custom accounts come with banking and
    expenses). Owner and accountant."""

    queryset = Account.objects.all().order_by("code", "pk")
    serializer_class = AccountSerializer
    permission_classes = (CanManageAccounts | CanViewReports,)
    filterset_fields = ("type", "is_active", "is_system")


class TrialBalanceView(TenantReportView):
    permission_classes = (CanViewReports,)

    @extend_schema(
        operation_id="report_trial_balance",
        parameters=[TrialBalanceQuerySerializer],
        responses={200: TrialBalanceSerializer},
        description=(
            "Opening balance, movements in the period and closing balance per account, "
            "from the journal. Total debits always equal total credits."
        ),
    )
    def get(self, request):
        query = TrialBalanceQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        today = business_today()
        date_to = query.validated_data.get("date_to") or today
        date_from = (
            query.validated_data.get("date_from")
            or financial_year_bounds(date_to, request.business.fy_start_month)[0]
        )
        if date_from > date_to:
            raise ValidationError({"date_from": [_("Must be on or before date_to.")]})
        report = reports.trial_balance(
            request.business,
            date_from=date_from,
            date_to=date_to,
            include_zero=query.validated_data["include_zero"],
        )
        return Response(
            TrialBalanceSerializer(
                {
                    "date_from": report.date_from,
                    "date_to": report.date_to,
                    "rows": report.rows,
                    "totals": report.totals,
                    "is_balanced": report.is_balanced,
                }
            ).data
        )
