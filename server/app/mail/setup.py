"""Choose the mail backend from settings; fail fast without echoing values."""

import logging

from email_validator import EmailNotValidError, validate_email

from app.mail import Mailer
from app.mail.backends import ConsoleMailer, SmtpMailer
from app.settings import Settings

logger = logging.getLogger("opendong.mail")


class MailConfigError(RuntimeError):
    """A mail setting is missing or invalid. Never carries the value."""


def build_mailer(settings: Settings) -> Mailer:
    backend = (settings.mail_backend or "").strip().lower()
    if not backend:
        raise MailConfigError("OPENDONG_MAIL_BACKEND is required (smtp or console)")
    if backend == "console":
        if not settings.debug:
            raise MailConfigError(
                "OPENDONG_MAIL_BACKEND=console is for development only and needs "
                "OPENDONG_DEBUG=true; use smtp in production"
            )
        logger.warning(
            "mail backend is 'console': reset and verification codes are PRINTED to standard "
            "output. Development only; never use it in production."
        )
        return ConsoleMailer()
    if backend != "smtp":
        raise MailConfigError("OPENDONG_MAIL_BACKEND must be 'smtp' or 'console'")
    if not (settings.smtp_host or "").strip():
        raise MailConfigError("OPENDONG_SMTP_HOST is required when the mail backend is smtp")
    sender = (settings.mail_from or "").strip()
    if not sender:
        raise MailConfigError("OPENDONG_MAIL_FROM is required when the mail backend is smtp")
    try:
        validate_email(sender, check_deliverability=False)
    except EmailNotValidError:
        raise MailConfigError("OPENDONG_MAIL_FROM is not a valid email address") from None
    tls = settings.smtp_tls.strip().lower()
    if tls not in ("starttls", "tls"):
        raise MailConfigError("OPENDONG_SMTP_TLS must be 'starttls' or 'tls'")
    password = settings.smtp_password.get_secret_value() if settings.smtp_password else None
    return SmtpMailer(
        host=(settings.smtp_host or "").strip(),
        port=settings.smtp_port,
        mail_from=sender,
        username=(settings.smtp_username or "").strip() or None,
        password=password,
        tls=tls,
    )
