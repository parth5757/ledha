"""Custom user model.

People log in with their email or Indian mobile number (development plan 3.1).
``username`` stays only for Django admin and ``createsuperuser``; the API fills it with
an internal value that nobody sees. Users are never deleted: removing someone from a
business deactivates their Membership, so their audit history stays.
"""

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.core.validators import STORED_PHONE_REGEX


class Language(models.TextChoices):
    ENGLISH = "en", "English"
    HINDI = "hi", "हिन्दी"
    GUJARATI = "gu", "ગુજરાતી"


class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    full_name = models.CharField(_("full name"), max_length=150, blank=True)
    phone = models.CharField(
        _("mobile number"), max_length=13, blank=True, help_text="Stored as +91XXXXXXXXXX."
    )
    language = models.CharField(max_length=5, choices=Language.choices, default=Language.ENGLISH)

    class Meta:
        db_table = "accounts_user"
        constraints = [
            models.UniqueConstraint(
                Lower("email"), condition=~Q(email=""), name="user_unique_email"
            ),
            models.UniqueConstraint(
                fields=["phone"], condition=~Q(phone=""), name="user_unique_phone"
            ),
            models.CheckConstraint(
                condition=Q(phone="") | Q(phone__regex=STORED_PHONE_REGEX),
                name="user_phone_format",
            ),
        ]

    def __str__(self) -> str:
        return self.full_name or self.email or self.phone or self.username
