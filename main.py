import json
import logging
import os
import re
import uuid

# Load .env so MEMORY_*, OPENAI_*, etc. are set when running via uvicorn
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field
from openai import OpenAI

from agents import execute_tool_by_name, get_tool_specs
from app.agents.zoey_agent import create_zoey_agent
from app.agents.ray_agent import create_ray_agent
from app.tools.memory import fetch_relevant_memories

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()


@app.on_event("startup")
def on_startup():
    """Log memory config so you can verify we're pointing to memory-v2."""
    from app.tools.memory import _get_memory_config
    cfg = _get_memory_config()
    if cfg["storage_key"]:
        logger.info("Memory API: %s (storage: %s)", cfg["url"], cfg["storage_name"])
    else:
        logger.info("Memory API: not configured (MEMORY_STORAGE_KEY empty)")


@app.exception_handler(HTTPException)
def http_exception_handler(request: Request, exc: HTTPException):
    """Return JSON body for HTTP errors so LibreChat can show the message."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"message": exc.detail, "type": "api_error", "code": "http_error"}},
    )


@app.exception_handler(Exception)
def unhandled_exception_handler(request: Request, exc: Exception):
    """Ensure every 500 has a JSON body and is logged."""
    logger.exception("Unhandled error in %s: %s", request.url.path, exc)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "message": str(exc),
                "type": "server_error",
                "code": "internal_error",
            }
        },
    )


class ChatRequest(BaseModel):
    prompt: str


class ZoeyChatRequest(BaseModel):
    prompt: str
    model: str | None = None


# OpenAI-compatible types for LibreChat custom endpoint
class OpenAIMessage(BaseModel):
    role: str
    content: str | None = None


class OpenAICompletionRequest(BaseModel):
    model: str | None = None
    messages: list[OpenAIMessage] = Field(default_factory=list)
    stream: bool = False


def _messages_to_prompt(messages: list[OpenAIMessage]) -> str:
    """Turn OpenAI-style messages into a single prompt for the agent."""
    parts = []
    for m in messages:
        role = m.role or "user"
        content = (m.content or "").strip()
        if content:
            parts.append(f"{role}: {content}")
    prompt = "\n\n".join(parts) if parts else ""
    prompt_lower = prompt.lower()
    last_user = _last_user_message(prompt)
    is_booking = "book" in last_user.lower()

    # Booking: user said "book me a meeting" (with or without details) — use book_meeting, do NOT create event
    if prompt and is_booking:
        prompt += "\n\n[User wants to BOOK a meeting (use an existing event type). Call book_meeting with the details they gave: event_name, date_time, invitee_name, invitee_email. If they gave all details, call book_meeting with those and reply that the booking is completed. Do NOT ask for event name/duration/location—that is for creating new event types, not booking.]"
    else:
        # Nudge 1: user explicitly asks to create/schedule an event (not book)
        event_keywords = (
            "schedule", "create a one-on-one", "one on one", "1:1", "set up a meeting",
            "create an event", "create me an event", "create a event", "create my event",
            "create event", "create one event", "i want to create", "want to create an event",
            "create meeting", "schedule a meeting",
        )
        last_is_new_event_request = _last_user_message_is_new_event_request(prompt, event_keywords)
        if prompt and last_is_new_event_request:
            prompt += "\n\n[The user is asking to create a NEW event. Ask for event name, duration, and location for this event; do not reuse details from earlier in the conversation. Only call create_event_one_on_one after they provide the details for this event.]"
        elif prompt and any(w in prompt_lower for w in event_keywords):
            prompt += "\n\n[Help create this one-on-one: if event name, duration, or location are missing, ask for them (or suggest e.g. 30 min, Zoom); then call create_event_one_on_one and confirm.]"

    # Nudge 2: user chose in person but did not give exact place — ask for exact location now
    if prompt and _chose_in_person_without_exact_place(prompt):
        prompt += "\n\n[The user chose in person; they did not give the exact place. In this reply you MUST ask for the exact location. Say exactly: 'Can you give the exact location for in-person?' (or very similar). Do not call create_event_one_on_one until they reply with the exact_location.]"
    # Nudge 3: user reply looks like event details (e.g. "Jim, 15 mins zoom") — call the tool (unless we need exact place per nudge 2)
    elif prompt and _looks_like_event_details(prompt):
        prompt += "\n\n[The user just gave event details (name, duration, location). Call create_event_one_on_one now with those details and confirm; do not ask the same questions again.]"

    return prompt


def _last_user_message_is_new_event_request(text: str, event_keywords: tuple[str, ...]) -> bool:
    """True if the last user message is asking to create/schedule an event (not providing details)."""
    last_user = _last_user_message(text)
    if not last_user:
        return False
    t = last_user.lower()
    if not any(w in t for w in event_keywords):
        return False
    # If the same message looks like event details (e.g. "Jim, 30 min zoom"), it's not a "new event" request
    return not _looks_like_event_details(text)


def _last_user_message(text: str) -> str:
    """Extract the last user/human message content from the prompt."""
    parts = text.split("\n\n")
    last_user = ""
    for p in parts:
        stripped = p.strip().lower()
        if stripped.startswith("user:") or stripped.startswith("human:"):
            last_user = p.split(":", 1)[-1].strip() if ":" in p else ""
    return last_user


def _chose_in_person_without_exact_place(text: str) -> bool:
    """True if the last user message said in person but did not give room, address, building, etc."""
    last_user = _last_user_message(text)
    if not last_user:
        return False
    t = last_user.lower()
    if "in person" not in t and "in-person" not in t:
        return False
    # Phrases that indicate they gave an exact place (only in this message)
    exact_place_keywords = (
        "room", "building", "floor", "address", "street", "lobby", "office",
        "conference room", "suite", "cafe", "cafeteria", "main hall", "block ",
        "rm ", "bldg", "blg ", "#", "number ", "no. ", "level ",
    )
    if any(kw in t for kw in exact_place_keywords):
        return False
    # Check for room/floor/level patterns (not duration like "45 mins")
    if re.search(r"room\s*\d+|floor\s*\d+|level\s*\d+|\d+[a-z]\b", t):
        return False
    return True


def _looks_like_event_details(text: str) -> bool:
    """True if the last user message looks like 'name, duration, location' (e.g. Jim, 15 mins zoom)."""
    last_user = _last_user_message(text)
    if not last_user or len(last_user) > 200:
        return False
    t = last_user.lower()
    # Has something like 15 min(s), 30 min, etc.
    has_duration = bool(re.search(r"\d+\s*min", t))
    # Has a location keyword
    has_location = any(loc in t for loc in ("zoom", "google meet", "meet", "phone", "in person", "in-person"))
    # Short enough to be a direct reply (name, duration, location)
    looks_like_reply = len(last_user) < 120 and (has_duration or has_location)
    return looks_like_reply and (has_duration or has_location)


def _get_openai_client() -> OpenAI:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        # Fail fast with a helpful error when the key is missing.
        raise HTTPException(status_code=500, detail="OPENAI_API_KEY is not set")
    return OpenAI(api_key=api_key)


@app.get("/health")
def health_check():
    """Return a simple health status response."""
    return {"status": "ok"}


@app.get("/scheduler-health")
def scheduler_health():
    """Check if the scheduler website (localhost:5174) is reachable."""
    from app.tools.scheduler import check_scheduler_connection

    ok, msg = check_scheduler_connection()
    return {"ok": ok, "message": msg}


@app.post("/agent/chat")
def chat(request: ChatRequest):
    """Minimal chat endpoint that forwards the prompt to OpenAI."""
    client = _get_openai_client()
    try:
        response = client.chat.completions.create(
            model="gpt-4o",  # Swap to another model if preferred.
            messages=[{"role": "user", "content": request.prompt}],
        )
        # Return the first choice text content.
        return {"reply": response.choices[0].message.content}
    except Exception as exc:  # Broad catch to relay useful error info.
        raise HTTPException(status_code=500, detail=str(exc))


def _agent_chat(request: ZoeyChatRequest, create_agent):
    """Shared chat loop for any agent."""
    agent = create_agent(model_override=request.model)
    client = _get_openai_client()

    system_content = agent.instructions
    user_content = request.prompt or ""

    # Ray: inject relevant memories so he always has recall context
    if agent.name == "ray-agent":
        memories = fetch_relevant_memories(user_content, k=5)
        if memories:
            system_content = system_content + "\n\n[Relevant memories from your memory system (use these when answering):\n" + memories + "]"
            logger.info("Ray memory: injected %d memories", len(memories.split("\n")))
        else:
            logger.info("Ray memory: no memories found or memory API not reached (check MEMORY_API_URL, MEMORY_STORAGE_KEY)")
        if "remember" in user_content.lower():
            user_content = user_content + "\n\n[Important: the user wants you to remember something. Call memory_add with the fact they shared so it is stored for future conversations.]"

    messages = [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]
    tools = get_tool_specs(agent.tools)
    # Display names (zoey, ray) are never sent to OpenAI. Use real model ID.
    if agent.model and agent.model not in ("zoey", "ray") and agent.model.startswith("gpt-"):
        model = agent.model
    else:
        model = os.getenv("ZOEY_OPENAI_MODEL", "gpt-4o-mini")

    try:
        max_rounds = 5
        for _ in range(max_rounds):
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
            )
            msg = response.choices[0].message

            if not getattr(msg, "tool_calls", None):
                return {"reply": (msg.content or "").strip() or "Done."}

            # Append assistant message with tool_calls
            messages.append(
                {
                    "role": "assistant",
                    "content": msg.content or "",
                    "tool_calls": [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": call.function.name,
                                "arguments": call.function.arguments,
                            },
                        }
                        for call in msg.tool_calls
                    ],
                }
            )

            for call in msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                logger.info("Tool call: %s %s", call.function.name, args)
                try:
                    result = execute_tool_by_name(agent.tools, call.function.name, args)
                except Exception as tool_err:
                    logger.exception("Tool %s failed", call.function.name)
                    result = f"Error: {tool_err!s}"
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": str(result),
                    }
                )

        return {"reply": "Stopped after several steps. Please try a shorter request."}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/agent/zoey/chat")
def zoey_chat(request: ZoeyChatRequest):
    """Chat with the Zoey agent."""
    return _agent_chat(request, create_zoey_agent)


@app.post("/agent/ray/chat")
def ray_chat(request: ZoeyChatRequest):
    """Chat with the Ray agent."""
    return _agent_chat(request, create_ray_agent)


# ---- OpenAI-compatible routes for LibreChat ----

def _stream_completion_sse(content: str, chat_id: str):
    """Yield OpenAI-compatible SSE chunks so LibreChat shows the reply and finishes."""
    yield f"data: {json.dumps({'id': chat_id, 'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {'role': 'assistant'}, 'finish_reason': None}]})}\n\n"
    if content:
        words = content.split(" ")
        for i, word in enumerate(words):
            piece = word + (" " if i < len(words) - 1 else "")
            yield f"data: {json.dumps({'id': chat_id, 'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {'content': piece}, 'finish_reason': None}]})}\n\n"
    yield f"data: {json.dumps({'id': chat_id, 'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}], 'usage': {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}})}\n\n"
    yield "data: [DONE]\n\n"


@app.get("/v1/models")
def openai_list_models():
    """Return a minimal model list so LibreChat doesn't 404 when fetching models."""
    return {
        "object": "list",
        "data": [
            {"id": "zoey", "object": "model", "created": 0, "owned_by": "ai-agents-lite"},
            {"id": "ray", "object": "model", "created": 0, "owned_by": "ai-agents-lite"},
        ],
    }


@app.post("/v1/chat/completions")
def openai_chat_completions(request: OpenAICompletionRequest):
    """OpenAI-compatible chat completions for LibreChat. Routes to Zoey or Ray by model."""
    try:
        prompt = _messages_to_prompt(request.messages)
        if not prompt:
            raise HTTPException(status_code=400, detail="messages cannot be empty")
        # Ray: if user said "create a message", force email mode—never schedule
        if (request.model or "").strip().lower() == "ray":
            if "create a message" in prompt.lower() or "create me a message" in prompt.lower():
                prompt += "\n\n[CRITICAL: User said 'create a message'. You are composing an EMAIL. Do NOT call add_google_event. Compose the email draft. Do NOT schedule.]"
        chat_request = ZoeyChatRequest(prompt=prompt, model=request.model)
        if (request.model or "").strip().lower() == "ray":
            result = ray_chat(chat_request)
        else:
            result = zoey_chat(chat_request)
        content = result["reply"] or ""
        chat_id = f"chatcmpl-{uuid.uuid4().hex[:24]}"

        if request.stream:
            return StreamingResponse(
                _stream_completion_sse(content, chat_id),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
            )
        return {
            "id": chat_id,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Agent error: {exc!s}",
        )
