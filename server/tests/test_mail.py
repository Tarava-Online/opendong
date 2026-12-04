"""Mail backends and templates. smtplib is replaced by a recorder: no connection is opened."""

import re

import pytest

from app.mail import send_quietly, templates
from app.mail.backends import ConsoleMailer, SmtpMailer
from app.mail.layout import LOGO_CID


class RecordingSmtp:
    instances: list["RecordingSmtp"] = []

    def __init__(self, host: str, port: int, timeout: int, context=None) -> None:
        self.args = (host, port, timeout)
        self.context = context
        self.calls: list[str] = []
        self.message = None
        RecordingSmtp.instances.append(self)

    def __enter__(self) -> "RecordingSmtp":
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append("quit")

    def starttls(self, context=None) -> None:
        self.calls.append("starttls")

    def login(self, user: str, password: str) -> None:
        self.calls.append(f"login:{user}")

    def send_message(self, message) -> None:
        self.calls.append("send")
        self.message = message


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> type[RecordingSmtp]:
    RecordingSmtp.instances = []
    monkeypatch.setattr("app.mail.backends.smtplib.SMTP", RecordingSmtp)
    monkeypatch.setattr("app.mail.backends.smtplib.SMTP_SSL", RecordingSmtp)
    return RecordingSmtp


async def test_smtp_starttls_with_login_and_ten_second_timeout(smtp) -> None:
    mailer = SmtpMailer(
        host="smtp.example.org",
        port=587,
        mail_from="noreply@example.org",
        username="user",
        password="pw",
    )
    await mailer.send("ali@example.org", "Subject فارسی", "body")
    (client,) = smtp.instances
    assert client.args == ("smtp.example.org", 587, 10)
    assert client.calls == ["starttls", "login:user", "send", "quit"]
    assert client.message["To"] == "ali@example.org"
    assert client.message["From"] == "noreply@example.org"


async def test_smtp_implicit_tls_without_username_does_not_login(smtp) -> None:
    mailer = SmtpMailer(
        host="smtp.example.org", port=465, mail_from="noreply@example.org", tls="tls"
    )
    await mailer.send("ali@example.org", "s", "b")
    (client,) = smtp.instances
    assert client.calls == ["send", "quit"]  # no STARTTLS (already TLS) and no login


async def test_send_quietly_logs_without_address_or_content(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken:
        async def send(self, to: str, subject: str, body: str, html: str | None = None) -> None:
            raise OSError(f"cannot reach {to}: {body}")

    await send_quietly(Broken(), "secret@example.org", "subject", "code 123456")
    assert "mail send failed (OSError)" in caplog.text
    assert "secret@example.org" not in caplog.text and "123456" not in caplog.text


async def test_console_mailer_prints_the_message(capsys: pytest.CaptureFixture[str]) -> None:
    await ConsoleMailer().send("ali@example.org", "Hello", "the body 123456")
    out = capsys.readouterr().out
    assert "ali@example.org" in out and "the body 123456" in out


@pytest.mark.parametrize(
    "build",
    [
        lambda: templates.verify_email_code("123456"),
        lambda: templates.reset_code("123456"),
    ],
)
def test_code_templates_are_bilingual_short_and_linkless(build) -> None:
    subject, body, _ = build()
    assert "123456" in body and body.count("123456") == 2  # Persian part, then English part
    assert "10 minutes" in body and "ignore" in body.lower()
    assert any("؀" <= ch <= "ۿ" for ch in body)  # Persian text present
    assert "http" not in (subject + body).lower() and "://" not in body
    assert len(body.splitlines()) <= 8


@pytest.mark.parametrize("build", [templates.password_reset_notice, templates.email_changed_notice])
def test_notice_templates_carry_no_code_and_no_links(build) -> None:
    subject, body, _ = build()
    assert "http" not in (subject + body).lower()
    assert not any(part.isdigit() and len(part) == 6 for part in body.split())


ALL_TEMPLATES = [
    lambda: templates.verify_email_code("123456"),
    lambda: templates.reset_code("123456"),
    templates.password_reset_notice,
    templates.email_changed_notice,
]


@pytest.mark.parametrize("build", ALL_TEMPLATES)
def test_html_has_no_links_and_loads_nothing_from_outside(build) -> None:
    _, _, html = build()
    lowered = html.lower()
    for banned in ("http", "://", "<a ", "<link", "<script", "url(", "@import", "<form"):
        assert banned not in lowered, banned
    assert re.findall(r'src="([^"]*)"', html) == [f"cid:{LOGO_CID}"]
    assert 'dir="rtl"' in html and 'dir="ltr"' in html


@pytest.mark.parametrize("build", [ALL_TEMPLATES[0], ALL_TEMPLATES[1]])
def test_html_shows_the_code_once(build) -> None:
    _, _, html = build()
    assert html.count("123456") == 1


async def test_smtp_sends_text_first_then_html_with_the_inline_logo(smtp) -> None:
    mailer = SmtpMailer(host="smtp.example.org", port=587, mail_from="noreply@example.org")
    subject, body, html = templates.reset_code("123456")
    await mailer.send("ali@example.org", subject, body, html)
    message = smtp.instances[0].message
    assert message.get_content_type() == "multipart/alternative"
    text_part, related = message.get_payload()
    assert text_part.get_content_type() == "text/plain"
    assert text_part.get_content() == body
    assert related.get_content_type() == "multipart/related"
    html_part, logo = related.get_payload()
    assert html_part.get_content_type() == "text/html"
    assert logo.get_content_type() == "image/png"
    assert logo["Content-ID"] == f"<{LOGO_CID}>"
    assert logo.get_content().startswith(b"\x89PNG")
    assert len(message.as_bytes()) < 60_000


async def test_smtp_without_html_stays_plain_text(smtp) -> None:
    mailer = SmtpMailer(host="smtp.example.org", port=587, mail_from="noreply@example.org")
    await mailer.send("ali@example.org", "s", "b")
    assert smtp.instances[0].message.get_content_type() == "text/plain"
