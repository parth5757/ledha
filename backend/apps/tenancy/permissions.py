"""Roles and what they may do (development plan 2.2.4, 3.2.6).

Each role maps to a set of capabilities. Endpoints require a capability through the DRF
permission classes below, never a role name, so changing what a role may do is a
one-line change here. The backend is the real gate; the UI only hides what a role
cannot do (``GET /businesses/`` returns the capabilities for that).

Owner: everything, including deleting drafts, cancelling posted documents, settings
and users.
Accountant: all accounting, reports and GST. No user management or business settings.
Billing staff: create invoices and receive payments. No purchase cost, profit or reports.
Store staff: stock movements, transfers and receiving purchases. No money screens.
Delivery person: only their own assigned deliveries (mobile).
"""

from django.db import models
from django.utils.translation import gettext_lazy as _
from rest_framework.permissions import BasePermission

from .models import Role


class Capability(models.TextChoices):
    MANAGE_USERS = "manage_users", _("Invite people, change roles, remove people")
    MANAGE_BUSINESS = "manage_business", _("Change business details and settings")
    DELETE_DRAFTS = "delete_drafts", _("Delete draft documents")
    CANCEL_DOCUMENTS = "cancel_documents", _("Cancel posted documents")
    MANAGE_MASTERS = "manage_masters", _("Manage products, parties and tax rates")
    VIEW_PARTIES = "view_parties", _("See customers and vendors")
    VIEW_STOCK = "view_stock", _("See stock levels and movements")
    VIEW_COST = "view_cost", _("See purchase cost and margin")
    VIEW_REPORTS = "view_reports", _("See reports and GST returns")
    MANAGE_ACCOUNTS = "manage_accounts", _("Journal, banking, loans, expenses and GST")
    CREATE_SALES = "create_sales", _("Create sales invoices")
    RECEIVE_PAYMENTS = "receive_payments", _("Receive payments")
    MAKE_PAYMENTS = "make_payments", _("Make payments")
    CREATE_PURCHASES = "create_purchases", _("Create purchase bills")
    RECEIVE_PURCHASES = "receive_purchases", _("Receive purchased goods into stock")
    MANAGE_STOCK = "manage_stock", _("Stock adjustments, transfers and counts")
    MANAGE_HR = "manage_hr", _("Employees, attendance and salaries")
    MANAGE_DELIVERIES = "manage_deliveries", _("Assign and track all deliveries")
    OWN_DELIVERIES = "own_deliveries", _("Update deliveries assigned to me")


C = Capability

ROLE_CAPABILITIES: dict[str, frozenset[str]] = {
    Role.OWNER: frozenset(C.values),
    Role.ACCOUNTANT: frozenset(
        {
            C.MANAGE_MASTERS,
            C.VIEW_PARTIES,
            C.VIEW_STOCK,
            C.VIEW_COST,
            C.VIEW_REPORTS,
            C.MANAGE_ACCOUNTS,
            C.CREATE_SALES,
            C.RECEIVE_PAYMENTS,
            C.MAKE_PAYMENTS,
            C.CREATE_PURCHASES,
        }
    ),
    Role.BILLING_STAFF: frozenset(
        {C.CREATE_SALES, C.RECEIVE_PAYMENTS, C.VIEW_PARTIES, C.VIEW_STOCK}
    ),
    Role.STORE_STAFF: frozenset(
        {C.RECEIVE_PURCHASES, C.MANAGE_STOCK, C.VIEW_PARTIES, C.VIEW_STOCK}
    ),
    Role.DELIVERY: frozenset({C.OWN_DELIVERIES}),
}


def capabilities_of(role: str) -> frozenset[str]:
    return ROLE_CAPABILITIES.get(role, frozenset())


def has_capability(membership, capability: str) -> bool:
    return (
        membership is not None
        and membership.is_active
        and capability in capabilities_of(membership.role)
    )


class HasCapability(BasePermission):
    """Allows the request when the current membership has ``capability``.

    Needs ``request.membership``, which ``TenantViewSet`` sets before permission
    classes run. Without it the request is refused.
    """

    capability: str = ""
    message = _("Your role in this business does not allow this.")

    def has_permission(self, request, view) -> bool:
        return has_capability(getattr(request, "membership", None), self.capability)


def _permission(capability: str) -> type[HasCapability]:
    name = "Can" + "".join(part.title() for part in capability.split("_"))
    return type(name, (HasCapability,), {"capability": capability, "__module__": __name__})


class IsOwner(BasePermission):
    message = _("Only the owner can do this.")

    def has_permission(self, request, view) -> bool:
        membership = getattr(request, "membership", None)
        return membership is not None and membership.is_active and membership.role == Role.OWNER


CanManageUsers = _permission(C.MANAGE_USERS)
CanManageBusiness = _permission(C.MANAGE_BUSINESS)
CanDeleteDrafts = _permission(C.DELETE_DRAFTS)
CanCancelDocuments = _permission(C.CANCEL_DOCUMENTS)
CanManageMasters = _permission(C.MANAGE_MASTERS)
CanViewParties = _permission(C.VIEW_PARTIES)
CanViewStock = _permission(C.VIEW_STOCK)
CanViewCost = _permission(C.VIEW_COST)
CanViewReports = _permission(C.VIEW_REPORTS)
CanManageAccounts = _permission(C.MANAGE_ACCOUNTS)
CanCreateSales = _permission(C.CREATE_SALES)
CanReceivePayments = _permission(C.RECEIVE_PAYMENTS)
CanMakePayments = _permission(C.MAKE_PAYMENTS)
CanCreatePurchases = _permission(C.CREATE_PURCHASES)
CanReceivePurchases = _permission(C.RECEIVE_PURCHASES)
CanManageStock = _permission(C.MANAGE_STOCK)
CanManageHr = _permission(C.MANAGE_HR)
CanManageDeliveries = _permission(C.MANAGE_DELIVERIES)
CanOwnDeliveries = _permission(C.OWN_DELIVERIES)
