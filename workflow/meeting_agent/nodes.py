"""Nodes for the meeting agent (Gmail + Calendar) workflow."""

import logging
import os
from datetime import datetime, timedelta

from workflow.meeting_agent.state import MeetingAgentState
from workflow.meeting_agent.extract import extract_meeting_from_email

log = logging.getLogger(__name__)

# Gmail query for meeting-related keywords
MEETING_QUERY = "in:inbox (meeting OR schedule OR appointment OR call OR interview OR sync)"
DEFAULT_TZ = os.getenv("GOOGLE_CALENDAR_TIMEZONE", "UTC").strip() or "UTC"

# Sender addresses/domains we should NOT send confirmations or replies to (automated scheduling tools)
AUTOMATED_SENDER_PATTERNS = (
    "calendly.com",
    "send.calendly.com",
    "noreply@",
    "no-reply@",
    "donotreply@",
    "mailer-daemon@",
    "notifications@",
)


def _is_automated_sender(email: str) -> bool:
    """True if this address is a known bot/notification sender (e.g. Calendly). Don't send confirmations here."""
    if not (email or "").strip():
        return True
    lower = email.strip().lower()
    return any(p in lower for p in AUTOMATED_SENDER_PATTERNS)


def _ensure_datetime_iso(extracted: dict) -> tuple[str, str] | None:
    """Build start and end ISO strings for calendar from extracted date/time. Returns (start, end) or None."""
    date_str = (extracted.get("date") or "").strip()
    time_str = (extracted.get("time") or "").strip()
    if not date_str:
        return None
    if not time_str:
        time_str = "09:00"
    # start: YYYY-MM-DDTHH:MM
    start = f"{date_str}T{time_str}:00" if len(time_str) == 5 else f"{date_str}T{time_str}"
    # end: +1 hour
    try:
        dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        end_dt = dt + timedelta(hours=1)
        end = end_dt.strftime("%Y-%m-%dT%H:%M:%S")
        start_clean = dt.strftime("%Y-%m-%dT%H:%M:%S")
        return (start_clean, end)
    except Exception:
        return (start, start)


def monitor_node(state: MeetingAgentState) -> MeetingAgentState:
    """List Gmail messages that match meeting keywords; set message_ids."""
    try:
        from app.tools.gmail import list_gmail_messages
    except ImportError:
        return {**state, "step": "monitor", "error": "app.tools.gmail not available", "message_ids": []}

    result = list_gmail_messages(MEETING_QUERY, max_results=10)  # fetch up to 10; we process only the first per run
    if "No messages found" in result or "not configured" in result.lower() or "Could not" in result:
        return {**state, "step": "monitor", "message_ids": [], "error": result if "not configured" in result.lower() or "Could not" in result else None}

    ids = [x.strip() for x in result.split(",") if x.strip()]
    current = ids[0] if ids else ""
    return {**state, "step": "monitor", "message_ids": ids, "current_message_id": current, "error": None}


def extract_node(state: MeetingAgentState) -> MeetingAgentState:
    """Load current email and extract meeting info (date, time, subject, sender)."""
    msg_id = (state.get("current_message_id") or "").strip()
    if not msg_id:
        return {**state, "step": "extract", "error": "No current_message_id"}

    try:
        from app.tools.gmail import get_gmail_message
    except ImportError:
        return {**state, "step": "extract", "error": "app.tools.gmail not available"}

    email = get_gmail_message(msg_id)
    if not email:
        return {**state, "step": "extract", "current_email": None, "extracted": None, "extraction_error": "Could not fetch message"}

    extracted = extract_meeting_from_email(
        subject=email.get("subject", ""),
        body=email.get("body", ""),
        from_name=email.get("from_name", ""),
        from_email=email.get("from_email", ""),
    )

    has_date = bool((extracted.get("date") or "").strip())
    return {
        **state,
        "step": "extract",
        "current_email": email,
        "extracted": extracted,
        "extraction_error": None if has_date else "No date found in email",
    }


def check_availability_node(state: MeetingAgentState) -> MeetingAgentState:
    """Check the user's Google Calendar for the exact proposed time slot; set available and conflict_summary."""
    extracted = state.get("extracted")
    if not extracted:
        return {**state, "step": "check_availability", "available": False, "conflict_summary": "No extracted meeting info"}

    pair = _ensure_datetime_iso(extracted)
    if not pair:
        return {**state, "step": "check_availability", "available": False, "conflict_summary": "Could not build start/end time"}

    start_iso, end_iso = pair
    try:
        from app.tools.google_calendar import check_calendar_available
    except ImportError:
        return {**state, "step": "check_availability", "available": False, "conflict_summary": "Calendar not available"}

    available, message = check_calendar_available(start_iso, end_iso)
    return {
        **state,
        "step": "check_availability",
        "available": available,
        "conflict_summary": None if available else (message or "Slot busy"),
    }


