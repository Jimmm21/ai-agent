# Meeting Agent Workflow (Gmail + Calendar)

LangGraph workflow that monitors Gmail for meeting-related emails, extracts details, checks calendar availability, and either creates events with confirmations or suggests alternative times.

## What it does

1. **Monitor Gmail** – Finds emails containing: meeting, schedule, appointment, call, interview (and similar).
2. **Extract meeting info** – Date, time, timezone, subject, sender name/email from the email.
3. **Check Calendar** – Looks at your Google Calendar for the proposed date.
4. **If available**
   - Creates a calendar event with the extracted details.
   - Adds the sender as a guest.
   - Uses the email body as the event description.
   - Sends a confirmation email: *"Hi [Sender], your meeting '[Subject]' is confirmed on [Date] at [Time]. Calendar invite has been sent."*
5. **If there’s a conflict**
   - Suggests alternative times (same day + next days).
   - Sends a reply to the sender with those times.
6. **Label in Gmail** – Marks the message as "Meeting" (if scheduled) or "Pending" (if alternatives sent).
7. **Reminder** – Stores a “1 hour before” reminder for an external scheduler/cron to send (e.g. *"Reminder: Your meeting '[Subject]' with [Sender] is in 1 hour."*).

---

## Full workflow explanation (what’s happening step by step)

The workflow is a **LangGraph** state machine. A single shared **state** object is passed through the graph; each node reads it, does work, and returns updated state. Only **one** email is processed per run (the first match).

### Graph overview

```
START
  → monitor
  → [any messages?]  NO → END
                  YES → extract
                      → check_availability
                      → [available?]  YES → create_confirm  → label → reminder → END
                                    NO  → suggest_alternatives ↗
```

### State (what’s passed between nodes)

- **message_ids** – List of Gmail message IDs matching the meeting query.
- **current_message_id** – The one we process (first in the list).
- **current_email** – Full message: id, subject, from_email, from_name, date, body.
- **extracted** – Parsed meeting: date, time, timezone, subject, sender_name, sender_email, purpose, raw_date_str, raw_time_str.
- **available** – Whether the calendar is free for that date/time.
- **event_created** / **confirmation_sent** / **alternatives_sent** / **label_applied** – What we did.
- **event_id** – Google Calendar event ID if we created one.
- **reminder_at** / **reminder_subject** – For an external scheduler to send a reminder.
- **step** / **error** – Current step and any error message.

---

### 1. **Monitor** (`monitor_node`)

- **Does:** Calls Gmail API with search:
  - `in:inbox (meeting OR schedule OR appointment OR call OR interview OR sync)`.
- **Gets:** Up to 10 message IDs. Picks the first as `current_message_id`.
- **State out:** `message_ids`, `current_message_id`, `step = "monitor"`; optionally `error` if Gmail isn’t configured or the call fails.
- **Next:** If `message_ids` is empty → **END**. Otherwise → **extract**.

---

### 2. **Extract** (`extract_node`)

- **Does:**
  - Fetches the full message with `current_message_id` (subject, from, date, body).
  - Runs **extract_meeting_from_email()** on subject + body to parse:
    - **Date:** e.g. `YYYY-MM-DD`, `DD/MM/YYYY`, “February 12”, “tomorrow”, “today”.
    - **Time:** e.g. `14:00`, `2:00 pm`, `2pm`.
    - **Timezone:** e.g. UTC, PST, Asia/Manila (if mentioned).
    - **Subject / purpose** from subject or first part of body.
    - **Sender:** from the email’s From header (name + address).
- **State out:** `current_email`, `extracted`, `extraction_error` (if no date found), `step = "extract"`.
- **Next:** Always → **check_availability**.

---

### 3. **Check availability** (`check_availability_node`)

- **Does:** Calls **list_google_events(for_date=extracted["date"])** for that day.
- **Logic:**
  - If the API says “No events found” → **available = True**.
  - If there are events that day and we have a time → **available = False** (conservative: treat as conflict).
- **State out:** `available`, `conflict_summary` (if conflict), `step = "check_availability"`.
- **Next:** If **available** → **create_confirm**. If not → **suggest_alternatives**.

---

### 4a. **Create event and confirm** (`create_event_and_confirm_node`) — when available

- **Does:**
  1. Builds start/end from `extracted` (default 1 hour duration).
  2. **add_google_event**: summary = subject/purpose, description = email body, optional **attendees** = sender email (only if the sender is **not** an automated address: Calendly, noreply@, etc.).
  3. If the event was created and the sender is a real person (not automated): **send_email** to the sender: *“Hi [Name], your meeting '[Subject]' is confirmed on [Date] at [Time]. Calendar invite has been sent.”*
- **State out:** `event_id`, `event_created`, `confirmation_sent`, `error` (if create/send failed), `step = "create_confirm"`.
- **Next:** → **label**.

---

