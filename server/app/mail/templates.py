"""Message texts (Persian then English, no links). Each returns (subject, text, html)."""

from app.mail.layout import BRAND, Section, render

VALID_FA = "این کد ۱۰ دقیقه اعتبار دارد."
VALID_EN = "It is valid for 10 minutes."
IGNORE_FA = "اگر شما درخواست نکرده‌اید، این پیام را نادیده بگیرید."
IGNORE_EN = "If you did not ask for this, ignore this message."
NOT_YOU_FA = "اگر این کار از شما نبوده، فوراً با مدیر سرور تماس بگیرید."
NOT_YOU_EN = "If this was not you, contact the server operator right away."


def _code_mail(
    subject: str, fa: tuple[str, str], en: tuple[str, str], code: str
) -> tuple[str, str, str]:
    """``fa`` and ``en`` are (title, the sentence that introduces the code)."""
    text = f"{fa[1]} {code}\n{VALID_FA}\n{IGNORE_FA}\n\n{en[1]} {code}\n{VALID_EN}\n{IGNORE_EN}\n"
    html = render(
        Section(fa[0], [fa[1]], notes=[VALID_FA, IGNORE_FA]),
        Section(en[0], [], notes=[VALID_EN, IGNORE_EN]),
        code=code,
    )
    return subject, text, html


def verify_email_code(code: str) -> tuple[str, str, str]:
    return _code_mail(
        f"{BRAND}: کد تأیید ایمیل / email verification code",
        ("کد تأیید ایمیل", f"کد تأیید ایمیل شما در {BRAND}:"),
        ("Email verification code", f"Your {BRAND} email verification code:"),
        code,
    )


def reset_code(code: str) -> tuple[str, str, str]:
    return _code_mail(
        f"{BRAND}: کد بازیابی رمز / password reset code",
        ("کد بازیابی رمز", f"کد بازیابی رمز عبور شما در {BRAND}:"),
        ("Password reset code", f"Your {BRAND} password reset code:"),
        code,
    )


def _notice(subject: str, fa: Section, en: Section) -> tuple[str, str, str]:
    text = "\n".join([*fa.lines, str(fa.warning), "", *en.lines, str(en.warning), ""])
    return subject, text, render(fa, en)


def password_reset_notice() -> tuple[str, str, str]:
    return _notice(
        f"{BRAND}: رمز عبور تغییر کرد / your password was reset",
        Section(
            "رمز عبور تغییر کرد",
            [f"رمز عبور حساب {BRAND} شما با کد بازیابی تغییر کرد و همهٔ دستگاه‌های دیگر خارج شدند."],
            warning=NOT_YOU_FA,
        ),
        Section(
            "Your password was reset",
            [
                f"The password of your {BRAND} account was reset with an emailed code and all "
                "other devices were signed out."
            ],
            warning=NOT_YOU_EN,
        ),
    )


def email_changed_notice() -> tuple[str, str, str]:
    return _notice(
        f"{BRAND}: ایمیل حساب تغییر کرد / your account email was changed",
        Section(
            "ایمیل حساب تغییر کرد",
            [f"ایمیل حساب {BRAND} شما تغییر کرد و دیگر کدهای بازیابی به این آدرس نمی‌آید."],
            warning=NOT_YOU_FA,
        ),
        Section(
            "Your account email was changed",
            [
                f"The email of your {BRAND} account was changed; reset codes will no longer be "
                "sent to this address."
            ],
            warning=NOT_YOU_EN,
        ),
    )
