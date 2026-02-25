"""
Meeting Agent Workflow (Ray-style: Gmail + Calendar).

1. Monitor Gmail for emails with meeting-related keywords.
2. Extract meeting info (date, time, timezone, subject, sender).
3. Check Google Calendar availability:
   - If available: create event, add sender as guest, send confirmation email.
   - If conflict: suggest alternative times and send reply.
4. Label the email in Gmail (Meeting or Pending).
5. Optionally store reminder intent (e.g. 1 hour before) for a scheduler to send.

Run: python -m workflow.meeting_agent_workflow
Requires: GOOGLE_CLIENT_SECRET_PATH, GOOGLE_REFRESH_TOKEN, and OAuth scopes:
  calendar, gmail.send, gmail.readonly, gmail.modify
(Re-run scripts/google_calendar_auth.py to get a token with all scopes.)
"""

# Load .env from project root so GOOGLE_* are set when Gmail/Calendar tools run
import os
try:
    from dotenv import load_dotenv
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(_root, ".env"))
except ImportError:
    pass

from langgraph.graph import StateGraph, END

from workflow.meeting_agent import (
    MeetingAgentState,
    monitor_node,
    extract_node,
    check_availability_node,
    create_event_and_confirm_node,
    suggest_alternatives_node,
    label_node,
    store_reminder_node,
)


def create_meeting_agent_workflow() -> StateGraph:
    """Build the meeting agent graph."""
    workflow = StateGraph(MeetingAgentState)

    workflow.add_node("monitor", monitor_node)
    workflow.add_node("extract", extract_node)
    workflow.add_node("check_availability", check_availability_node)
    workflow.add_node("create_confirm", create_event_and_confirm_node)
    workflow.add_node("suggest_alternatives", suggest_alternatives_node)
    workflow.add_node("label", label_node)
    workflow.add_node("reminder", store_reminder_node)

    workflow.set_entry_point("monitor")

    def after_monitor(state: MeetingAgentState) -> str:
        if state.get("message_ids"):
            return "extract"
        return "end"

    workflow.add_conditional_edges("monitor", after_monitor, {"extract": "extract", "end": END})

    workflow.add_edge("extract", "check_availability")

    def after_availability(state: MeetingAgentState) -> str:
        if state.get("available"):
            return "create_confirm"
        return "suggest_alternatives"

    workflow.add_conditional_edges(
        "check_availability",
        after_availability,
        {"create_confirm": "create_confirm", "suggest_alternatives": "suggest_alternatives"},
    )
    workflow.add_edge("create_confirm", "label")
    workflow.add_edge("suggest_alternatives", "label")
    workflow.add_edge("label", "reminder")
    workflow.add_edge("reminder", END)

    return workflow


def run_meeting_agent_workflow(process_first_only: bool = True) -> dict:
    """
    Run the meeting agent once: find meeting emails, process the first one.
    Returns the final state (event_created, confirmation_sent, label_applied, etc.).
    """
    graph = create_meeting_agent_workflow()
    app = graph.compile()
    initial: MeetingAgentState = {
        "step": "start",
        "message_ids": [],
        "event_created": False,
        "confirmation_sent": False,
        "alternatives_sent": False,
        "label_applied": False,
    }
    final = app.invoke(initial)
    return final


if __name__ == "__main__":
    print("Meeting Agent Workflow – checking Gmail for meeting-related emails…")
    result = run_meeting_agent_workflow()
    # Always print a full summary so you see what happened
    ext = result.get("extracted") or {}
    print()
    print("--- Summary ---")
    print("Last step:", result.get("step"))
    print("Processed message ID:", result.get("current_message_id"))
    print("Subject:", ext.get("subject", "(none)"))
    print("Available (slot free on your calendar)?", result.get("available"))
    print("Event created on your calendar?", result.get("event_created", False))
    if result.get("event_created"):
        print("  (Added to calendar:", (result.get("event_id") and "id " + result.get("event_id")) or "ok", ")")
    print("Confirmation email sent?", result.get("confirmation_sent", False))
    print("Alternatives email sent?", result.get("alternatives_sent", False))
    print("Label applied?", result.get("label_applied", False), end="")
    if result.get("label_name"):
        print(f" ({result.get('label_name')})")
    else:
        print()
    if result.get("error"):
        print("Error:", result.get("error"))
    if result.get("extraction_error"):
        print("Extraction note:", result.get("extraction_error"))
    if result.get("reminder_at"):
        print("Reminder at:", result.get("reminder_at"), "–", result.get("reminder_subject"))
    n = len(result.get("message_ids") or [])
    print("Meeting emails in inbox:", n, "(this run processed the first one only)")
