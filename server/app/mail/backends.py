"""SMTP (stdlib smtplib in a worker thread) and console mail backends."""

import smtplib
import ssl
import sys
from email.message import EmailMessage

from starlette.concurrency import run_in_threadpool

SMTP_TIMEOUT_SECONDS = 10


class SmtpMailer:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        mail_from: str,
        username: str | None = None,
        password: str | None = None,
        tls: str = "starttls",
    ) -> None:
        self.host = host
        self.port = port
        self.mail_from = mail_from
        self.username = username
        self.password = password
        self.tls = tls  # "starttls" or "tls" (implicit); plain text is not offered

    async def send(self, to: str, subject: str, body: str) -> None:
        await run_in_threadpool(self._send, to, subject, body)

    def _send(self, to: str, subject: str, body: str) -> None:
        message = EmailMessage()
        message["From"] = self.mail_from
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        context = ssl.create_default_context()
        if self.tls == "tls":
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS, context=context
            )
        else:
            client = smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_SECONDS)
        with client:
            if self.tls != "tls":
                client.starttls(context=context)
            if self.username:
                client.login(self.username, self.password or "")
            client.send_message(message)


class ConsoleMailer:
    """Development only: prints the message (including any code) to standard output."""

    async def send(self, to: str, subject: str, body: str) -> None:
        sys.stdout.write(f"--- mail to {to} ---\nSubject: {subject}\n\n{body}\n--- end ---\n")
        sys.stdout.flush()
