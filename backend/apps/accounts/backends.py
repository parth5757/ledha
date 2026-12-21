"""Login with an email address or an Indian mobile number."""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import ValidationError

from apps.core.validators import normalize_email, normalize_phone


def find_user(identifier: str):
    """The user whose email or mobile number is ``identifier``, or None."""
    user_model = get_user_model()
    identifier = (identifier or "").strip()
    if not identifier:
        return None
    if "@" in identifier:
        return user_model.objects.filter(email__iexact=normalize_email(identifier)).first()
    try:
        phone = normalize_phone(identifier)
    except ValidationError:
        return None
    return user_model.objects.filter(phone=phone).first()


class EmailOrPhoneBackend(ModelBackend):
    def authenticate(self, request, identifier=None, password=None, **kwargs):
        if identifier is None or password is None:
            return None
        user = find_user(identifier)
        if user is None:
            # Hash anyway, so response time does not reveal whether the account exists.
            get_user_model()().set_password(password)
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
