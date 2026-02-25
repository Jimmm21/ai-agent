"""State for the meeting agent (Gmail + Calendar) workflow."""

from typing import TypedDict


class ExtractedMeeting(TypedDict, total=False):
    """Parsed meeting info from an email."""
    date: str          # YYYY-MM-DD
    time: str          # HH:MM or "all day"
    timezone: str
    subject: str
    sender_name: str
    sender_email: str
    invitee_name: str  # real guest from body (e.g. Calendly invitee), not From header
    purpose: str
    raw_date_str: str
    raw_time_str: str


class MeetingAgentState(TypedDict, total=False):
    """State passed through the meeting agent graph."""
    # Inbox
    message_ids: list[str]
    current_message_id: str
    current_email: dict | None   # id, subject, from_email, from_name, date, body
    # Extracted meeting
    extracted: ExtractedMeeting | None
    extraction_error: str | None
    # Availability
    available: bool
    conflict_summary: str | None
    # Actions taken
    event_id: str | None
    event_created: bool
    confirmation_sent: bool
    alternatives_sent: bool
    label_applied: bool
    label_name: str | None
    # Reminder (optional; consumer can schedule later)
    reminder_at: str | None
    reminder_subject: str | None
    # Control
    step: str
    error: str | None
    # Suggested alternatives (for conflict path)
    suggested_times: list[str]
