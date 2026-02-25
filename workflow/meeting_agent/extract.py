"""Extract meeting info (date, time, timezone, subject, sender) from email text."""

import re
from datetime import datetime, timedelta


def _extract_invitee_name_from_body(body: str) -> str:
    """
    Try to get the real invitee/guest name from the email body.
    Scheduling tools (Calendly, etc.) often put it here; From header may be the calendar owner or 'noreply'.
    """
    if not (body or "").strip():
        return ""
    text = body.strip()
    # "Vincent has scheduled a meeting" / "Vincent Smith has scheduled" (Calendly-style)
    m = re.search(
        r"([A-Za-z][A-Za-z\s\.\-]{1,50}?)\s+has\s+scheduled\s+(?:a\s+)?meeting",
        text,
        re.I,
    )
    if m:
        name = m.group(1).strip()
        if name and len(name) > 1:
            return name
    # "Invitee: Vincent" / "Guest: Vincent Smith" / "scheduled by: Vincent"
    m = re.search(
        r"(?:invitee|guest|scheduled by|booked by|with)\s*[:\-]?\s*([A-Za-z][A-Za-z\s\.\-]{1,50}?)(?:\s+has\s+scheduled|\s+invited|\s+requested|$|\n|,)",
        text,
        re.I | re.DOTALL,
    )
    if m:
        name = m.group(1).strip()
        if name and len(name) > 1 and not name.lower().startswith(("http", "meeting", "calendar")):
            return name
    # "has scheduled a meeting with Vincent" / "with Vincent Smith"
    m = re.search(
        r"(?:meeting\s+with|scheduled\s+with|with)\s+([A-Za-z][A-Za-z\s\.\-]{1,50}?)(?:\s+on\s+|\s+at\s+|$|\n|,)",
        text,
        re.I,
    )
    if m:
        name = m.group(1).strip()
        if name and len(name) > 1:
            return name
    # "Invitee: Vincent" or "Guest: Vincent Smith" (at start of line or after newline)
    m = re.search(r"(?:invitee|guest|name)\s*[:\-]\s*([A-Za-z][A-Za-z\s\.\-]{1,50}?)(?:\s*$|\n|,)",
                  text, re.I)
    if m:
        name = m.group(1).strip()
        if name and len(name) > 1:
            return name
    return ""


# Keywords that suggest a meeting-related email
MEETING_KEYWORDS = [
    "meeting", "schedule", "scheduling", "appointment", "call", "interview",
    "sync", "catch up", "discuss", "calendar", "available", "slot", "time slot",
]


def extract_meeting_from_email(
    subject: str,
    body: str,
    from_name: str,
    from_email: str,
) -> dict:
    """
    Parse meeting-related fields from subject and body.
    Returns dict with date, time, timezone, subject, sender_name, sender_email, purpose.
    Uses today's date for relative refs like "tomorrow"; timezone defaults to UTC.
    """
    text = f"{subject}\n{body}".lower()
    result = {
        "subject": subject or "(No subject)",
        "sender_name": from_name or "Sender",
        "sender_email": from_email or "",
        "purpose": "",
        "date": "",
        "time": "",
        "timezone": "UTC",
        "raw_date_str": "",
        "raw_time_str": "",
    }

    # Date patterns
    today = datetime.now().date()
    # YYYY-MM-DD
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", text, re.I)
    if m:
        result["date"] = f"{m.group(1)}-{m.group(2).zfill(2)}-{m.group(3).zfill(2)}"
        result["raw_date_str"] = m.group(0)
    # DD/MM/YYYY or DD-MM-YYYY
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", text)
    if m and not result["date"]:
        result["date"] = f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
        result["raw_date_str"] = m.group(0)
    # "February 12" or "Feb 12" or "12 February"
    months = "january|february|march|april|may|june|july|august|september|october|november|december"
    short = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
    m = re.search(
        rf"\b({months}|{short})\s+(\d{{1,2}})(?:\s*,?\s*(20\d{{2}}))?\b",
        text,
        re.I,
    )
    if m and not result["date"]:
        try:
            dt = datetime.strptime(f"{m.group(1)[:3]} {m.group(2)}", "%b %d")
            y = int(m.group(3)) if m.group(3) else today.year
            result["date"] = f"{y}-{dt.month:02d}-{dt.day:02d}"
            result["raw_date_str"] = m.group(0)
        except Exception:
            pass
    # "tomorrow"
    if re.search(r"\btomorrow\b", text) and not result["date"]:
        t = today + timedelta(days=1)
        result["date"] = t.isoformat()
        result["raw_date_str"] = "tomorrow"
    # "today"
    if re.search(r"\btoday\b", text) and not result["date"]:
        result["date"] = today.isoformat()
        result["raw_date_str"] = "today"

    # Time patterns
    # 14:00 or 2:00 pm or 2pm
    m = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", text, re.I)
    if m:
        h, mi = int(m.group(1)), int(m.group(2))
        if m.group(3) and m.group(3).lower() == "pm" and h < 12:
            h += 12
        if m.group(3) and m.group(3).lower() == "am" and h == 12:
            h = 0
        result["time"] = f"{h:02d}:{mi:02d}"
        result["raw_time_str"] = m.group(0)
    if not result["time"]:
        m = re.search(r"\b(\d{1,2})\s*(am|pm)\b", text, re.I)
        if m:
            h = int(m.group(1))
            if m.group(2).lower() == "pm" and h < 12:
                h += 12
            if m.group(2).lower() == "am" and h == 12:
                h = 0
            result["time"] = f"{h:02d}:00"
            result["raw_time_str"] = m.group(0)

    # Timezone
    for tz in ["utc", "pst", "est", "cst", "mst", "ist", "asia/manila", "eet", "cet"]:
        if re.search(rf"\b{re.escape(tz)}\b", text):
            result["timezone"] = tz.upper() if len(tz) <= 3 else tz
            break

    # Purpose: first line of body or subject
    result["purpose"] = (subject or "").strip() or (body[:200].strip() if body else "")

    # Invitee/guest name from body (scheduling tools like Calendly put the real guest here, not in From)
    result["invitee_name"] = _extract_invitee_name_from_body(body or "")

    return result
