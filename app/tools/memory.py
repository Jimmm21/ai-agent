"""Forward memory tool calls to the memory machine's API (POST /tools/execute). No logic here—tools run on the memory machine."""

import json
import logging
import os
import urllib.error
import urllib.request

from agents import function_tool

log = logging.getLogger(__name__)


def _get_config():
    return {
        "url": os.getenv("MEMORY_API_URL", "").rstrip("/"),
        "storage_name": os.getenv("MEMORY_STORAGE_NAME", "ray"),
        "storage_key": os.getenv("MEMORY_STORAGE_KEY", ""),
    }


def _call_memory_machine_tool(tool: str, arguments: dict) -> str:
    """Call the memory machine's POST /tools/execute. Returns result string or raises."""
    cfg = _get_config()
    if not cfg["url"]:
        raise RuntimeError("MEMORY_API_URL not set")
    if not cfg["storage_key"]:
        raise RuntimeError("MEMORY_STORAGE_KEY not set")
    url = cfg["url"] + "/tools/execute"
    headers = {
        "Content-Type": "application/json",
        "X-Storage-Name": cfg["storage_name"],
        "X-Storage-Key": cfg["storage_key"],
    }
    body = json.dumps({"tool": tool, "arguments": arguments}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        resp = urllib.request.urlopen(req, timeout=15)
        out = json.loads(resp.read().decode())
        return out.get("result", "")
    except urllib.error.HTTPError as e:
        try:
            err = e.read().decode()
        except Exception:
            err = e.reason or str(e.code)
        raise RuntimeError(f"Memory machine error {e.code}: {err}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Memory machine unreachable: {e.reason}")


@function_tool
def memory_search(query: str, k: int = 5) -> str:
    """Search stored memories by meaning (semantic search). Use this to recall what you know about the user or topic before answering. query: natural language question or topic; k: max number of results (default 5)."""
    cfg = _get_config()
    if not cfg["storage_key"]:
        return "Memory system not configured (MEMORY_STORAGE_KEY missing)."
    query = (query or "").strip()
    if not query:
        return "Provide a non-empty query."
    try:
        return _call_memory_machine_tool("memory_search", {"query": query, "k": k})
    except Exception as e:
        log.warning("memory_search failed: %s", e)
        return f"Could not search memories: {e!s}"


@function_tool
def memory_add(content: str, metadata: str = "") -> str:
    """Store a new memory (something to remember for later). Use when the user asks you to remember something or shares important info (name, preferences, facts). content: short factual sentence; metadata: optional JSON string for extra context (e.g. \"{\\\"topic\\\": \\\"user_prefs\\\"}\")."""
    cfg = _get_config()
    if not cfg["storage_key"]:
        return "Memory system not configured (MEMORY_STORAGE_KEY missing)."
    content = (content or "").strip()
    if not content:
        return "Provide non-empty content to store."
    meta = {}
    if (metadata or "").strip():
        try:
            meta = json.loads(metadata)
        except json.JSONDecodeError:
            meta = {"note": metadata[:200]}
    try:
        return _call_memory_machine_tool("memory_add", {"content": content, "metadata": meta})
    except Exception as e:
        log.warning("memory_add failed: %s", e)
        return f"Could not store memory: {e!s}"


@function_tool
def memory_delete(query: str) -> str:
    """Delete memories that match the given description. Use when the user corrects or updates info (e.g. name change from Vincent to Jim)—delete the old memory so it is removed. query: short description of what to remove (e.g. \"user's name is Vincent\", \"user name Vincent\")."""
    cfg = _get_config()
    if not cfg["storage_key"]:
        return "Memory system not configured (MEMORY_STORAGE_KEY missing)."
    query = (query or "").strip()
    if not query:
        return "Provide a non-empty description of the memory to delete."
    try:
        return _call_memory_machine_tool("memory_delete", {"query": query})
    except Exception as e:
        log.warning("memory_delete failed: %s", e)
        return f"Could not delete memory: {e!s}"


def fetch_relevant_memories(query: str, k: int = 5) -> str:
    """Ask the memory machine for relevant memories (inject into Ray's context)."""
    cfg = _get_config()
    if not (query or "").strip() or not cfg["storage_key"]:
        return ""
    try:
        return _call_memory_machine_tool("memory_search", {"query": (query or "").strip()[:500], "k": k})
    except Exception as e:
        log.warning("fetch_relevant_memories failed: %s", e)
        return ""


def memory_available() -> bool:
    """True if memory machine is configured and /tools/execute is reachable."""
    cfg = _get_config()
    if not cfg["storage_key"] or not cfg["url"]:
        return False
    try:
        _call_memory_machine_tool("memory_search", {"query": "test", "k": 1})
        return True
    except Exception:
        return False


def _get_memory_config():
    """For startup log in main.py."""
    return _get_config()
