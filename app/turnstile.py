"""Server-side verification of the login Turnstile widget."""

import logging
import os

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)
SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        logger.error("Missing Turnstile configuration: %s", name)
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.")
    return value


def site_key() -> str:
    _required("CLOUDFLARE_LOGIN_SECRET")
    _required("CLOUDFLARE_LOGIN_HOSTNAME")
    return _required("CLOUDFLARE_LOGIN_SITEKEY")


def verify(token: str) -> None:
    secret = _required("CLOUDFLARE_LOGIN_SECRET")
    hostname = _required("CLOUDFLARE_LOGIN_HOSTNAME").lower()
    try:
        response = httpx.post(SITEVERIFY_URL, data={"secret": secret, "response": token}, timeout=10)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.error("Turnstile verification request failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.") from exc
    try:
        result = response.json()
    except ValueError as exc:
        logger.error("Turnstile returned invalid JSON")
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.") from exc
    if not isinstance(result, dict) or type(result.get("success")) is not bool:
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.")
    errors = result.get("error-codes", [])
    if not isinstance(errors, list) or not all(isinstance(code, str) for code in errors):
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.")
    if {"missing-input-secret", "invalid-input-secret", "internal-error"} & set(errors):
        logger.error("Turnstile service or secret configuration error")
        raise HTTPException(status_code=503, detail="Sicherheitsprüfung vorübergehend nicht verfügbar.")
    if result["success"] is not True or result.get("action") != "login" or result.get("hostname") != hostname:
        raise HTTPException(status_code=400, detail="Sicherheitsprüfung fehlgeschlagen. Bitte erneut versuchen.")
