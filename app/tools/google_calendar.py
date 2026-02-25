"""Google Calendar tool—list events via OAuth (client_secret) or Service Account."""

import logging
import os
from datetime import date, datetime, timedelta, timezone

from agents import function_tool

log = logging.getLogger(__name__)


def _get_calendar_service():
    """Build Google Calendar API service (OAuth or Service Account). Reads env at call time."""
    try:
        from googleapiclient.discovery import build
    except ImportError:
        raise RuntimeError(
            "Install: pip install google-api-python-client google-auth google-auth-oauthlib"
        )

    scopes = ["https://www.googleapis.com/auth/calendar"]
    client_path = (os.getenv("GOOGLE_CLIENT_SECRET_PATH") or "").strip()
    refresh_token = (os.getenv("GOOGLE_REFRESH_TOKEN") or "").strip()
    creds_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()

    # OAuth (client_secret + refresh token)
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
        return build("calendar", "v3", credentials=creds)

    # Service Account fallback
    if creds_path and os.path.isfile(creds_path):
        from google.oauth2 import service_account
        creds = service_account.Credentials.from_service_account_file(creds_path, scopes=scopes)
        return build("calendar", "v3", credentials=creds)

    raise RuntimeError(
        "Google Calendar not configured. For OAuth: set GOOGLE_CLIENT_SECRET_PATH (path to client_secret JSON) "
        "and GOOGLE_REFRESH_TOKEN (run scripts/google_calendar_auth.py once to get it)."
    )


def _is_configured():
    client_path = (os.getenv("GOOGLE_CLIENT_SECRET_PATH") or "").strip()
    refresh = (os.getenv("GOOGLE_REFRESH_TOKEN") or "").strip()
    sa_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    return (client_path and os.path.isfile(client_path) and refresh) or (sa_path and os.path.isfile(sa_path))


