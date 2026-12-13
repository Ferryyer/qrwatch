"""SMTP email notifier."""

from __future__ import annotations

import logging
import smtplib
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any

from qrwatch.config import validate_wait
from qrwatch.events import QREvent
from qrwatch.notifiers.base import NotificationResult

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailNotifier:
    provider_name: str
    smtp_host: str
    smtp_port: int
    smtp_username: str
    smtp_password: str = field(repr=False)
    notify_to: str
    notify_from: str | None = None
    smtp_use_ssl: bool = True
    smtp_timeout_seconds: float = 10.0
    smtp_ssl_factory: Callable[..., Any] = field(
        default=smtplib.SMTP_SSL,
        repr=False,
        compare=False,
    )
    smtp_factory: Callable[..., Any] = field(
        default=smtplib.SMTP,
        repr=False,
        compare=False,
    )

    def __post_init__(self) -> None:
        validate_wait(self.smtp_timeout_seconds, name="SMTP timeout")

    def notify(self, event: QREvent) -> NotificationResult:
        try:
            message = self._build_message(event)
            factory = self.smtp_ssl_factory if self.smtp_use_ssl else self.smtp_factory
            with factory(
                self.smtp_host,
                self.smtp_port,
                timeout=self.smtp_timeout_seconds,
            ) as smtp:
                if not self.smtp_use_ssl:
                    smtp.starttls()
                smtp.login(self.smtp_username, self.smtp_password)
                refused = smtp.send_message(message)
        except Exception as exc:  # noqa: BLE001 - never expose message or server text
            kind = type(exc)
            error = (
                kind.__name__
                if kind.__module__ in {"builtins", "smtplib", "email.errors"}
                else "ProviderError"
            )
            return self._failure(event, error)

        # send_message can return normally after accepting only some recipients.
        # Do not log the mapping or retry recipients who may already have mail.
        if refused:
            return self._failure(event, "RecipientsRefused")

        LOGGER.info(
            "email notification accepted provider=%s payload_hash=%s payload_length=%s",
            self.provider_name,
            event.payload_hash,
            len(event.payload),
        )
        return NotificationResult(
            provider_name=self.provider_name,
            sent=True,
            dry_run=False,
            payload_hash=event.payload_hash,
            payload_length=len(event.payload),
        )

    def _failure(self, event: QREvent, error: str) -> NotificationResult:
        LOGGER.warning(
            "email notification incomplete provider=%s payload_hash=%s error_type=%s",
            self.provider_name,
            event.payload_hash,
            error,
        )
        return NotificationResult(
            provider_name=self.provider_name,
            sent=False,
            dry_run=False,
            payload_hash=event.payload_hash,
            payload_length=len(event.payload),
            error=error,
        )

    def notify_dry_run(self) -> NotificationResult:
        return NotificationResult(
            provider_name=self.provider_name,
            sent=False,
            dry_run=True,
        )

    def _build_message(self, event: QREvent) -> EmailMessage:
        message = EmailMessage()
        message["Subject"] = "QR Watch detected a QR code"
        message["From"] = self.notify_from or self.smtp_username
        message["To"] = self.notify_to
        message.set_content(
            "\n".join(
                (
                    "QR Watch detected a QR code.",
                    "",
                    f"Detected at: {event.detected_at.isoformat()}",
                    f"Source: {event.source}",
                    f"Payload hash: {event.payload_hash}",
                    "",
                    "Payload:",
                    event.payload,
                )
            )
        )
        return message
