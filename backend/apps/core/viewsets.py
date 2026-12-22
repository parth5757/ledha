"""Base viewset for every tenant endpoint (development plan 3.2.1, 3.2.2, 3.2.4).

``TenantViewSet``:
- requires login and an active membership in the business named by ``X-Business-ID``;
- always filters ``get_queryset()`` by ``request.business``, so another business's
  object is a 404;
- creates, updates and deletes through service functions (never ``serializer.save()``),
  which set the business, run in a transaction and write the audit log;
- honours ``Idempotency-Key`` on every POST.

Modules point the three hooks (``create_object``, ``update_object``, ``delete_object``)
at their own services when they have real business rules.

``TenantGenericViewSet`` has all of the above but no actions; endpoints that offer only
some actions (no delete, no create) combine it with DRF's mixins, listing
``TenantGenericViewSet`` *first* so its ``perform_*`` hooks win (enforced below).
``PartialUpdateMixin`` gives PATCH without PUT. Role permissions are
``apps.tenancy.permissions`` classes in ``permission_classes``; they run after the
business is resolved, so they can read ``request.membership``.
"""

from django.db import transaction
from django.http import HttpResponse
from django.utils.translation import gettext as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, parsers, serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import SAFE_METHODS
from rest_framework.response import Response
from rest_framework.views import APIView

from . import idempotency, services
from .schema import TenantAutoSchema
from .serializers import TenantModelSerializer
from .tenancy import resolve_business

_DRF_PERFORM_HOOKS = {
    "perform_create": mixins.CreateModelMixin.perform_create,
    "perform_update": mixins.UpdateModelMixin.perform_update,
    "perform_destroy": mixins.DestroyModelMixin.perform_destroy,
}


class PartialUpdateMixin:
    """PATCH without PUT: the router only routes the actions a viewset has."""

    def partial_update(self, request, *args, **kwargs):
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)


class TenantScopedMixin:
    """Login first (401), then business membership (400/403), then role permissions.

    Business resolution happens before the permission classes run, so they can read
    ``request.membership``.
    """

    schema = TenantAutoSchema()

    def check_permissions(self, request):
        if not (request.user and request.user.is_authenticated):
            self.permission_denied(request)
        resolve_business(request)
        super().check_permissions(request)


class TenantReportView(TenantScopedMixin, APIView):
    """Base for report endpoints: read-only, scoped to ``request.business``.

    A report must read only ``request.business``'s rows (``for_business``). The
    isolation test seeds data in two businesses through ``REPORT_FACTORIES`` in
    tests/factories.py and checks that one business's report never shows the other's.
    """

    http_method_names = ["get", "head", "options"]


class TenantGenericViewSet(TenantScopedMixin, viewsets.GenericViewSet):
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # DRF's hooks call serializer.save(), which would skip the business, the
        # service layer and the audit log.
        for name, drf_hook in _DRF_PERFORM_HOOKS.items():
            if getattr(cls, name) is drf_hook:
                raise TypeError(
                    f"{cls.__name__}: list TenantGenericViewSet before DRF's mixins, so "
                    f"its {name} (which calls the services) is used."
                )

    # --- Tenancy -----------------------------------------------------------------

    def get_queryset(self):
        queryset = super().get_queryset()
        if getattr(self, "swagger_fake_view", False):  # OpenAPI schema generation
            return queryset.none()
        queryset = queryset.for_business(self.request.business)
        if not queryset.ordered:  # stable pages: newest first unless the viewset says otherwise
            queryset = queryset.order_by("-created_at", "-pk")
        return queryset

    def get_serializer_class(self):
        serializer_class = super().get_serializer_class()
        if not issubclass(serializer_class, TenantModelSerializer):
            raise TypeError(
                f"{type(self).__name__} must use a TenantModelSerializer, "
                f"got {serializer_class.__name__}."
            )
        return serializer_class

    @property
    def model(self):
        return self.queryset.model

    # --- Writes go through services ------------------------------------------------

    def create_object(self, data: dict):
        return services.create_object(
            self.model, business=self.request.business, user=self.request.user, data=data
        )

    def update_object(self, instance, data: dict):
        return services.update_object(instance, user=self.request.user, data=data)

    def delete_object(self, instance) -> None:
        services.delete_object(instance, user=self.request.user)

    def perform_create(self, serializer):
        serializer.instance = self.create_object(serializer.validated_data)

    def perform_update(self, serializer):
        serializer.instance = self.update_object(serializer.instance, serializer.validated_data)

    def perform_destroy(self, instance):
        self.delete_object(instance)

    # --- Idempotency (POST only) -------------------------------------------------
    #
    # A POST with an Idempotency-Key runs in one transaction that also holds the key's
    # row. A parallel request with the same key waits on that row; when the first one
    # commits it gets the stored response, when the first one fails (and rolls back) it
    # runs normally. A failed request therefore never keeps the key.

    def _uses_idempotency(self, request) -> bool:
        return request.method == "POST" and idempotency.HEADER in request.headers

    def dispatch(self, request, *args, **kwargs):
        self._idempotency_record = None
        if self._uses_idempotency(request):
            with transaction.atomic():
                return super().dispatch(request, *args, **kwargs)
        return super().dispatch(request, *args, **kwargs)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if self._uses_idempotency(request):
            self._idempotency_record = idempotency.claim(
                business=request.business,
                user=request.user,
                key=request.headers[idempotency.HEADER],
                request_hash=idempotency.fingerprint(
                    method=request.method,
                    path=request.path,
                    user_id=request.user.pk,
                    data=request.data,
                ),
            )

    def handle_exception(self, exc):
        if isinstance(exc, idempotency.StoredResponse):
            return Response(
                exc.body, status=exc.status_code, headers={idempotency.REPLAY_HEADER: "true"}
            )
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        record = getattr(self, "_idempotency_record", None)
        if record is not None:
            self._idempotency_record = None
            if status.is_success(response.status_code):
                idempotency.complete(record, status_code=response.status_code, body=response.data)
            else:
                transaction.set_rollback(True)
        return response


