"""Resolves the business a request works on (development plan 3.2.1).

Clients send ``X-Business-ID``. The user must have an active Membership in an active
business. Runs inside DRF (after authentication), not as a Django middleware, because
a Django middleware runs before DRF/JWT authentication and cannot see the user.
"""

import uuid

from apps.tenancy.models import Membership

from .exceptions import BusinessForbidden, BusinessRequired

HEADER = "X-Business-ID"


def resolve_business(request) -> None:
    """Set ``request.business`` and ``request.membership`` or raise 400/403."""
    raw = request.headers.get(HEADER, "").strip()
    if not raw:
        raise BusinessRequired()
    try:
        business_id = uuid.UUID(raw)
    except ValueError:
        raise BusinessRequired() from None

    membership = (
        Membership.objects.select_related("business")
        .filter(
            business_id=business_id,
            user=request.user,
            is_active=True,
            business__is_active=True,
        )
        .first()
    )
    if membership is None:
        raise BusinessForbidden()

    request.business = membership.business
    request.membership = membership
