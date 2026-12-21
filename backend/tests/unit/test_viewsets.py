import pytest
from rest_framework import mixins

from apps.core.viewsets import TenantGenericViewSet


@pytest.mark.parametrize(
    "mixin", [mixins.CreateModelMixin, mixins.UpdateModelMixin, mixins.DestroyModelMixin]
)
def test_drf_mixins_before_the_tenant_base_are_refused(mixin):
    """Otherwise DRF's perform_* would call serializer.save() and skip the services."""
    with pytest.raises(TypeError, match="list TenantGenericViewSet before DRF's mixins"):
        type("Wrong", (mixin, TenantGenericViewSet), {})


def test_tenant_base_first_is_accepted():
    type("Right", (TenantGenericViewSet, mixins.CreateModelMixin), {})
