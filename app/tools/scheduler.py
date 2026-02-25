"""Create events on the scheduler website (localhost:5174).

Flow: event type (one-on-one, Group, one-off-meeting, meeting poll) → then fields.
This module implements one-on-one: event name, duration (minutes), location.
"""

import json
import logging
import os
import re
import socket
import urllib.error
import urllib.request

from agents import function_tool

log = logging.getLogger(__name__)

# Scheduler at localhost:5174. In Docker the container reaches the host via its IP.
SCHEDULER_BASE = os.getenv("SCHEDULER_API_URL", "http://localhost:5174")
# API key for scheduler (set SCHEDULER_API_KEY in .env)
SCHEDULER_API_KEY = os.getenv("SCHEDULER_API_KEY", "sk_9a240c2f06c49577a6114f1b67aa54ddc4581bb98325712decbf1e8702ff2fa9 2026-02-12T17:53:34.453583")


def _scheduler_url(path: str) -> str:
    """Build the scheduler URL, resolving host.docker.internal to an IP
    so the Host header trick works with Vite's allowedHosts."""
    base = SCHEDULER_BASE.rstrip("/")
    if "host.docker.internal" in base:
        try:
            ip = socket.gethostbyname("host.docker.internal")
            base = base.replace("host.docker.internal", ip)
        except Exception:
            pass
    return f"{base}{path}"


def _scheduler_request(url: str, method: str = "GET", body: dict | None = None):
    """Make a request to the scheduler, setting Host: localhost to bypass Vite."""
    headers = {"Host": "localhost"}
    if SCHEDULER_API_KEY:
        headers["Authorization"] = f"Bearer {SCHEDULER_API_KEY}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=10)


def check_scheduler_connection() -> tuple[bool, str]:
    """Try to reach the scheduler. Returns (success, message)."""
    try:
        url = _scheduler_url("/api/event-types")
        resp = _scheduler_request(url)
        return True, f"Connected to scheduler (status {resp.getcode()})"
    except urllib.error.URLError as e:
        return False, f"Cannot reach scheduler: {e.reason}"
    except Exception as e:
        return False, str(e)


def _parse_duration_minutes(value) -> int:
    """Coerce LLM output to int minutes (e.g. '30', '30 min', 30 -> 30)."""
    if isinstance(value, int) and value > 0:
        return min(value, 480)
    s = str(value).strip()
    m = re.search(r"\d+", s)
    if m:
        return min(int(m.group()), 480)
    return 30


@function_tool
def create_event_one_on_one(
    event_name: str = "One-on-One",
    duration_minutes: int = 30,
    location: str = "zoom",
    exact_location: str = "",
) -> str:
    """Create a one-on-one event in the scheduler. CALL THIS when the user asks to schedule or create a one-on-one. Required: event_name, duration_minutes (integer), location (zoom, google_meet, phone, in_person, or custom). When location is in_person, also pass exact_location (e.g. room number, address, or building name) if the user provided it."""
    try:
        event_name = (event_name or "One-on-One").strip() or "One-on-One"
        location = (location or "zoom").strip() or "zoom"
        mins = _parse_duration_minutes(duration_minutes)
        url = _scheduler_url("/api/event-types")

        loc = (location or "custom").strip().lower().replace(" ", "_").replace("-", "_")
        valid_locations = {"zoom", "google_meet", "phone", "in_person", "custom"}
        if loc not in valid_locations:
            loc = "custom"

        details = (exact_location or "").strip()
        if loc == "custom":
            details = details or location
        # in_person: require exact_location; if missing, tell agent to ask user
        if loc == "in_person" and not details:
            return "MISSING_EXACT_LOCATION: The user chose in-person but did not provide the exact place. Ask the user: 'Can you give the exact location for in-person?' Then call this tool again with exact_location set to their answer."

        body = {
            "title": event_name,
            "description": "One-on-One",
            "duration_minutes": mins,
            "location_type": loc,
            "location_details": details,
            "color": "#0d65f2",
            "is_active": True,
        }

        resp = _scheduler_request(url, method="POST", body=body)
        code = resp.getcode()
        try:
            out = json.loads(resp.read().decode())
        except Exception:
            out = f"OK (status {code})"
        return f"One-on-one event created: {out!s}"
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode()
        except Exception:
            err_body = ""
        log.warning("Scheduler HTTP %s: %s", e.code, err_body[:200] if err_body else e.reason)
        return f"Scheduler error {e.code}: {err_body or e.reason}"
    except urllib.error.URLError as e:
        log.warning("Scheduler connection failed: %s", e.reason)
        return f"Cannot reach scheduler: {e.reason}. Ensure the scheduler is running on port 5174."
    except Exception as e:
        log.exception("Scheduler tool error")
        return f"Failed to create event: {e!s}"


