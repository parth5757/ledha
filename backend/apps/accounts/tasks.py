from celery import shared_task
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.core.management import call_command
from django.utils import translation
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _

from .models import User


def password_reset_link(user: User) -> str:
    uid = urlsafe_base64_encode(force_bytes(str(user.pk)))
    token = default_token_generator.make_token(user)
    return f"{settings.FRONTEND_URL.rstrip('/')}/reset-password/{uid}/{token}"


@shared_task
def send_password_reset_email(user_id: str) -> bool:
    user = User.objects.filter(pk=user_id, is_active=True).exclude(email="").first()
    if user is None:
        return False
    minutes = settings.PASSWORD_RESET_TIMEOUT // 60
    with translation.override(user.language):
        subject = _("Reset your Ledha password")
        body = _(
            "Hello %(name)s,\n\n"
            "Open this link to choose a new Ledha password:\n%(link)s\n\n"
            "The link works once and expires in %(minutes)d minutes. If you did not ask "
            "for this, ignore this email; your password stays the same."
        ) % {
            "name": user.full_name or user.email,
            "link": password_reset_link(user),
            "minutes": minutes,
        }
    send_mail(subject, body, None, [user.email])
    return True


@shared_task
def flush_expired_tokens() -> None:
    """Remove expired outstanding and blacklisted refresh tokens (daily, Celery beat)."""
    call_command("flushexpiredtokens")