def create_event_and_confirm_node(state: MeetingAgentState) -> MeetingAgentState:
    """Create calendar event (with sender as guest), then send confirmation email."""
    extracted = state.get("extracted")
    email = state.get("current_email")
    if not extracted or not email:
        return {**state, "step": "create_confirm", "event_created": False, "confirmation_sent": False, "error": "Missing extracted or email"}

    pair = _ensure_datetime_iso(extracted)
    if not pair:
        return {**state, "step": "create_confirm", "event_created": False, "confirmation_sent": False, "error": "Could not build start/end time"}

    start, end = pair
    summary = (extracted.get("subject") or extracted.get("purpose") or "Meeting").strip()[:200]
    description = (email.get("body") or "")[:5000]
    sender_email = (extracted.get("sender_email") or "").strip()
    # Use invitee name from body (e.g. Calendly guest) when present; else From name
    display_name = (extracted.get("invitee_name") or "").strip() or (extracted.get("sender_name") or "Sender").strip()
    # Don't add scheduling bots (e.g. Calendly) as attendee or send them confirmations
    skip_send = _is_automated_sender(sender_email)

    try:
        from app.tools.google_calendar import add_google_event
        from app.tools.email import send_email
    except ImportError as e:
        return {**state, "step": "create_confirm", "event_created": False, "confirmation_sent": False, "error": str(e)}

    event_id = None
    event_created = False
    err_msg = None

    add_result = add_google_event(
        summary=summary,
        start=start,
        end=end,
        description=description,
        attendees=[sender_email] if (sender_email and not skip_send) else None,
    )
    if "Added event" in add_result:
        event_created = True
        if "Event ID:" in add_result:
            event_id = add_result.split("Event ID:")[-1].strip().split()[0].rstrip(".")
    else:
        err_msg = add_result

    confirmation_sent = False
    if event_created and sender_email and not skip_send:
        date_display = extracted.get("raw_date_str") or extracted.get("date") or start[:10]
        time_display = extracted.get("raw_time_str") or extracted.get("time") or start[11:16]
        body = f"Hi {display_name}, your meeting '{summary}' is confirmed on {date_display} at {time_display}. Calendar invite has been sent."
        send_result = send_email(to=sender_email, subject=f"Meeting confirmed: {summary}", body=body)
        if "sent" in send_result.lower():
            confirmation_sent = True
        else:
            err_msg = (err_msg or "") + " " + send_result

    return {
        **state,
        "step": "create_confirm",
        "event_id": event_id,
        "event_created": event_created,
        "confirmation_sent": confirmation_sent,
        "error": err_msg,
    }


def suggest_alternatives_node(state: MeetingAgentState) -> MeetingAgentState:
    """Find alternative slots and send a reply to the sender with suggested times."""
    extracted = state.get("extracted")
    email = state.get("current_email")
    if not extracted or not email:
        return {**state, "step": "suggest_alternatives", "alternatives_sent": False}

    sender_email = (extracted.get("sender_email") or "").strip()
    display_name = (extracted.get("invitee_name") or "").strip() or (extracted.get("sender_name") or "Sender").strip()
    subject = (extracted.get("subject") or "Meeting request").strip()

    try:
        from app.tools.google_calendar import list_google_events
        from app.tools.email import send_email
    except ImportError:
        return {**state, "step": "suggest_alternatives", "alternatives_sent": False}

    date_str = (extracted.get("date") or "").strip()
    # Suggest same day + next 3 days at 10:00 and 14:00
    suggested = []
    try:
        base = datetime.strptime(date_str, "%Y-%m-%d").date()
        for d in range(4):
            d_str = (base + timedelta(days=d)).isoformat()
            result = list_google_events(for_date=d_str)
            if "No events found" in result:
                suggested.append(f"{d_str} 10:00")
                suggested.append(f"{d_str} 14:00")
            if len(suggested) >= 4:
                break
    except Exception:
        suggested = [f"{date_str} 10:00", f"{date_str} 14:00"]

    suggested = suggested[:6]
    alternatives_sent = False
    if sender_email and suggested and not _is_automated_sender(sender_email):
        body = f"Hi {display_name}, I have a scheduling conflict for your meeting request '{subject}'. Here are some alternative times: " + ", ".join(suggested) + ". Please reply with your preference."
        send_result = send_email(to=sender_email, subject=f"Re: {subject} – alternative times", body=body)
        if "sent" in send_result.lower():
            alternatives_sent = True

    return {
        **state,
        "step": "suggest_alternatives",
        "suggested_times": suggested,
        "alternatives_sent": alternatives_sent,
    }


def label_node(state: MeetingAgentState) -> MeetingAgentState:
    """Apply Gmail label (Meeting or Pending) to the current message."""
    msg_id = (state.get("current_message_id") or "").strip()
    if not msg_id:
        return {**state, "step": "label", "label_applied": False}

    label_name = "Meeting" if state.get("event_created") else "Pending"
    try:
        from app.tools.gmail import add_gmail_label
    except ImportError:
        return {**state, "step": "label", "label_applied": False, "label_name": label_name}

    result = add_gmail_label(msg_id, label_name)
    applied = "Added label" in result
    return {**state, "step": "label", "label_applied": applied, "label_name": label_name}


def store_reminder_node(state: MeetingAgentState) -> MeetingAgentState:
    """Store reminder intent (1 hour before) for external scheduler/cron to send."""
    extracted = state.get("extracted")
    if not state.get("event_created") or not extracted:
        return state

    date_str = (extracted.get("date") or "").strip()
    time_str = (extracted.get("time") or "09:00").strip()
    if len(time_str) == 5:
        time_str += ":00"
    try:
        dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
        reminder_at = (dt - timedelta(hours=1)).isoformat()
    except Exception:
        reminder_at = None
    subject = (extracted.get("subject") or "Meeting").strip()
    display_name = (extracted.get("invitee_name") or "").strip() or (extracted.get("sender_name") or "Guest").strip()
    reminder_subject = f"Reminder: Your meeting '{subject}' with {display_name} is in 1 hour."

    return {
        **state,
        "step": "reminder",
        "reminder_at": reminder_at,
        "reminder_subject": reminder_subject,
    }
