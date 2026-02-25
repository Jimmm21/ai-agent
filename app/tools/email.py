"""Email tool—send via Gmail API (OAuth) when configured."""

import base64
import logging
import os
from email.mime.text import MIMEText

from agents import function_tool

log = logging.getLogger(__name__)

GOOGLE_CLIENT_SECRET_PATH = os.getenv("GOOGLE_CLIENT_SECRET_PATH", "")
GOOGLE_REFRESH_TOKEN = os.getenv("GOOGLE_REFRESH_TOKEN", "")
GOOGLE_APPLICATION_CREDENTIALS = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "")


def _get_gmail_service():
    """Build Gmail API service (OAuth or Service Account)."""
    try:
        from googleapiclient.discovery import build
    except ImportError:
        raise RuntimeError(
            "Install: pip install google-api-python-client google-auth google-auth-oauthlib"
        )

    scopes = ["https://www.googleapis.com/auth/gmail.send"]

    client_path = GOOGLE_CLIENT_SECRET_PATH.strip()
    refresh_token = GOOGLE_REFRESH_TOKEN.strip()
    if client_path and os.path.isfile(client_path) and refresh_token:
        import json
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        with open(client_path) as f:
            secret = json.load(f)
        client_config = secret.get("installed") or secret.get("web") or {}
        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_config.get("client_id"),
            client_secret=client_config.get("client_secret"),
            scopes=scopes,
        )
        creds.refresh(Request())
        return build("gmail", "v1", credentials=creds)

    creds_path = GOOGLE_APPLICATION_CREDENTIALS.strip()
    if creds_path and os.path.isfile(creds_path):
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(creds_path, scopes=scopes)
        return build("gmail", "v1", credentials=creds)

    raise RuntimeError(
        "Gmail not configured. Set GOOGLE_CLIENT_SECRET_PATH and GOOGLE_REFRESH_TOKEN "
        "(run scripts/google_calendar_auth.py with Gmail scope and add token to .env)."
    )


def _is_gmail_configured():
    client_path = GOOGLE_CLIENT_SECRET_PATH.strip()
    refresh = GOOGLE_REFRESH_TOKEN.strip()
    sa_path = GOOGLE_APPLICATION_CREDENTIALS.strip()
    return (client_path and os.path.isfile(client_path) and refresh) or (sa_path and os.path.isfile(sa_path))


@function_tool
def send_email(to: str, subject: str, body: str) -> str:
    """Send an email via Gmail. Only call this when the user explicitly confirms they want to send (e.g. after showing a draft and they say yes), OR when they directly say 'send an email to X'. Do NOT call for 'create/compose/write' requests—show the draft first and ask permission.
    Args:
        to: Recipient email address.
        subject: Email subject line.
        body: Email body (plain text).
    """
    if not _is_gmail_configured():
        return (
            "Gmail is not configured. Enable Gmail API in Google Cloud Console, "
            "then run: python scripts/google_calendar_auth.py (it now requests Gmail scope too). "
            "Add the new refresh token to .env."
        )
    try:
        service = _get_gmail_service()
        message = MIMEText(body)
        message["to"] = to
        message["subject"] = subject
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        service.users().messages().send(userId="me", body={"raw": raw}).execute()
        return f"Email sent to {to} with subject '{subject}'."
    except Exception as e:
        log.exception("send_email failed")
        err = str(e)
        if "403" in err or "insufficient" in err.lower() or "Access Not Configured" in err:
            return (
                f"Gmail API error: {err}. "
                "Re-run: python scripts/google_calendar_auth.py to get a new token with Gmail scope, then update GOOGLE_REFRESH_TOKEN in .env."
            )
        if "401" in err or "invalid_grant" in err.lower() or "invalid" in err.lower():
            return (
                f"Gmail auth error: {err}. "
                "Your token may be expired or missing gmail.send scope. Re-run: python scripts/google_calendar_auth.py and update .env."
            )
        return f"Failed to send email: {err}"
