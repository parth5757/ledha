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
"""

from django.db import transaction
from rest_framework import status, viewsets
from rest_framework.response import Response

from . import idempotency, services
from .schema import TenantAutoSchema
from .serializers import TenantModelSerializer
from .tenancy import resolve_business


class TenantViewSet(viewsets.ModelViewSet):
    schema = TenantAutoSchema()

    # --- Tenancy -----------------------------------------------------------------

    def check_permissions(self, request):
        # Login first (401), then business membership (400/403), then role permissions.
        if not (request.user and request.user.is_authenticated):
            self.permission_denied(request)
        resolve_business(request)
        super().check_permissions(request)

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
