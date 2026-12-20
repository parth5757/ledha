"""Pagination (development plan 3.2.5): page numbers for small lists, cursors for long ones."""

from rest_framework.pagination import CursorPagination, PageNumberPagination


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class LongListCursorPagination(CursorPagination):
    """For lists that grow without limit (invoices, movements, audit log)."""

    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200
    ordering = "-created_at"
