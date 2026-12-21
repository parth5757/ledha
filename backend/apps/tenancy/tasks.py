from celery import shared_task
from django.core.mail import send_mail
from django.utils import translation
from django.utils.translation import gettext as _

from .models import Invite, InviteStatus


@shared_task
def send_invite_email(invite_id: str) -> bool:
    from .services import invite_link, invite_token

    invite = (
        Invite.objects.select_related("business", "created_by")
        .filter(pk=invite_id, status=InviteStatus.PENDING)
        .exclude(email="")
        .first()
    )
    if invite is None:
        return False
    inviter = invite.created_by
    with translation.override(getattr(inviter, "language", None) or "en"):
        subject = _("%(business)s invited you to Ledha") % {"business": invite.business.name}
        body = _(
            "Hello,\n\n"
            "%(inviter)s invited you to join %(business)s on Ledha as %(role)s.\n\n"
            "Open this link to join:\n%(link)s\n\n"
            "The link works once and expires on %(expires)s (UTC)."
        ) % {
            "inviter": str(inviter) if inviter else invite.business.name,
            "business": invite.business.name,
            "role": invite.get_role_display(),
            "link": invite_link(invite_token(invite)),
            "expires": invite.expires_at.strftime("%d-%m-%Y %H:%M"),
        }
    send_mail(subject, body, None, [invite.email])
    return True