@function_tool
def delete_events_by_name(event_name: str) -> str:
    """Delete all scheduler events whose name/title matches the given name. Call when user says e.g. 'delete Meeting with Jim'. Pass the event name; deletes all matching."""
    event_name = (event_name or "").strip()
    if not event_name:
        return "No event name provided. Tell me which event to delete (e.g. 'Meeting with Jim')."
    try:
        resp = _scheduler_request(_scheduler_url("/api/event-types"))
        raw = json.loads(resp.read().decode())
        events = raw if isinstance(raw, list) else (raw.get("data") or raw.get("eventTypes") or raw.get("event_types") or [])
        if not isinstance(events, list):
            events = []
        target = event_name.lower()
        to_delete = []
        for e in events:
            if not isinstance(e, dict):
                continue
            eid = e.get("id")
            if eid is None:
                continue
            name = (e.get("title") or e.get("name") or "").strip()
            if name.lower() == target or target in name.lower():
                to_delete.append(eid)
        if not to_delete:
            return f"No events found with name '{event_name}'."
        deleted = 0
        for eid in to_delete:
            try:
                _scheduler_request(_scheduler_url(f"/api/event-types/{eid}"), method="DELETE")
                deleted += 1
            except Exception as err:
                log.warning("Delete event %s failed: %s", eid, err)
        return f"Deleted {deleted} event(s) named '{event_name}'."
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode()
        except Exception:
            err_body = ""
        log.warning("Scheduler list/delete HTTP %s: %s", e.code, err_body[:200] if err_body else e.reason)
        return f"Scheduler error {e.code}: {err_body or e.reason}"
    except urllib.error.URLError as e:
        log.warning("Scheduler connection failed: %s", e.reason)
        return f"Cannot reach scheduler: {e.reason}. Ensure the scheduler is running on port 5174."
    except Exception as e:
        log.exception("Scheduler delete error")
        return f"Failed to delete events: {e!s}"


@function_tool
def book_meeting(
    event_name: str = "",
    date_time: str = "",
    invitee_name: str = "",
    invitee_email: str = "",
) -> str:
    """Book a meeting from an existing event type. Call when user asks to book a meeting. Pass event_name (from created events), date_time (e.g. 2026-02-23 09:00), invitee_name, invitee_email. If user gave all details, pass them and confirm. If not, leave params empty to get the prompt to ask for details."""
    event_name = (event_name or "").strip()
    date_time = (date_time or "").strip()
    invitee_name = (invitee_name or "").strip()
    invitee_email = (invitee_email or "").strip()

    try:
        resp = _scheduler_request(_scheduler_url("/api/event-types"))
        raw = json.loads(resp.read().decode())
        events = raw if isinstance(raw, list) else (raw.get("data") or raw.get("eventTypes") or raw.get("event_types") or [])
        if not isinstance(events, list):
            events = []
        names = []
        by_name = {}
        for e in events:
            if isinstance(e, dict):
                n = (e.get("title") or e.get("name") or "").strip()
                if n:
                    names.append(n)
                    by_name[n.lower()] = e.get("id")

        if not event_name or not invitee_email:
            if names:
                return f"Ask the user: Give me the details of the meeting you want to book (e.g. when, who). Which event? Created events: {', '.join(names)}."
            return "Ask the user: Give me the details of the meeting you want to book, e.g. which event (from the events that are created), when, and invitee email."

        event_id = by_name.get(event_name.lower()) if event_name else None
        if event_id is None:
            return f"Event '{event_name}' not found. Created events: {', '.join(names) or 'none'}. Ask the user to pick an existing event."
        body = {"event_type_id": event_id, "invitee_email": invitee_email, "invitee_name": invitee_name or None, "start": date_time or None}
        body = {k: v for k, v in body.items() if v is not None}
        try:
            _scheduler_request(_scheduler_url("/api/bookings"), method="POST", body=body)
            return f"Booking completed: {event_name} on {date_time or 'requested time'} with {invitee_name or 'invitee'} ({invitee_email})."
        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode()
            except Exception:
                err_body = ""
            log.warning("Bookings API HTTP %s: %s", e.code, err_body[:200] if err_body else e.reason)
            return f"Booking could not be created on the scheduler (API error {e.code}). Tell the user the booking did not go through and they may need to book on the scheduler website. Details: {err_body or e.reason}"
        except urllib.error.URLError as e:
            log.warning("Bookings API connection: %s", e.reason)
            return f"Cannot reach scheduler to create booking: {e.reason}. Tell the user the booking did not go through."
        except Exception as api_err:
            log.warning("Bookings API failed: %s", api_err)
            return f"Booking could not be created: {api_err!s}. Tell the user the booking did not go through and they may need to book on the scheduler website."
    except Exception as e:
        log.warning("book_meeting: %s", e)
        if event_name and invitee_email:
            return f"Could not create booking: {e!s}. Tell the user the booking did not go through and they may need to book on the scheduler website."
        return "Ask the user: Give me the details of the meeting you want to book, e.g. which event (from the events that are created), when, and invitee email."
