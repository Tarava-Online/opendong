"""Message texts (plain text, Persian then English, no links). Each returns (subject, body)."""

VALID_FA = "این کد ۱۰ دقیقه اعتبار دارد."
VALID_EN = "It is valid for 10 minutes."
IGNORE_FA = "اگر شما درخواست نکرده‌اید، این پیام را نادیده بگیرید."
IGNORE_EN = "If you did not ask for this, ignore this message."


def verify_email_code(code: str) -> tuple[str, str]:
    return (
        "Open Dong: کد تأیید ایمیل / email verification code",
        f"کد تأیید ایمیل شما در Open Dong: {code}\n{VALID_FA}\n{IGNORE_FA}\n\n"
        f"Your Open Dong email verification code: {code}\n{VALID_EN}\n{IGNORE_EN}\n",
    )


def reset_code(code: str) -> tuple[str, str]:
    return (
        "Open Dong: کد بازیابی رمز / password reset code",
        f"کد بازیابی رمز عبور شما در Open Dong: {code}\n{VALID_FA}\n{IGNORE_FA}\n\n"
        f"Your Open Dong password reset code: {code}\n{VALID_EN}\n{IGNORE_EN}\n",
    )


def password_reset_notice() -> tuple[str, str]:
    return (
        "Open Dong: رمز عبور تغییر کرد / your password was reset",
        "رمز عبور حساب Open Dong شما با کد بازیابی تغییر کرد و همهٔ دستگاه‌های دیگر خارج شدند.\n"
        "اگر این کار از شما نبوده، فوراً با مدیر سرور تماس بگیرید.\n\n"
        "The password of your Open Dong account was reset with an emailed code and all other "
        "devices were signed out.\n"
        "If this was not you, contact the server operator right away.\n",
    )


def email_changed_notice() -> tuple[str, str]:
    return (
        "Open Dong: ایمیل حساب تغییر کرد / your account email was changed",
        "ایمیل حساب Open Dong شما تغییر کرد و دیگر کدهای بازیابی به این آدرس نمی‌آید.\n"
        "اگر این کار از شما نبوده، فوراً با مدیر سرور تماس بگیرید.\n\n"
        "The email of your Open Dong account was changed; reset codes will no longer be sent "
        "to this address.\n"
        "If this was not you, contact the server operator right away.\n",
    )