class TenantViewSet(
    TenantGenericViewSet,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    mixins.ListModelMixin,
):
    """List, create, retrieve, update and delete, scoped to the current business."""


class MasterViewSet(
    TenantGenericViewSet,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    PartialUpdateMixin,
    mixins.DestroyModelMixin,
    mixins.ListModelMixin,
):
    """Master data (products, parties, units, ...): list, create, retrieve, PATCH, delete,
    plus ``deactivate`` and ``reactivate`` (rule R3).

    Delete works only while nothing refers to the record (``PROTECT``); afterwards it
    answers 409 ``in_use`` and the record must be deactivated instead. Inactive records
    stay readable (old documents show them) and are filtered out of pickers with
    ``?is_active=true``.

    Reads use ``read_permission_classes``; everything else ``permission_classes``.
    """

    read_permission_classes: tuple = ()

    def get_permissions(self):
        if self.request is not None and self.request.method in SAFE_METHODS:
            return [permission() for permission in self.read_permission_classes]
        return super().get_permissions()

    def set_active(self, instance, active: bool):
        """Hook: modules with rules about (de)activation override this."""
        return services.update_object(instance, user=self.request.user, data={"is_active": active})

    @extend_schema(request=None, description="Hide the record from pickers. History keeps it.")
    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        instance = self.set_active(self.get_object(), False)
        return Response(self.get_serializer(instance).data)

    @extend_schema(request=None, description="Make a deactivated record usable again.")
    @action(detail=True, methods=["post"])
    def reactivate(self, request, pk=None):
        instance = self.set_active(self.get_object(), True)
        return Response(self.get_serializer(instance).data)


class ImportUploadSerializer(serializers.Serializer):
    file = serializers.FileField(help_text="An .xlsx file: header row, then one record per row.")
    dry_run = serializers.BooleanField(
        default=False, help_text="Check the whole file and report errors; import nothing."
    )


class ImportResultSerializer(serializers.Serializer):
    created = serializers.IntegerField(help_text="Records created (or that would be, dry run).")
    dry_run = serializers.BooleanField()


class ExcelImportMixin:
    """Adds ``POST <list>/import/`` and ``GET <list>/import-template/`` (3.4.2).

    The viewset sets ``import_columns`` and ``import_sheet`` and implements
    ``import_row(values)``, which creates one record through the module's services.
    Both actions need ``import_permission_classes``.
    """

    import_columns: tuple = ()
    import_sheet = "Import"
    import_permission_classes: tuple = ()

    def get_permissions(self):
        if self.action in ("import_file", "import_template"):
            return [permission() for permission in self.import_permission_classes]
        return super().get_permissions()

    def import_row(self, values: dict):
        raise NotImplementedError

    @extend_schema(
        request={"multipart/form-data": ImportUploadSerializer},
        responses={201: ImportResultSerializer, 200: ImportResultSerializer},
        description=(
            "Validates every row first. Any error: 400 with every row's errors under "
            "error.fields (e.g. rows[5].sale_price) and nothing is imported. Otherwise "
            "everything is imported in one transaction (201). Dry run: 200, nothing kept."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="import",
        parser_classes=[parsers.MultiPartParser],
    )
    def import_file(self, request):
        from . import excel

        upload = ImportUploadSerializer(data=request.data)
        upload.is_valid(raise_exception=True)
        rows = excel.read_sheet(upload.validated_data["file"], self.import_columns)
        result = excel.run_import(rows, self.import_row, dry_run=upload.validated_data["dry_run"])
        if result.errors:
            failed = len({key.split("]")[0] for key in result.errors})
            raise excel.ImportRowsInvalid(
                _("%(count)s rows have errors. Nothing was imported; fix them and upload again.")
                % {"count": failed},
                fields=result.errors,
            )
        code = status.HTTP_200_OK if result.dry_run else status.HTTP_201_CREATED
        return Response({"created": result.created, "dry_run": result.dry_run}, status=code)

    @extend_schema(
        responses={
            (
                200,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ): OpenApiTypes.BINARY
        },
        description="An Excel template with the columns, an example row and a help sheet.",
    )
    @action(detail=False, methods=["get"], url_path="import-template")
    def import_template(self, request):
        from . import excel

        content = excel.build_template(self.import_columns, sheet_title=self.import_sheet)
        response = HttpResponse(content, content_type=excel.XLSX_CONTENT_TYPE)
        filename = f"ledha-{self.import_sheet.lower()}-template.xlsx"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response