def _config_status() -> str:
    """Return a short message about what is missing (for the 'not configured' response)."""
    client_path = (os.getenv("GOOGLE_CLIENT_SECRET_PATH") or "").strip()
    refresh = (os.getenv("GOOGLE_REFRESH_TOKEN") or "").strip()
    sa_path = (os.getenv("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if sa_path and os.path.isfile(sa_path):
        return ""
    if not refresh:
        return " GOOGLE_REFRESH_TOKEN is not set (run scripts/google_calendar_auth.py once and add the token to .env)."
    if not client_path:
        return " GOOGLE_CLIENT_SECRET_PATH is not set in .env."
    if not os.path.isfile(client_path):
        return f" GOOGLE_CLIENT_SECRET_PATH file not found: {client_path}"
    return ""


@function_tool
def list_google_events(for_date: str | None = None) -> str:
    """List events from the user's Google Calendar for a date (YYYY-MM-DD). Defaults to today. Use when the user asks what's on their calendar or what meetings they have."""
    if not _is_configured():
        status = _config_status()
        return "Google Calendar is not configured." + status
    try:
        target = (for_date or date.today().isoformat()).strip()
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        time_min = f"{target}T00:00:00Z"
        time_max = f"{target}T23:59:59Z"
        events_result = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        events = events_result.get("items", [])
        if not events:
            return f"No events found for {target}."
        lines = []
        for e in events:
            start = e.get("start", {}) or {}
            dt_str = start.get("dateTime") or start.get("date") or "?"
            if "T" in dt_str:
                try:
                    dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                    time_str = dt.strftime("%H:%M")
                except Exception:
                    time_str = dt_str[:5] if len(dt_str) >= 5 else dt_str
            else:
                time_str = "all day"
            title = e.get("summary") or "(No title)"
            loc = e.get("location", "")
            event_id = e.get("id", "")
            line = f"{time_str} - {title}" + (f" @ {loc}" if loc else "")
            if event_id:
                line += f" [id: {event_id}]"
            lines.append(line)
        return f"Events for {target}:\n" + "\n".join(lines)
    except Exception as e:
        log.warning("list_google_events failed: %s", e)
        return f"Could not fetch Google Calendar: {e!s}"


def _normalize_datetime(s: str) -> tuple[str, bool]:
    """Return (datetime_string, is_all_day). For times without zone we keep local time (no Z) so caller can use GOOGLE_CALENDAR_TIMEZONE."""
    s = s.strip()
    if "T" not in s:
        return s, True  # date only = all-day
    # Already has timezone (Z or +offset or -offset)
    if s.endswith("Z") or "+" in s or (s.count("-") >= 2 and ":" in s and s.rindex("-") > 10):
        return s, False
    return s, False


def _local_to_utc_rfc3339(local_iso: str, tz_name: str) -> str:
    """Convert local time (e.g. 11:30 in Asia/Manila) to UTC (03:30Z). API stores UTC and displays in timeZone."""
    tz_name = (tz_name or "UTC").strip()
    zone = None
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(tz_name)
    except Exception:
        # Fallback: common offsets so 11:30 local becomes correct UTC (e.g. Manila +8 -> subtract 8h)
        offsets = {"Asia/Manila": 8, "Asia/Singapore": 8, "America/New_York": -5, "America/Los_Angeles": -8, "UTC": 0}
        offset_h = offsets.get(tz_name)
        if offset_h is None:
            return local_iso
        try:
            s = local_iso.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(s)
            if dt.tzinfo:
                dt = dt.replace(tzinfo=None)
            utc_dt = dt - timedelta(hours=offset_h)
            return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            return local_iso
    try:
        s = local_iso.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=zone)
        utc_dt = dt.astimezone(timezone.utc)
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return local_iso


def check_calendar_available(start_iso: str, end_iso: str) -> tuple[bool, str]:
    """
    Check if the user's calendar is free for the given time range (start_iso, end_iso in local time,
    e.g. 2025-02-12T14:00:00). Uses GOOGLE_CALENDAR_ID and GOOGLE_CALENDAR_TIMEZONE.
    Returns (True, "") if free, (False, message) if busy or on error.
    """
    if not _is_configured():
        return False, "Google Calendar is not configured." + _config_status()
    try:
        from zoneinfo import ZoneInfo
    except ImportError:
        return False, "zoneinfo required (Python 3.9+)."
    tz_name = (os.getenv("GOOGLE_CALENDAR_TIMEZONE") or "UTC").strip()
    try:
        zone = ZoneInfo(tz_name)
    except Exception as e:
        return False, f"Invalid timezone {tz_name}: {e}"
    try:
        start_dt = datetime.fromisoformat(start_iso.strip().replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end_iso.strip().replace("Z", "+00:00"))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=zone)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=zone)
        time_min = start_dt.isoformat()
        time_max = end_dt.isoformat()
    except Exception as e:
        return False, f"Invalid start/end time: {e}"
    try:
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        events_result = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
            )
            .execute()
        )
        events = events_result.get("items", [])
        if not events:
            return True, ""
        names = [e.get("summary") or "(no title)" for e in events[:3]]
        return False, f"Calendar busy in that slot: {', '.join(names)}"
    except Exception as e:
        log.warning("check_calendar_available failed: %s", e)
        return False, f"Could not check calendar: {e!s}"


@function_tool
def add_google_event(
    summary: str,
    start: str,
    end: str,
    description: str | None = None,
    location: str | None = None,
    attendees: list[str] | None = None,
) -> str:
    """Add an event to the user's Google Calendar. Use ONLY when the user explicitly says 'schedule', 'add to calendar', 'block time', or 'create a meeting'. Do NOT use if they said 'create a message' or 'create me a message'—that means they want an email composed, not a calendar event.
    Args:
        summary: Event title.
        start: Start time (e.g. 2025-02-12T14:00:00 or 2025-02-12 for all-day).
        end: End time (same format as start).
        description: Optional event description.
        location: Optional event location.
        attendees: Optional list of attendee email addresses (e.g. ["guest@example.com"]).
    """
    if not _is_configured():
        status = _config_status()
        return "Google Calendar is not configured." + status
    try:
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        start_norm, start_all = _normalize_datetime(start)
        end_norm, end_all = _normalize_datetime(end)
        if start_all and end_all:
            # All-day: end is exclusive, so same-day event needs end = next day
            if end_norm <= start_norm:
                d = datetime.strptime(start_norm, "%Y-%m-%d").date()
                end_norm = (d + timedelta(days=1)).isoformat()
            body = {"summary": summary, "start": {"date": start_norm}, "end": {"date": end_norm}}
        else:
            tz = (os.getenv("GOOGLE_CALENDAR_TIMEZONE") or "UTC").strip()
            # Convert local time to UTC so 11:30 AM Manila becomes 03:30 UTC; API shows 11:30 in timeZone
            start_utc = _local_to_utc_rfc3339(start_norm, tz)
            end_utc = _local_to_utc_rfc3339(end_norm, tz)
            body = {
                "summary": summary,
                "start": {"dateTime": start_utc, "timeZone": tz},
                "end": {"dateTime": end_utc, "timeZone": tz},
            }
        if description:
            body["description"] = description
        if location:
            body["location"] = location
        if attendees:
            body["attendees"] = [{"email": e.strip()} for e in attendees if e and e.strip()]
        event = service.events().insert(calendarId=calendar_id, body=body).execute()
        eid = event.get("id", "")
        return f"Added event '{summary}' ({start} – {end})." + (f" Event ID: {eid}" if eid else "")
    except Exception as e:
        log.warning("add_google_event failed: %s", e)
        return f"Could not add event: {e!s}"


