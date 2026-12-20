from django.apps import AppConfig


class TenantTestAppConfig(AppConfig):
    name = "tests.tenant_testapp"
    label = "tenant_testapp"
    verbose_name = "Tenant test app (tests only)"
