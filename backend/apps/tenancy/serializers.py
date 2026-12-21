"""Input and output shapes for businesses, members and invites. Logic lives in services."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.core.serializers import TenantModelSerializer

from .models import Business, Invite, InviteStatus, Membership, Role
from .permissions import Capability, capabilities_of
from .services import BUSINESS_FIELDS, display_status, invite_link


class BusinessSerializer(serializers.ModelSerializer):
    """A business as one of its members sees it, with their own role in it."""

    role = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()

    class Meta:
        model = Business
        fields = ["id", *BUSINESS_FIELDS, "fy_start_month", "role", "capabilities", "created_at"]
        read_only_fields = fields

    def _role(self, business) -> str | None:
        return self.context.get("roles", {}).get(business.pk)

    @extend_schema_field(serializers.ChoiceField(choices=Role.choices))
    def get_role(self, business) -> str | None:
        return self._role(business)

    @extend_schema_field(serializers.ListField(child=serializers.ChoiceField(Capability.choices)))
    def get_capabilities(self, business) -> list[str]:
        return sorted(capabilities_of(self._role(business)))


class _BusinessInput(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    legal_name = serializers.CharField(max_length=200, required=False, allow_blank=True)
    gstin = serializers.CharField(max_length=20, required=False, allow_blank=True)
    pan = serializers.CharField(max_length=10, required=False, allow_blank=True)
    state_code = serializers.CharField(max_length=2, help_text="GST state code, e.g. 24.")
    address = serializers.CharField(required=False, allow_blank=True)
    city = serializers.CharField(max_length=100, required=False, allow_blank=True)
    pincode = serializers.CharField(max_length=6, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=20, required=False, allow_blank=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    tax_inclusive_default = serializers.BooleanField(required=False)
    allow_negative_stock = serializers.BooleanField(required=False)
    composition_scheme = serializers.BooleanField(required=False)


class BusinessCreateSerializer(_BusinessInput):
    invoice_prefix = serializers.CharField(
        max_length=10,
        required=False,
        help_text="Sales invoice number prefix, e.g. INV/ gives INV/2627/0001.",
    )


class BusinessUpdateSerializer(_BusinessInput):
    name = serializers.CharField(max_length=200, required=False)
    state_code = serializers.CharField(max_length=2, required=False)


class MemberUserSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    full_name = serializers.CharField()
    email = serializers.EmailField()
    phone = serializers.CharField()


class MembershipSerializer(TenantModelSerializer):
    user = MemberUserSerializer(read_only=True)

    class Meta:
        model = Membership
        fields = ["id", "user", "role", "is_active", "created_at"]
        read_only_fields = ["id", "user", "is_active", "created_at"]


class InviteSerializer(TenantModelSerializer):
    status = serializers.SerializerMethodField()
    token = serializers.SerializerMethodField(
        help_text="Only in the create response. Share it, or the link, with the invitee."
    )
    accept_url = serializers.SerializerMethodField(help_text="Only in the create response.")

    class Meta:
        model = Invite
        fields = [
            "id",
            "email",
            "phone",
            "role",
            "status",
            "expires_at",
            "created_by",
            "created_at",
            "accepted_by",
            "accepted_at",
            "token",
            "accept_url",
        ]
        read_only_fields = ["id", "expires_at", "created_at", "accepted_by", "accepted_at"]
        extra_kwargs = {
            "email": {"required": False},
            "phone": {"required": False, "max_length": 20},
        }

    @extend_schema_field(serializers.ChoiceField(choices=InviteStatus.choices))
    def get_status(self, invite) -> str:
        return display_status(invite)

    def get_token(self, invite) -> str | None:
        return getattr(invite, "token", None)

    def get_accept_url(self, invite) -> str | None:
        token = getattr(invite, "token", None)
        return invite_link(token) if token else None


class InviteTokenSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=500)


class InvitePreviewSerializer(serializers.Serializer):
    business_name = serializers.CharField(source="business.name")
    role = serializers.ChoiceField(choices=Role.choices)
    invited_by = serializers.SerializerMethodField()
    sent_to = serializers.SerializerMethodField(help_text="Partly hidden email or mobile number.")
    expires_at = serializers.DateTimeField()

    def get_invited_by(self, invite) -> str:
        return str(invite.created_by) if invite.created_by else ""

    def get_sent_to(self, invite) -> str:
        if invite.email:
            name, _, domain = invite.email.partition("@")
            return f"{name[:1]}***@{domain}"
        return f"{invite.phone[:3]}******{invite.phone[-4:]}"