@function_tool
def update_google_event(
    event_id: str,
    start: str | None = None,
    end: str | None = None,
    summary: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> str:
    """Update an existing event. Use when the user wants to CHANGE an event (e.g. change duration from 30 mins to 2 hours, change time, or rename).
    Get the event ID from list_google_events (shown as [id: ...]). Only provide the fields to change."""
    if not _is_configured():
        status = _config_status()
        return "Google Calendar is not configured." + status
    try:
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        body = {}
        tz = (os.getenv("GOOGLE_CALENDAR_TIMEZONE") or "UTC").strip()
        start_norm, start_all = None, False
        if start is not None:
            start_norm, start_all = _normalize_datetime(start)
            body["start"] = {"date": start_norm} if start_all else {"dateTime": start_norm, "timeZone": tz}
        if end is not None:
            end_norm, end_all = _normalize_datetime(end)
            if start_norm and start_all and end_all and end_norm <= start_norm:
                d = datetime.strptime(start_norm, "%Y-%m-%d").date()
                end_norm = (d + timedelta(days=1)).isoformat()
            body["end"] = {"date": end_norm} if end_all else {"dateTime": end_norm, "timeZone": tz}
        if summary is not None:
            body["summary"] = summary
        if description is not None:
            body["description"] = description
        if location is not None:
            body["location"] = location
        if not body:
            return "No fields to update. Provide start, end, summary, description, or location."
        service.events().patch(calendarId=calendar_id, eventId=event_id, body=body).execute()
        return f"Updated event {event_id}."
    except Exception as e:
        log.warning("update_google_event failed: %s", e)
        return f"Could not update event: {e!s}"


@function_tool
def delete_google_event(event_id: str) -> str:
    """Delete an event from the user's Google Calendar by event ID. Use when the user wants to remove or cancel a calendar event.
    Get the event ID from list_google_events (shown as [id: ...] after each event)."""
    if not _is_configured():
        status = _config_status()
        return "Google Calendar is not configured." + status
    try:
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        service.events().delete(calendarId=calendar_id, eventId=event_id).execute()
        return f"Deleted event {event_id}."
    except Exception as e:
        log.warning("delete_google_event failed: %s", e)
        return f"Could not delete event: {e!s}"


@function_tool
def delete_all_google_events(for_date: str | None = None) -> str:
    """Remove all scheduled events for a date in one go. Use when the user says 'remove all meetings', 'clear my schedule', 'cancel all for tomorrow', etc. for_date: YYYY-MM-DD, or omit for today."""
    if not _is_configured():
        status = _config_status()
        return "Google Calendar is not configured." + status
    try:
        target = (for_date or date.today().isoformat()).strip()
        service = _get_calendar_service()
        calendar_id = (os.getenv("GOOGLE_CALENDAR_ID") or "primary").strip()
        time_min = f"{target}T00:00:00Z"
        time_max = f"{target}T23:59:59Z"
        events_result = (
            service.events()
            .list(
                calendarId=calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                singleEvents=True,
            )
            .execute()
        )
        events = events_result.get("items", []) or []
        if not events:
            return f"No events to remove for {target}."
        deleted = 0
        for e in events:
            eid = e.get("id")
            if not eid:
                continue
            try:
                service.events().delete(calendarId=calendar_id, eventId=eid).execute()
                deleted += 1
            except Exception as err:
                log.warning("delete_all: failed to delete %s: %s", eid, err)
        return f"Removed {deleted} event(s) for {target}."
    except Exception as e:
        log.warning("delete_all_google_events failed: %s", e)
        return f"Could not remove events: {e!s}"
