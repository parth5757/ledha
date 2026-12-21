"""Endpoint discovery and tenant-isolation checks (testing plan A5.1).

``discover()`` walks the URLconf and returns every route under /api/v1/. Each one must be
a tenant viewset (``TenantGenericViewSet``), a report (``TenantReportView``), an
account-scoped view (``AccountScopedMixin``: logged in, no business) or a view on
``PUBLIC_VIEWS``. ``check_isolation()`` runs the A5.1 checks against one tenant endpoint
and ``check_report_isolation()`` against one report; both raise AssertionError listing
every leak.
``check_requires_login()`` checks that an endpoint refuses anonymous requests.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

from django.urls import URLPattern, URLResolver, get_resolver, reverse
from drf_spectacular.views import SpectacularAPIView
from rest_framework import serializers

from apps.accounts import views as accounts_views
from apps.audit.services import snapshot
from apps.core.models import TenantModel
from apps.core.views import AccountScopedMixin, HealthView
from apps.core.viewsets import TenantGenericViewSet, TenantReportView
from apps.tenancy.views import InvitePreviewView
from tests.conftest import api_client
from tests.factories import REPORT_FACTORIES, TENANT_FACTORIES

API_PREFIX = "api/v1/"

# Views under /api/v1/ that are deliberately not tenant-scoped. Adding a view here is a
# security decision: it will be reachable without X-Business-ID.
PUBLIC_VIEWS: set[type] = {
    HealthView,
    SpectacularAPIView,
    accounts_views.RegisterView,
    accounts_views.LoginView,
    accounts_views.RefreshView,
    accounts_views.LogoutView,
    accounts_views.PasswordResetRequestView,
    accounts_views.PasswordResetConfirmView,
    InvitePreviewView,
}


@dataclass(frozen=True)
class Endpoint:
    route: str
    name: str | None
    view_class: type
    methods: tuple[str, ...]  # lower-case HTTP methods the route answers
    actions: tuple[tuple[str, str], ...]  # (method, viewset action), empty for plain views
    is_detail: bool
    urlconf: str | None

    @property
    def is_tenant(self) -> bool:
        return issubclass(self.view_class, TenantGenericViewSet)

    @property
    def is_report(self) -> bool:
        return issubclass(self.view_class, TenantReportView)

    @property
    def is_account(self) -> bool:
        return issubclass(self.view_class, AccountScopedMixin)

    @property
    def label(self) -> str:
        return f"/{self.route} [{self.view_class.__name__}]"

    def url(self, pk=None) -> str:
        kwargs = {}
        if self.is_detail:
            lookup = self.view_class.lookup_url_kwarg or self.view_class.lookup_field
            kwargs[lookup] = pk
        return reverse(self.name, kwargs=kwargs, urlconf=self.urlconf)


def _clean(pattern) -> str:
    return str(pattern).removeprefix("^").removesuffix("$")


def _walk(patterns, prefix: str, namespace: str, urlconf, found: list[Endpoint]) -> None:
    for entry in patterns:
        route = prefix + _clean(entry.pattern)
        if isinstance(entry, URLResolver):
            ns = f"{namespace}{entry.namespace}:" if entry.namespace else namespace
            _walk(entry.url_patterns, route, ns, urlconf, found)
            continue
        if not isinstance(entry, URLPattern) or not route.startswith(API_PREFIX):
            continue
        view_class = getattr(entry.callback, "cls", None) or getattr(
            entry.callback, "view_class", None
        )
        if view_class is None:
            raise AssertionError(f"/{route} is a function view; API views must be DRF classes.")
        if "format" in entry.pattern.regex.groupindex:
            continue  # format-suffix duplicate of another route
        actions = getattr(entry.callback, "actions", None)
        if actions:
            # Destructive methods last, so a leaky DELETE cannot hide a leaky GET.
            methods = tuple(sorted(actions, key=lambda m: (m == "delete", m)))
        else:
            methods = tuple(
                m for m in view_class.http_method_names if m != "options" and hasattr(view_class, m)
            )
        initkwargs = getattr(entry.callback, "initkwargs", {}) or {}
        is_detail = initkwargs.get("detail", bool(entry.pattern.regex.groupindex))
        found.append(
            Endpoint(
                route=route,
                name=f"{namespace}{entry.name}" if entry.name else None,
                view_class=view_class,
                methods=methods,
                actions=tuple(sorted((actions or {}).items())),
                is_detail=bool(is_detail),
                urlconf=urlconf,
            )
        )


def discover(urlconf: str | None = None) -> list[Endpoint]:
    found: list[Endpoint] = []
    _walk(get_resolver(urlconf).url_patterns, "", "", urlconf, found)
    return found


def unscoped_views(endpoints: list[Endpoint]) -> list[str]:
    """Routes that are neither tenant-scoped, account-scoped nor deliberately public."""
    return [
        e.label
        for e in endpoints
        if not (e.is_tenant or e.is_report or e.is_account) and e.view_class not in PUBLIC_VIEWS
    ]


# --- The checks ----------------------------------------------------------------------


def login_problems(endpoint: Endpoint, url: str, body: dict | None = None, business=None):
    """Every method without a token must answer 401 ``not_authenticated``, with a
    ``WWW-Authenticate`` header telling the client to send a bearer token."""
    problems = []
    for method in endpoint.methods:
        response = _send(api_client(None, business), method, url, body)
        code = _error_code(response)
        if response.status_code != 401 or code != "not_authenticated":
            problems.append(
                f"{method.upper()} without login: expected 401 not_authenticated, "
                f"got {response.status_code} {code}"
            )
        elif not response.headers.get("WWW-Authenticate", "").startswith("Bearer"):
            problems.append(f"{method.upper()} without login: no WWW-Authenticate: Bearer header")
    return problems


def check_requires_login(endpoint: Endpoint) -> None:
    """For account-scoped endpoints (logged in, no business). Any id will do for detail
    routes: the login check must come before the object is looked up."""
    problems = login_problems(endpoint, endpoint.url(uuid.UUID(int=0)))
    assert not problems, f"{endpoint.label} is open without login:\n  " + "\n  ".join(problems)


def _model(endpoint: Endpoint):
    queryset = getattr(endpoint.view_class, "queryset", None)
    assert queryset is not None, f"{endpoint.label}: TenantViewSet needs a queryset."
    return queryset.model


def _factory(model):
    factory = TENANT_FACTORIES.get(model)
    assert factory is not None, (
        f"No factory for {model._meta.label}. Add one to TENANT_FACTORIES in "
        f"tests/factories.py so the tenant-isolation test covers its endpoint."
    )
    return factory


def _error_code(response) -> str | None:
    if not response.content:  # e.g. 204 No Content
        return None
    try:
        return response.json().get("error", {}).get("code")
    except (ValueError, AttributeError):
        return None


def _rows(response) -> list[dict]:
    data = response.json()
    return data["results"] if isinstance(data, dict) and "results" in data else data


def _send(client, method: str, url: str, body: dict | None = None):
    if method in ("post", "put", "patch"):
        return getattr(client, method)(
            url, data=json.dumps(body or {}), content_type="application/json"
        )
    return getattr(client, method)(url)


def tenant_related_fields(endpoint: Endpoint) -> dict[str, tuple[type, bool]]:
    """Writable fields of the create serializer that point to a tenant model.

    Returns {field name: (related model, is many-to-many)}.
    """
    view = endpoint.view_class()
    view.action, view.request, view.format_kwarg, view.kwargs = "create", None, None, {}
    serializer = view.get_serializer_class()(context={})
    found = {}
    for name, field in serializer.fields.items():
        many = isinstance(field, serializers.ManyRelatedField)
        target = field.child_relation if many else field
        if field.read_only or not isinstance(target, serializers.RelatedField):
            continue
        model = getattr(target.queryset, "model", None)
        if model is not None and issubclass(model, TenantModel):
            found[name] = (model, many)
    return found


def check_isolation(endpoint: Endpoint, *, user_a, business_a, business_b) -> None:
    model = _model(endpoint)
    factory = _factory(model)
    obj_a = factory.make(business_a)
    obj_b = factory.make(business_b)
    b_before = snapshot(model.objects.get(pk=obj_b.pk))  # as stored, not as built

    client = api_client(user_a, business_a)
    problems: list[str] = []
    url = endpoint.url(obj_a.pk)

    # Not logged in → exactly 401 not_authenticated, for every method.
    problems += login_problems(endpoint, url, factory.payload(business_a), business_a)

    # X-Business-ID of a business the user is not a member of → 403, for every method.
    foreign_header = api_client(user_a, business_b)
    for method in endpoint.methods:
        response = _send(foreign_header, method, url, factory.payload(business_a))
        if response.status_code != 403:
            problems.append(
                f"{method.upper()} with Business B's X-Business-ID: expected 403, "
                f"got {response.status_code}"
            )

    if endpoint.is_detail:
        # Business B's object id → 404 for every method, and B's object is untouched.
        url_b = endpoint.url(obj_b.pk)
        for method in endpoint.methods:
            response = _send(client, method, url_b, factory.payload(business_a))
            if response.status_code != 404:
                problems.append(
                    f"{method.upper()} on Business B's object: expected 404, "
                    f"got {response.status_code}"
                )
        still_there = model.objects.filter(pk=obj_b.pk).first()
        if still_there is None:
            problems.append("Business B's object was deleted through Business A.")
        elif snapshot(still_there) != b_before:
            problems.append("Business B's object was changed through Business A.")
    else:
        actions = dict(endpoint.actions)
        if actions.get("get") == "list":
            response = client.get(url)
            if response.status_code != 200:
                problems.append(f"GET list: expected 200, got {response.status_code}")
            else:
                ids = {str(row.get("id")) for row in _rows(response)}
                if str(obj_b.pk) in ids:
                    problems.append("GET list returned Business B's row.")
                if str(obj_a.pk) not in ids:
                    problems.append("GET list did not return Business A's row (check 'id' field).")

        if actions.get("post") == "create":
            problems += _check_create(endpoint, client, model, factory, business_a, business_b)

    assert not problems, f"{endpoint.label} leaks across businesses:\n  " + "\n  ".join(problems)


def _check_create(endpoint, client, model, factory, business_a, business_b) -> list[str]:
    problems = []
    url = endpoint.url()

    # A foreign key to Business B's object → 400 on that field, nothing created.
    for name, (related_model, many) in tenant_related_fields(endpoint).items():
        foreign = _factory(related_model).make(business_b)
        body = factory.payload(business_a)
        body[name] = [str(foreign.pk)] if many else str(foreign.pk)
        count = model.objects.count()
        response = _send(client, "post", url, body)
        fields = response.json().get("error", {}).get("fields", {}) if response.content else {}
        if response.status_code != 400 or not any(
            key == name or key.startswith(f"{name}[") for key in fields
        ):
            problems.append(
                f"POST with '{name}' pointing to Business B's object: expected 400 on "
                f"'{name}', got {response.status_code} {fields}"
            )
        if model.objects.count() != count:
            problems.append(f"POST with '{name}' from Business B created a row.")

    # The client cannot choose the business: a valid create always lands in A.
    body = {**factory.payload(business_a), "business": str(business_b.pk)}
    response = _send(client, "post", url, body)
    if response.status_code == 201:
        created = model.objects.get(pk=response.json()["id"])
        if created.business_id != business_a.pk:
            problems.append("POST with business=B created the row in Business B.")
    else:
        problems.append(f"POST with a valid body: expected 201, got {response.status_code}")
    return problems


def check_report_isolation(endpoint: Endpoint, *, user_a, business_a, business_b) -> None:
    """A report of Business A never contains Business B's data (A5.1 for reports)."""
    factory = REPORT_FACTORIES.get(endpoint.view_class)
    assert factory is not None, (
        f"No report factory for {endpoint.view_class.__name__}. Add one to REPORT_FACTORIES "
        f"in tests/factories.py so the tenant-isolation test covers this report."
    )
    url = endpoint.url()
    problems = login_problems(endpoint, url, None, business_a)

    response = _send(api_client(user_a, business_b), "get", url)
    if response.status_code != 403:
        problems.append(
            f"GET with Business B's X-Business-ID: expected 403, got {response.status_code}"
        )

    mine, theirs = factory.seed(business_a), factory.seed(business_b)
    response = _send(api_client(user_a, business_a), "get", url)
    if response.status_code != 200:
        problems.append(f"GET: expected 200, got {response.status_code}")
    else:
        found = factory.markers(response.json())
        if found & theirs:
            problems.append("The report shows Business B's data.")
        if not mine <= found:
            problems.append("The report does not show Business A's own data.")
    assert not problems, f"{endpoint.label} leaks across businesses:\n  " + "\n  ".join(problems)
