"""Per-request context (IP address and device) for the audit log (rule R8).

A Django middleware stores it in a context variable so services can read it without
every call passing the request around. Outside a request (Celery, shell) it is empty.
"""

from contextvars import ContextVar
from dataclasses import dataclass

DEVICE_HEADER = "X-Device-ID"
DEVICE_MAX_LENGTH = 100


@dataclass(frozen=True)
class RequestContext:
    ip: str | None = None
    device: str = ""


_EMPTY = RequestContext()
_current: ContextVar[RequestContext | None] = ContextVar("ledha_request_context", default=None)


def get_request_context() -> RequestContext:
    return _current.get() or _EMPTY


def client_ip(request) -> str | None:
    # Only REMOTE_ADDR: X-Forwarded-For can be forged unless a trusted proxy sets it,
    # and which proxy is trusted depends on hosting (not chosen yet).
    return request.META.get("REMOTE_ADDR") or None


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        context = RequestContext(
            ip=client_ip(request),
            device=request.headers.get(DEVICE_HEADER, "")[:DEVICE_MAX_LENGTH],
        )
        token = _current.set(context)
        try:
            return self.get_response(request)
        finally:
            _current.reset(token)