### 4b. **Suggest alternatives** (`suggest_alternatives_node`) — when there’s a conflict

- **Does:**
  1. Looks at the same day + next 3 days; for days with “No events found”, suggests slots like `YYYY-MM-DD 10:00` and `14:00` (up to 6 options).
  2. If the sender is **not** an automated address: **send_email** to the sender with those times and a short “scheduling conflict, here are alternatives” message.
- **State out:** `suggested_times`, `alternatives_sent`, `step = "suggest_alternatives"`.
- **Next:** → **label**.

---

### 5. **Label** (`label_node`)

- **Does:** Adds a Gmail label to the current message:
  - **“Meeting”** if we created a calendar event (`event_created`).
  - **“Pending”** otherwise (e.g. we sent alternatives or couldn’t schedule).
- **Uses:** Gmail API modify (label must exist in Gmail).
- **State out:** `label_applied`, `label_name`, `step = "label"`.
- **Next:** → **reminder**.

---

### 6. **Reminder** (`store_reminder_node`)

- **Does:** Only if we created an event: computes “1 hour before” the meeting time and stores:
  - **reminder_at** – ISO datetime when to send.
  - **reminder_subject** – e.g. *“Reminder: Your meeting '[Subject]' with [Sender] is in 1 hour.”*
- **Does not send** the reminder; that’s for a cron/scheduler to do using this state.
- **State out:** `reminder_at`, `reminder_subject`, `step = "reminder"`.
- **Next:** → **END**.

---

### Automated senders (Calendly, noreply, etc.)

If the email’s **From** address matches patterns like `calendly.com`, `send.calendly.com`, `noreply@`, etc.:

- We **do not** add that address as a calendar attendee.
- We **do not** send the confirmation email.
- We **do not** send the “alternative times” email.

The event is still created and the message is still labeled; we just don’t email the bot.

---

### What happens in one run

1. Load `.env` (so `GOOGLE_*` are set).
2. Build the graph and invoke it with initial state (`step = "start"`, all flags False).
3. **Monitor** → get meeting-related message IDs (or exit if none).
4. **Extract** → fetch first message, parse date/time/subject/sender.
5. **Check availability** → list events for that date; set available or not.
6. **Create + confirm** or **Suggest alternatives** (and optionally send email only to real people).
7. **Label** the thread (Meeting or Pending).
8. **Reminder** → store reminder intent if we created an event.
9. Return final state to the caller (or print a summary when run as `__main__`).

---

## Setup

1. **Google OAuth**  
   Use one token for Calendar and Gmail (read + modify + send):

   ```bash
   python scripts/google_calendar_auth.py
   ```

   Ensure your client has these scopes (the script requests them):
   - `calendar`
   - `gmail.send`
   - `gmail.readonly`
   - `gmail.modify`

   Put the printed `GOOGLE_REFRESH_TOKEN` (and `GOOGLE_CLIENT_SECRET_PATH`) in `.env`.

2. **Gmail labels**  
   Create labels **Meeting** and **Pending** in Gmail (Settings → Labels) so the workflow can apply them.

3. **Env**  
   In `.env`:
   - `GOOGLE_CLIENT_SECRET_PATH` – path to OAuth client secret JSON
   - `GOOGLE_REFRESH_TOKEN` – from the auth script
   - `GOOGLE_CALENDAR_ID` – e.g. `primary`
   - `GOOGLE_CALENDAR_TIMEZONE` – e.g. `America/New_York` or `UTC`

## Run

From the **project root**:

```bash
python -m workflow.meeting_agent_workflow
```

This processes the **first** matching meeting email in your inbox. The workflow exits gracefully if Gmail/Calendar is not configured or no matching messages are found.

## In code

```python
from workflow.meeting_agent_workflow import run_meeting_agent_workflow

result = run_meeting_agent_workflow()
# result["event_created"], result["confirmation_sent"], result["label_applied"], etc.
```

## Optional: reminders and follow-up

- **Reminders**  
  The workflow does not send reminders itself. It writes `reminder_at` and `reminder_subject` into the final state. A cron job or scheduler can read these (or a queue/database you feed from the workflow) and send the reminder email (e.g. 1 hour before the event).

- **Follow-up emails**  
  “Thanks for attending…” and a short summary can be added as a separate step or a second workflow that runs after the meeting (e.g. triggered by time or by marking the event done). The current graph does not include this; you can extend it with a node that composes and sends follow-up mail.

## Errors

- **Gmail not configured** – Run the auth script with the scopes above and set `.env`.
- **Label not found** – Create the label in Gmail (e.g. "Meeting", "Pending").
- **Calendar / send failures** – Check `.env` and that the same OAuth token has Calendar and Gmail scopes.

Errors are stored in state (`error`, `extraction_error`, `conflict_summary`) and the workflow still proceeds to labeling where possible so the thread is tracked.
