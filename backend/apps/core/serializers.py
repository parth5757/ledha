from rest_framework import serializers

from .models import TenantModel

STATUS_CHOICES = ["ok", "error"]


class HealthSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=STATUS_CHOICES)
    database = serializers.ChoiceField(choices=STATUS_CHOICES)
    redis = serializers.ChoiceField(choices=STATUS_CHOICES)


# --- Error format (development plan 3.2.5) -----------------------------------------


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.CharField()
    message = serializers.CharField()
    fields = serializers.DictField(child=serializers.ListField(child=serializers.CharField()))


class ErrorResponseSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()


# --- Tenant serializers --------------------------------------------------------------


def _is_tenant_model(model) -> bool:
    return model is not None and issubclass(model, TenantModel)


class TenantModelSerializer(serializers.ModelSerializer):
    """ModelSerializer whose related fields only accept the current business's rows.

    A foreign key to another business's object is reported as "does not exist", the same
    as a random id, so the response does not reveal that the object exists.
    Needs ``request.business`` in the serializer context (TenantViewSet provides it).
    """

    # Set by the server from the request, never by the client.
    server_owned_fields = ("business", "created_by")

    def get_fields(self):
        fields = super().get_fields()
        for name in self.server_owned_fields:
            if name in fields and not fields[name].read_only:
                fields[name] = serializers.PrimaryKeyRelatedField(read_only=True)
        request = self.context.get("request")
        business = getattr(request, "business", None)
        for field in fields.values():
            self._restrict(field, business)
        return fields

    @staticmethod
    def _restrict(field, business) -> None:
        target = field.child_relation if isinstance(field, serializers.ManyRelatedField) else field
        if not isinstance(target, serializers.RelatedField) or target.read_only:
            return
        queryset = target.queryset
        if queryset is None or not _is_tenant_model(queryset.model):
            return
        if business is None:
            target.queryset = queryset.none()
        else:
            target.queryset = queryset.filter(business=business)


class HidesCostMixin:
    """Leaves ``cost_fields`` out of responses for roles without the ``view_cost``
    capability (2.2.4: no purchase cost or margin for billing and store staff). The
    schema marks these fields optional (``core.schema``). Nested serializers using the
    mixin read the same request from the root's context."""

    cost_fields: tuple[str, ...] = ()

    def sees_cost(self) -> bool:
        from apps.tenancy.permissions import Capability, has_capability

        request = self.context.get("request")
        return has_capability(getattr(request, "membership", None), Capability.VIEW_COST)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self.cost_fields and not self.sees_cost():
            for name in self.cost_fields:
                data.pop(name, None)
        return data
