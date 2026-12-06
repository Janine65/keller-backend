"""SMTP delivery for authentication messages."""

import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

from fastapi import HTTPException

logger = logging.getLogger(__name__)


def send_enrolment_code(recipient: str, code: str) -> None:
    host = os.environ.get("SMTP_HOST", "").strip()
    username = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", "").strip()
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
    except ValueError as exc:
        raise RuntimeError("SMTP_PORT must be a valid port") from exc
    if not all((host, username, password, sender)) or not 1 <= port <= 65535:
        raise RuntimeError("SMTP configuration is required for two-factor enrolment")
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = "Keller Organisator: Bestätigung der 2FA-Einrichtung"
    message.set_content(f"Dein Bestätigungscode lautet: {code}\nEr ist zehn Minuten gültig.")
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
                server.login(username, password)
                server.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=15) as server:
                server.ehlo()
                server.starttls(context=ssl.create_default_context())
                server.login(username, password)
                server.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        logger.error("Failed to deliver 2FA enrolment email (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Bestätigungsmail konnte nicht gesendet werden.") from exc
