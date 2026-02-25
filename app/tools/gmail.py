"""Gmail tools—list messages, get message, add label (read + modify)."""

import base64
import logging
import os
from email.utils import parseaddr

from agents import function_tool

log = logging.getLogger(__name__)

# Scopes needed: read messages, add/change labels
GMAIL_READ_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
]


def _get_gmail_service():
    """Build Gmail API service with read + modify scopes."""
    try:
        from googleapiclient.discovery import build
    except ImportError:
        raise RuntimeError(
            "Install: pip install google-api-python-client google-auth google-auth-oauthlib"
        )

    client_path = (os.getenv("GOOGLE_CLIENT_SECRET_PATH") or "").strip()
    refresh_token = (os.getenv("GOOGLE_REFRESH_TOKEN") or "").strip()
    creds_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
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
            scopes=GMAIL_READ_SCOPES,
        )
        creds.refresh(Request())
        return build("gmail", "v1", credentials=creds)

    if creds_path and os.path.isfile(creds_path):
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(
            creds_path, scopes=GMAIL_READ_SCOPES
        )
        return build("gmail", "v1", credentials=creds)

    raise RuntimeError(
        "Gmail not configured. Set GOOGLE_CLIENT_SECRET_PATH and GOOGLE_REFRESH_TOKEN, "
        "and run scripts/google_calendar_auth.py with gmail.readonly and gmail.modify scopes."
    )


def _is_configured():
    client_path = (os.getenv("GOOGLE_CLIENT_SECRET_PATH") or "").strip()
    refresh = (os.getenv("GOOGLE_REFRESH_TOKEN") or "").strip()
    sa_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    return (client_path and os.path.isfile(client_path) and refresh) or (
        sa_path and os.path.isfile(sa_path)
    )


def _decode_body(payload: dict) -> str:
    """Extract plain-text body from Gmail message payload."""
    if "body" in payload and payload.get("body", {}).get("data"):
        data = payload["body"]["data"]
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    for part in payload.get("parts", []):
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            data = part["body"]["data"]
            return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    return ""


def _get_header(msg: dict, name: str) -> str:
    headers = msg.get("payload", {}).get("headers", [])
    for h in headers:
        if h.get("name", "").lower() == name.lower():
            return (h.get("value") or "").strip()
    return ""


@function_tool
def list_gmail_messages(query: str, max_results: int = 20) -> str:
    """List Gmail message IDs matching a search query. Use for finding emails by keyword or sender.
    Args:
        query: Gmail search query (e.g. 'in:inbox meeting', 'from:someone@example.com', 'subject:interview').
        max_results: Maximum number of message IDs to return (default 20).
    Returns:
        Comma-separated message IDs, or an error message."""
    if not _is_configured():
        return "Gmail is not configured. Run scripts/google_calendar_auth.py with gmail.readonly and gmail.modify scopes."
    try:
        service = _get_gmail_service()
        result = (
            service.users()
            .messages()
            .list(userId="me", q=query, maxResults=max_results)
            .execute()
        )
        messages = result.get("messages", [])
        if not messages:
            return "No messages found."
        ids = [m["id"] for m in messages]
        return ",".join(ids)
    except Exception as e:
        log.warning("list_gmail_messages failed: %s", e)
        return f"Could not list Gmail messages: {e!s}"


def get_gmail_message(msg_id: str) -> dict | None:
    """
    Get a single Gmail message by ID. Returns dict with keys: id, subject, from_email, from_name, date, body.
    Use list_gmail_messages first to get message IDs. Not a tool—used by workflow.
    """
    if not _is_configured():
        return None
    try:
        service = _get_gmail_service()
        msg = (
            service.users()
            .messages()
            .get(userId="me", id=msg_id, format="full")
            .execute()
        )
        payload = msg.get("payload", {})
        from_header = _get_header(msg, "From")
        from_name, from_email = parseaddr(from_header)
        if not from_email and from_header:
            from_email = from_header
        return {
            "id": msg_id,
            "subject": _get_header(msg, "Subject"),
            "from_email": from_email or "",
            "from_name": from_name or from_email or "Unknown",
            "date": _get_header(msg, "Date"),
            "body": _decode_body(payload),
        }
    except Exception as e:
        log.warning("get_gmail_message failed for %s: %s", msg_id, e)
        return None


@function_tool
def add_gmail_label(msg_id: str, label_name: str) -> str:
    """Add a label to a Gmail message (e.g. 'Meeting', 'Pending'). The label must already exist in Gmail (Settings -> Labels).
    Args:
        msg_id: Gmail message ID.
        label_name: Label to add (e.g. 'Meeting', 'Pending'). For custom labels, ensure the label exists in Gmail settings.
    """
    if not _is_configured():
        return "Gmail is not configured. Run scripts/google_calendar_auth.py with gmail.modify scope."
    try:
        service = _get_gmail_service()
        labels_result = service.users().labels().list(userId="me").execute()
        labels = {lb["name"].upper(): lb["id"] for lb in labels_result.get("labels", [])}
        label_id = labels.get(label_name.upper())
        if not label_id:
            # Try exact match
            for lb in labels_result.get("labels", []):
                if lb["name"] == label_name:
                    label_id = lb["id"]
                    break
        if not label_id:
            return f"Label '{label_name}' not found. Create it in Gmail (Settings -> Labels) or use an existing label."
        service.users().messages().modify(
            userId="me", id=msg_id, body={"addLabelIds": [label_id]}
        ).execute()
        return f"Added label '{label_name}' to message {msg_id}."
    except Exception as e:
        log.warning("add_gmail_label failed: %s", e)
        return f"Could not add label: {e!s}"
