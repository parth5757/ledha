"""Custom user model.

It exists from the first migration because Django cannot switch AUTH_USER_MODEL later.
Task 3 adds phone login, registration and the rest of authentication.
"""

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        db_table = "accounts_user"
