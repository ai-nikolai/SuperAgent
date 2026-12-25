"""Chat/session management on top of the mini-code NDJSON protocol.

A :class:`Chat` is one SuperAgent conversation backed by one long-lived
``mini-code --protocol`` process (local or over SSH).  The chat keeps a
canonical transcript and state snapshot so SSE clients can attach, disconnect
and reconnect without losing anything.  If the transport dies unexpectedly
(SSH drop, remote reboot, ...), the chat automatically restarts it with
``--restore-session <id>`` - conversations are persisted remotely by
mini-code after every turn, so reconnecting resumes where the user left off.
"""
from __future__ import annotations

import concurrent.futures
import copy
import json
import os
import queue
import re
import threading
import time
import uuid
from collections import deque

from . import __version__
from . import config as config_mod
from . import hosts as hosts_mod
from .protocol import ProtocolConnection, TransportError


class ChatError(RuntimeError):
    pass


class NotFoundError(ChatError):
    pass


# User messages the agent loop injects internally (planning, compaction,
# image notes).  They are hidden from the visible transcript.
_INTERNAL_USER_PREFIXES = (
    "Current plan for the goal (from CURRENT_PLAN.md):",
    "Recovery plan for the goal:",
    "Plan completion summary (from CURRENT_PLAN.md):",
    "Plan verification (from CURRENT_PLAN.md):",
    "Plan verification (open-plan):",
    "Image read from the task:",
    "Here is a summary of our earlier conversation so far:",
    "The current goal / latest user instruction (from CURRENT_GOAL.md):",
    "Your open-plan document (from .mini/PLAN.md):",
)

_NOISY_INFO_PREFIXES = (
    "Saved usage to:",
    "LLM seems to have to an end of the task.",
    "Continuing with LLM calls until no more tool calls.",
    "Saved session to ",
    "LLM is trying to call ",
)


def _collapse(text, limit=80):
    one = " ".join(str(text or "").split())
    if len(one) > limit:
        return one[: limit - 1].rstrip() + "\u2026"
    return one


def _is_internal_user_message(text):
    if not isinstance(text, str):
        return False
    stripped = text.lstrip()
    return any(stripped.startswith(prefix)
               for prefix in _INTERNAL_USER_PREFIXES)


def _public_options(options):
    """Copy of chat options with secret API keys redacted."""
    result = copy.deepcopy(options or {})
    key = result.pop("api_key", "")
    if key:
        result["api_key_present"] = True
    return result


def _tool_result_ok(result):
    text = "" if result is None else str(result)
    return not text.startswith(("Error", "User denied", "Command refused",
                                "Refused"))


class Chat:
    """One conversation and its protocol process."""

    def __init__(self, manager, chat_id, host_id, workdir, options,
                 resume_session=None, provider_id=None):
        self.manager = manager
        self.id = chat_id
        self.host_id = host_id
        self.workdir = workdir
        self.options = dict(options or {})
        self.resume_session = resume_session or None
        self.mini_session_id = resume_session or None
        self.provider_id = provider_id or None
        self.created_at = time.time()
        self.title = ""

        self.lock = threading.RLock()
        self.connection = None
        self.closed = False
        self.connected = False
        self.busy = False
        self.paused = False
        self.status = None
        self.streaming = {"active": False, "content": "", "reasoning": ""}
        self.state = {}
        self.transcript = []
        self.queued = []
        self.pending = {}
        self.last_usage = None
        self.logs = deque(maxlen=300)
        self.transport = {"status": "connecting",
                          "message": "Starting mini-code\u2026"}
        self.subscribers = set()
        self.waiters = {}
        self._seq = 0
        self._tool_entries = {}
        self._saw_shutdown = False

        # startup / reconnect bookkeeping
        self._starting = False
        self._start_exit = None
        self._ready_event = threading.Event()
        self._exited_event = threading.Event()
        self._attempt_lost = threading.Event()
        self._reconnecting = False
        self._reconnect_generation = 0
        self.start_error = None
        self._version = None

    # -- entry helpers -----------------------------------------------------

    def _new_entry_id(self):
        self._seq += 1
        return f"e{self._seq}"

    def _entry_message(self, role, content, reasoning=None, interrupted=False,
                       created_at=None):
        entry = {
            "id": self._new_entry_id(),
            "type": "message",
            "role": role,
            "content": content or "",
            "created_at": time.time() if created_at is None else created_at,
        }
        if reasoning:
            entry["reasoning"] = reasoning
        if interrupted:
            entry["interrupted"] = True
        return entry

    def _entry_tool(self, call_id, name, params):
        return {
            "id": self._new_entry_id(),
            "type": "tool",
            "call_id": call_id,
            "name": name or "tool",
            "params": params if isinstance(params, dict) else {},
            "status": "running",
            "result": "",
            "created_at": time.time(),
        }

    def _entry_notice(self, level, message):
        return {
            "id": self._new_entry_id(),
            "type": "notice",
            "level": level or "info",
            "message": str(message),
            "created_at": time.time(),
        }

    def _entry_panel(self, panel, title, lines):
        return {
            "id": self._new_entry_id(),
            "type": "panel",
            "panel": panel or "box",
            "title": title or "",
            "lines": [str(line) for line in (lines or [])],
            "created_at": time.time(),
        }

    def _convert_transcript_locked(self, raw_messages):
        """Turn mini-code's raw message list into UI transcript entries."""
        entries = []
        tools_by_id = {}
        for message in raw_messages or []:
            if not isinstance(message, dict):
                continue
            role = message.get("role")
            content = message.get("content") or ""
            if role == "user":
                if _is_internal_user_message(content):
                    continue
                if not str(content).strip():
                    continue
                entries.append(self._entry_message(
                    "user", content,
                    created_at=message.get("created_at")
                    or message.get("timestamp") or 0))
            elif role == "assistant":
                reasoning = message.get("reasoning_content") or None
                calls = message.get("tool_calls") or []
                if str(content).strip() or reasoning:
                    entries.append(self._entry_message(
                        "assistant", content, reasoning=reasoning,
                        created_at=message.get("created_at")
                        or message.get("timestamp") or 0))
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    call_id = call.get("id") or self._new_entry_id()
                    entry = self._entry_tool(
                        call_id, call.get("name", "tool"),
                        call.get("arguments") or {})
                    entry["status"] = "done"
                    entries.append(entry)
                    tools_by_id[call_id] = entry
            elif role == "tool":
                call_id = message.get("tool_call_id") or ""
                result = message.get("content") or ""
                entry = tools_by_id.get(call_id)
                if entry is None:
                    entry = self._entry_tool(call_id, "tool", {})
                    entries.append(entry)
                    tools_by_id[call_id] = entry
                entry["result"] = result
                entry["status"] = "ok" if _tool_result_ok(result) else "error"
        self._tool_entries = tools_by_id
        return entries

    def _update_title_locked(self):
        for entry in self.transcript:
            if entry.get("type") == "message" and entry.get("role") == "user":
                text = _collapse(entry.get("content"), 70)
                if text:
                    self.title = text
                    return
        self.title = self.title or "New session"

    # -- snapshots / subscriptions ----------------------------------------

    def _snapshot_locked(self):
        return {
            "id": self.id,
            "host_id": self.host_id,
            "mini_session_id": self.mini_session_id,
            "resume_session": self.resume_session,
            "provider_id": self.provider_id,
            "title": self.title or "New session",
            "workdir": self.workdir,
            "options": _public_options(self.options),
            "created_at": self.created_at,
            "state": copy.deepcopy(self.state),
            "transcript": list(self.transcript),
            "queued": copy.deepcopy(self.queued),
            "busy": self.busy,
            "paused": self.paused,
            "status": copy.deepcopy(self.status),
            "streaming": dict(self.streaming),
            "pending": [copy.deepcopy(p) for p in self.pending.values()],
            "connected": self.connected,
            "transport": dict(self.transport),
            "last_usage": copy.deepcopy(self.last_usage),
            "logs": list(self.logs)[-80:],
            "version": self._version,
            "closed": self.closed,
        }

    def snapshot(self):
        with self.lock:
            return self._snapshot_locked()

    def summary(self):
        with self.lock:
            return {
                "id": self.id,
                "host_id": self.host_id,
                "mini_session_id": self.mini_session_id,
                "provider_id": self.provider_id,
                "title": self.title or "New session",
                "workdir": self.workdir,
                "busy": self.busy,
                "paused": self.paused,
                "connected": self.connected,
                "transport": dict(self.transport),
                "created_at": self.created_at,
                "options": _public_options(self.options),
            }

    def subscribe(self):
        inbox = queue.Queue()
        with self.lock:
            snapshot = self._snapshot_locked()
            self.subscribers.add(inbox)
        return inbox, snapshot

    def unsubscribe(self, inbox):
        with self.lock:
            self.subscribers.discard(inbox)

    def _broadcast_locked(self, event):
        for inbox in list(self.subscribers):
            try:
                inbox.put_nowait(event)
            except Exception:
                pass

    def _broadcast(self, event):
        with self.lock:
            self._broadcast_locked(event)

    def _emit_transport_locked(self, status, message="", detail=""):
        self.transport = {"status": status, "message": message,
                          "detail": detail or ""}
        self._broadcast_locked({
            "type": "transport",
            "status": status,
            "message": message,
            "detail": detail or "",
        })

    # -- lifecycle ---------------------------------------------------------

    def start(self, timeout=12.0):
        with self.lock:
            self._starting = True
            self._start_exit = None
            self._exited_event.clear()
            self._ready_event.clear()
        try:
            spec = self.manager.spawn_spec_for(self)
            connection = ProtocolConnection(spec, self._handle_event,
                                            self._handle_exit)
            connection.start()
        except Exception as exc:
            with self.lock:
                self._starting = False
                self.connected = False
                self._emit_transport_locked("error", str(exc))
                self.start_error = str(exc)
            raise ChatError(str(exc)) from exc
        with self.lock:
            self.connection = connection
            self._broadcast_locked({
                "type": "transport",
                "status": "connecting",
                "message": "Starting mini-code\u2026",
                "detail": "",
            })
        deadline = time.time() + max(float(timeout or 0), 0.1)
        while time.time() < deadline:
            if self._ready_event.wait(0.1):
                break
            if self._exited_event.is_set():
                break
        with self.lock:
            self._starting = False
            if self._ready_event.is_set():
                return True
            if self._exited_event.is_set():
                detail = self.start_error or self.transport.get("detail") or ""
                self.closed = True
                try:
                    connection.close(graceful=False)
                except Exception:
                    pass
                message = "mini-code exited before starting"
                if detail:
                    message += f": {detail}"
                self._emit_transport_locked("error", message, detail)
                raise ChatError(message)
        # Still running but slow (for example SSH handshake): let SSE deliver
        # the ready event when it arrives.
        return True

    def _handle_exit(self, code, stderr_tail):
        if stderr_tail:
            for line in stderr_tail.splitlines()[-12:]:
                if line.strip():
                    self.logs.append({"level": "stderr",
                                      "message": line.strip()})
        with self.lock:
            self.connected = False
            self._fail_waiters_locked("connection lost")
            if self._starting:
                self.start_error = stderr_tail.strip()[-500:] if stderr_tail else (
                    f"process exited with code {code}")
                self._exited_event.set()
                return
            if self.closed:
                self._emit_transport_locked("closed", "Session closed.")
                return
            if self._reconnecting:
                if stderr_tail.strip():
                    self.transport["detail"] = stderr_tail.strip()[-500:]
                self._attempt_lost.set()
                return
            if self._saw_shutdown and code in (0, None):
                self._emit_transport_locked("closed", "Session ended.")
                return
            detail = stderr_tail.strip()[-500:] if stderr_tail else ""
            if code not in (0, None):
                detail = (detail + f" (exit {code})").strip()
            self._begin_reconnect_locked(detail)

    def _begin_reconnect_locked(self, detail=""):
        if self._reconnecting or self.closed:
            return
        self._reconnecting = True
        self._reconnect_generation += 1
        generation = self._reconnect_generation
        self._attempt_lost.clear()
        self._emit_transport_locked(
            "reconnecting",
            "Connection lost; reconnecting\u2026",
            detail,
        )
        thread = threading.Thread(
            target=self._reconnect_loop, args=(generation,),
            name=f"superagent-reconnect-{self.id[:6]}", daemon=True)
        thread.start()

    def _reconnect_loop(self, generation):
        delays = [0.4, 0.8, 1.5, 3.0, 5.0, 8.0]
        last_error = self.transport.get("detail") or ""
        for attempt in range(1, len(delays) + 1):
            if self.closed or generation != self._reconnect_generation:
                return
            with self.lock:
                if self.closed:
                    return
                self._ready_event.clear()
                self._attempt_lost.clear()
                self._emit_transport_locked(
                    "reconnecting",
                    f"Reconnecting (attempt {attempt}/{len(delays)})\u2026",
                    last_error,
                )
            connection = None
            try:
                spec = self.manager.spawn_spec_for(self, reconnect=True)
                connection = ProtocolConnection(
                    spec, self._handle_event, self._handle_exit)
                connection.start()
                with self.lock:
                    if self.closed or generation != self._reconnect_generation:
                        try:
                            connection.close(graceful=False)
                        except Exception:
                            pass
                        return
                    self.connection = connection
                deadline = time.time() + 14.0
                ready = False
                while time.time() < deadline:
                    if self.closed:
                        return
                    if self._ready_event.wait(0.15):
                        ready = True
                        break
                    if self._attempt_lost.is_set():
                        break
                    if connection is not None and not connection.is_running():
                        break
                if ready:
                    with self.lock:
                        if generation == self._reconnect_generation:
                            self._reconnecting = False
                    return
                if connection is not None and connection.is_running():
                    try:
                        connection.close(graceful=False)
                    except Exception:
                        pass
                last_error = (connection.stderr_tail().strip()[-400:]
                              if connection is not None else "") or last_error
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                if connection is not None:
                    try:
                        connection.close(graceful=False)
                    except Exception:
                        pass
            # Wait before the next attempt, waking on close.
            delay = delays[attempt - 1]
            end = time.time() + delay
            while time.time() < end:
                if self.closed or generation != self._reconnect_generation:
                    return
                time.sleep(0.1)
        with self.lock:
            if generation != self._reconnect_generation:
                return
            self._reconnecting = False
            self.connected = False
            self._emit_transport_locked(
                "disconnected",
                "Could not reconnect to mini-code.",
                last_error,
            )

    def reconnect_now(self):
        with self.lock:
            if self.closed:
                raise ChatError("chat is closed")
            if self.connected:
                return
            self._reconnect_generation += 1
            self._reconnecting = True
            generation = self._reconnect_generation
            self._attempt_lost.clear()
            self._emit_transport_locked(
                "reconnecting", "Reconnecting\u2026",
                self.transport.get("detail") or "")
        threading.Thread(
            target=self._reconnect_loop, args=(generation,),
            name=f"superagent-reconnect-{self.id[:6]}", daemon=True).start()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self._reconnect_generation += 1
            self._reconnecting = False
            connection = self.connection
            self.connection = None
            self.connected = False
            self._fail_waiters_locked("chat closed")
            self._emit_transport_locked("closed", "Session closed.")
        if connection is not None:
            try:
                if connection.is_running():
                    connection.command("quit", command_id="close")
            except Exception:
                pass
            connection.close(graceful=True)

    # -- requests to mini-code --------------------------------------------

    def _fail_waiters_locked(self, reason):
        for future in list(self.waiters.values()):
            if not future.done():
                future.set_exception(ChatError(reason))
        self.waiters.clear()

    def _connection_locked(self):
        if self.closed:
            raise ChatError("chat is closed")
        connection = self.connection
        if connection is None or not connection.is_running():
            raise ChatError("not connected to mini-code")
        return connection

    def send_prompt(self, text):
        if not isinstance(text, str):
            raise ChatError("prompt must be text")
        with self.lock:
            connection = self._connection_locked()
            message_id = uuid.uuid4().hex[:12]
            try:
                connection.prompt(text, message_id=message_id)
            except TransportError as exc:
                raise ChatError(str(exc)) from exc
            if self.busy:
                self.queued.append({
                    "id": message_id,
                    "text": text,
                    "created_at": time.time(),
                })
                self._broadcast_locked({
                    "type": "queue.updated",
                    "queued": copy.deepcopy(self.queued),
                })
                return {"id": message_id, "queued": True}
            return {"id": message_id, "queued": False}

    def send_cancel(self):
        with self.lock:
            connection = self._connection_locked()
            pending_ids = list(self.pending.keys())
            self.pending.clear()
            try:
                connection.cancel()
            except TransportError as exc:
                raise ChatError(str(exc)) from exc
            for request_id in pending_ids:
                self._broadcast_locked({"type": "request.resolved",
                                        "id": request_id})
            return {"ok": True}

    def respond(self, request_id, value):
        if not request_id:
            raise ChatError("request_id is required")
        with self.lock:
            connection = self._connection_locked()
            pending = self.pending.pop(request_id, None)
            try:
                connection.respond(request_id, value)
            except TransportError as exc:
                raise ChatError(str(exc)) from exc
            if pending is not None:
                self._broadcast_locked({"type": "request.resolved",
                                        "id": request_id})
            return {"ok": True}

    def command(self, command, timeout=25.0, **fields):
        with self.lock:
            connection = self._connection_locked()
            command_id = uuid.uuid4().hex[:12]
            future = concurrent.futures.Future()
            self.waiters[command_id] = future
            try:
                connection.command(command, command_id=command_id, **fields)
            except TransportError as exc:
                self.waiters.pop(command_id, None)
                raise ChatError(str(exc)) from exc
        try:
            result = future.result(timeout=timeout)
        except concurrent.futures.TimeoutError as exc:
            with self.lock:
                self.waiters.pop(command_id, None)
            raise ChatError(f"command {command!r} timed out") from exc
        if not isinstance(result, dict):
            raise ChatError(f"command {command!r} returned no result")
        if result.get("ok") is False:
            raise ChatError(result.get("error") or f"command {command!r} failed")
        return result

    def refresh_state(self):
        result = self.command("state")
        state = result.get("state")
        if isinstance(state, dict):
            with self.lock:
                self.state = copy.deepcopy(state)
                self._broadcast_locked({"type": "state", "state": state})
            return state
        with self.lock:
            return copy.deepcopy(self.state)

    def get_settings(self):
        result = self.command("settings.list")
        return result.get("settings", [])

    def wait_until_paused(self, timeout=300.0):
        """Wait for the active turn to reach its next pause point."""
        deadline = time.time() + max(float(timeout or 0), 0.1)
        while time.time() < deadline:
            with self.lock:
                if self.paused:
                    return True
                if self.closed or not self.busy:
                    return False
            time.sleep(0.05)
        return False

    def set_settings(self, changes):
        if not isinstance(changes, dict) or not changes:
            raise ChatError("no changes provided")
        paused_here = False
        with self.lock:
            busy = self.busy
            already_paused = self.paused
        if busy and not already_paused:
            result = self.command("pause", timeout=10.0)
            state = str(result.get("state") or "")
            if state == "pausing":
                paused_here = self.wait_until_paused()
            elif state == "paused":
                paused_here = True
        try:
            result = self.command("settings.set", changes=changes)
        finally:
            if paused_here:
                try:
                    self.command("resume", timeout=10.0)
                except Exception:
                    pass
        with self.lock:
            return {"ok": True, "state": copy.deepcopy(self.state)}

    # -- protocol event handling ------------------------------------------

    def _handle_event(self, event):
        mtype = event.get("type")
        with self.lock:
            if mtype == "ready":
                self._handle_ready_locked(event)
            elif mtype == "user.message":
                content = event.get("content") or ""
                if content:
                    self.transcript.append(self._entry_message("user", content))
                    self._update_title_locked()
                self._broadcast_locked(event)
            elif mtype == "turn.start":
                self.busy = True
                self.status = None
                self.streaming = {"active": False, "content": "",
                                  "reasoning": ""}
                self._broadcast_locked(event)
            elif mtype == "assistant.delta":
                text = event.get("text") or ""
                if text:
                    self.streaming["active"] = True
                    self.streaming["content"] = (
                        self.streaming.get("content", "") + text)
                self._broadcast_locked(event)
            elif mtype == "reasoning.delta":
                text = event.get("text") or ""
                if text:
                    self.streaming["active"] = True
                    self.streaming["reasoning"] = (
                        self.streaming.get("reasoning", "") + text)
                self._broadcast_locked(event)
            elif mtype == "assistant.message":
                content = event.get("content") or ""
                reasoning = event.get("reasoning_content")
                if not reasoning:
                    reasoning = self.streaming.get("reasoning") or None
                if content.strip() or reasoning:
                    entry = self._entry_message(
                        "assistant", content, reasoning=reasoning)
                    self.transcript.append(entry)
                self.streaming = {"active": False, "content": "",
                                  "reasoning": ""}
                self.status = None
                self._broadcast_locked(event)
            elif mtype == "tool.start":
                # Older mini-code builds did not emit assistant.message for a
                # reasoning-only tool step; keep that thought readable.
                if (self.streaming.get("content")
                        or self.streaming.get("reasoning")):
                    self.transcript.append(self._entry_message(
                        "assistant", self.streaming.get("content") or "",
                        reasoning=self.streaming.get("reasoning") or None))
                    self.streaming = {"active": False, "content": "",
                                      "reasoning": ""}
                call_id = event.get("call_id") or self._new_entry_id()
                entry = self._entry_tool(
                    call_id, event.get("name"), event.get("params") or {})
                self.transcript.append(entry)
                self._tool_entries[call_id] = entry
                self._broadcast_locked(event)
            elif mtype == "tool.end":
                call_id = event.get("call_id") or ""
                entry = self._tool_entries.get(call_id)
                result = event.get("result")
                if result is None:
                    result = ""
                if entry is None:
                    entry = self._entry_tool(
                        call_id, event.get("name"), event.get("params") or {})
                    self.transcript.append(entry)
                    self._tool_entries[call_id] = entry
                if event.get("cancelled"):
                    status = "cancelled"
                elif event.get("ok"):
                    status = "ok"
                else:
                    status = "error"
                entry["status"] = status
                entry["result"] = str(result)
                entry["duration"] = event.get("duration")
                self._broadcast_locked(event)
            elif mtype == "permission.request":
                request = dict(event)
                request["kind"] = "permission"
                self.pending[request["id"]] = request
                self._broadcast_locked(event)
            elif mtype == "choice.request":
                request = dict(event)
                request["kind"] = "choice"
                self.pending[request["id"]] = request
                self._broadcast_locked(event)
            elif mtype == "input.request":
                request = dict(event)
                request["kind"] = "input"
                self.pending[request["id"]] = request
                self._broadcast_locked(event)
            elif mtype == "status":
                self.status = {
                    "kind": event.get("kind"),
                    "active": bool(event.get("active")),
                    "message": event.get("message") or "",
                    "tool": event.get("tool"),
                }
                self._broadcast_locked(event)
            elif mtype == "note":
                message = str(event.get("message") or "")
                level = event.get("level") or "info"
                noisy = any(message.startswith(p)
                            for p in _NOISY_INFO_PREFIXES)
                if not (noisy and level == "info"):
                    self.logs.append({"level": level, "message": message})
                if level in ("warn", "error", "ok") and not noisy:
                    self.transcript.append(self._entry_notice(level, message))
                self._broadcast_locked(event)
            elif mtype == "panel":
                self.transcript.append(self._entry_panel(
                    event.get("panel"), event.get("title"),
                    event.get("lines")))
                self._broadcast_locked(event)
            elif mtype == "usage":
                self.last_usage = {
                    "usage": copy.deepcopy(event.get("usage") or {}),
                    "llm_calls": event.get("llm_calls"),
                }
                self._broadcast_locked(event)
            elif mtype == "state":
                state = event.get("state")
                if isinstance(state, dict):
                    self.state = copy.deepcopy(state)
                    if "busy" in state:
                        self.busy = bool(state.get("busy"))
                self._broadcast_locked(event)
            elif mtype == "paused":
                self.paused = True
                state = event.get("state")
                if isinstance(state, dict):
                    self.state = copy.deepcopy(state)
                self._broadcast_locked(event)
            elif mtype == "resumed":
                self.paused = False
                state = event.get("state")
                if isinstance(state, dict):
                    self.state = copy.deepcopy(state)
                self._broadcast_locked(event)
            elif mtype == "turn.end":
                self.paused = False
                cancelled = bool(event.get("cancelled"))
                if self.streaming.get("content") or self.streaming.get("reasoning"):
                    entry = self._entry_message(
                        "assistant",
                        self.streaming.get("content") or "",
                        reasoning=self.streaming.get("reasoning") or None,
                        interrupted=True)
                    self.transcript.append(entry)
                self.streaming = {"active": False, "content": "",
                                  "reasoning": ""}
                self.busy = False
                self.status = None
                if self.pending:
                    self.pending.clear()
                self._broadcast_locked(event)
            elif mtype == "result":
                command_id = event.get("id")
                future = self.waiters.pop(command_id, None)
                if future is not None and not future.done():
                    future.set_result(event)
            elif mtype == "ack":
                message_id = str(event.get("id") or "")
                if message_id:
                    remaining = [item for item in self.queued
                                 if str(item.get("id")) != message_id]
                    if len(remaining) != len(self.queued):
                        self.queued = remaining
                        self._broadcast_locked({
                            "type": "queue.updated",
                            "queued": copy.deepcopy(self.queued),
                        })
            elif mtype in ("pong", "farewell"):
                # Acknowledgements and the farewell summary are not needed by
                # the live transcript; keep shutdown for connection lifecycle.
                if mtype == "farewell":
                    self.logs.append({"level": "info",
                                      "message": "Session finished."})
            elif mtype == "shutdown":
                self._saw_shutdown = True
                self._broadcast_locked(event)
            elif mtype == "error":
                message = str(event.get("message") or "protocol error")
                self.transcript.append(self._entry_notice("error", message))
                self._broadcast_locked(event)
            elif mtype in ("history.list", "history.detail", "tool.detail"):
                self._broadcast_locked(event)
            else:
                self._broadcast_locked(event)

    def _handle_ready_locked(self, event):
        self.connected = True
        self.paused = False
        self._reconnecting = False
        self._version = event.get("version")
        self.mini_session_id = event.get("session_id") or self.mini_session_id
        state = event.get("state")
        if isinstance(state, dict):
            self.state = copy.deepcopy(state)
            self.busy = bool(state.get("busy"))
        else:
            self.busy = False
        raw = event.get("transcript") or []
        self.transcript = self._convert_transcript_locked(raw)
        self._update_title_locked()
        try:
            self.manager.remember_session(self)
        except Exception:
            pass
        self.streaming = {"active": False, "content": "", "reasoning": ""}
        self.status = None
        self.pending = {}
        self.queued = []
        self._saw_shutdown = False
        self.transport = {"status": "connected", "message": "", "detail": ""}
        self._ready_event.set()
        # Broadcast a ready event containing the canonical snapshot pieces so
        # the UI can replace its local transcript atomically.
        self._broadcast_locked({
            "type": "ready",
            "session_id": self.mini_session_id,
            "version": self._version,
            "restored": bool(event.get("restored")),
            "state": copy.deepcopy(self.state),
            "transcript": list(self.transcript),
            "queued": list(self.queued),
            "busy": self.busy,
            "transport": dict(self.transport),
            "title": self.title or "New session",
        })
        # Notify manager so sidebars refresh session lists.
        self.manager.chat_updated(self)


class Manager:
    """Owns config, hosts and live chats for one SuperAgent server process."""

    def __init__(self, config=None):
        self._lock = threading.RLock()
        self.config = config if config is not None else config_mod.load_config()
        self.chats = {}
        self._hosts_mod = hosts_mod

    # -- config / hosts ----------------------------------------------------

    def save_config(self):
        with self._lock:
            config_mod.save_config(self.config)

    # -- session cache -----------------------------------------------------

    @staticmethod
    def _session_record_path(host_id, session_id):
        safe_host = "".join(ch for ch in str(host_id or "local")
                            if ch.isalnum() or ch in "-_") or "local"
        safe_session = "".join(ch for ch in str(session_id or "")
                               if ch.isalnum() or ch in "-_")
        if not safe_session:
            return None
        return os.path.join(config_mod.sessions_cache_dir(), safe_host,
                            f"{safe_session}.json")

    def remember_session(self, chat):
        """Persist a session record under the cache dir and mark it as last.

        mini-code owns the transcript (``~/.cache/mini/sessions``); this is
        SuperAgent's own note of the session so a new install - a fresh webview
        with empty localStorage - or a restarted server can put the user back
        into the session they were in, with the options it was opened with.
        """
        session_id = getattr(chat, "mini_session_id", None)
        if not session_id or getattr(chat, "closed", False):
            return
        record = {
            "host_id": chat.host_id,
            "session_id": session_id,
            "workdir": chat.workdir,
            "title": chat.title,
            "provider_id": chat.provider_id,
            # Never write a key into the cache directory.
            "options": {key: value for key, value in (chat.options or {}).items()
                        if key != "api_key"},
            "updated_at": time.time(),
        }
        path = self._session_record_path(chat.host_id, session_id)
        if path:
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                handle = path + ".tmp"
                with open(handle, "w", encoding="utf-8") as stream:
                    json.dump(record, stream, indent=2, sort_keys=True)
                os.replace(handle, path)
            except OSError:
                pass
        with self._lock:
            self.config["last_session"] = {
                "host_id": record["host_id"],
                "session_id": record["session_id"],
                "workdir": record["workdir"],
                "title": record["title"],
                "updated_at": record["updated_at"],
            }
            config_mod.save_config(self.config)

    def forget_last_session(self, host_id, session_id):
        """Drop the "last session" pointer when that session is closed."""
        with self._lock:
            last = self.config.get("last_session")
            if not isinstance(last, dict):
                return
            if (last.get("host_id") == host_id
                    and last.get("session_id") == session_id):
                self.config["last_session"] = None
                config_mod.save_config(self.config)

    def session_record(self, host_id, session_id):
        """Read back a record written by :meth:`remember_session` (or None)."""
        path = self._session_record_path(host_id, session_id)
        if not path:
            return None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None

    def set_ui_preferences(self, patch):
        """Persist UI preferences (theme, collapsed hosts, new-session options).

        They used to live only in the webview's localStorage, which a new
        install (or a new window data store) starts empty.
        """
        if not isinstance(patch, dict):
            return
        allowed = ("theme", "collapsedHosts", "newSessionOptions")
        with self._lock:
            ui = dict(self.config.get("ui") or {})
            for key in allowed:
                if key in patch:
                    ui[key] = patch[key]
            self.config["ui"] = ui
            config_mod.save_config(self.config)

    def hosts_public(self):
        with self._lock:
            return [config_mod.public_host(host)
                    for host in self.config.get("hosts", [])]

    def get_host(self, host_id):
        with self._lock:
            host = config_mod.find_host(self.config, host_id)
        if host is None:
            raise NotFoundError(f"unknown host {host_id!r}")
        return copy.deepcopy(host)

    def upsert_host(self, payload):
        if not isinstance(payload, dict):
            raise ChatError("host payload must be an object")
        with self._lock:
            hosts = self.config.setdefault("hosts", [])
            existing = None
            requested_id = str(payload.get("id") or "").strip()
            if requested_id:
                existing = next((h for h in hosts if h["id"] == requested_id),
                                None)
            kind = str(payload.get("kind")
                       or (existing.get("kind") if existing else "local")).lower()
            if kind not in ("local", "ssh"):
                raise ChatError("kind must be 'local' or 'ssh'")
            if existing is None:
                base_name = str(payload.get("name") or requested_id
                                or payload.get("ssh_target") or "host")
                slug = re.sub(r"[^a-z0-9]+", "-",
                              base_name.lower()).strip("-") or "host"
                host_id = requested_id or slug
                if any(h["id"] == host_id for h in hosts):
                    host_id = f"{host_id}-{len(hosts) + 1}"
                raw = {"id": host_id, "kind": kind}
                hosts.append(raw)
                existing = raw
            merged = dict(existing)
            for key in ("name", "workdir", "python", "mini_code_command",
                        "mini_code_source", "extra_args", "ssh_target",
                        "identity_file", "ssh_options", "remote_zipapp",
                        "remote_working_dir"):
                if key in payload:
                    merged[key] = str(payload.get(key) or "")
            if payload.get("clear_ssh_password"):
                merged["ssh_password"] = ""
            elif str(payload.get("ssh_password") or ""):
                merged["ssh_password"] = str(payload.get("ssh_password"))
            if "port" in payload:
                port = payload.get("port")
                merged["port"] = int(port) if str(port or "").strip() else None
            if not str(merged.get("kind")) in ("local", "ssh"):
                merged["kind"] = kind
            merged["kind"] = kind
            if payload.get("environment") is not None and isinstance(
                    payload.get("environment"), dict):
                merged["environment"] = {
                    str(k): str(v) for k, v in payload["environment"].items()
                    if str(k).strip()
                }
            merged.setdefault("environment", {})
            merged.setdefault("ssh_password", "")
            for key in ("workdir", "python", "mini_code_command",
                        "mini_code_source", "extra_args", "ssh_target",
                        "identity_file", "ssh_options"):
                merged[key] = str(merged.get(key) or "")
            if kind == "ssh" and not merged["ssh_target"].strip():
                raise ChatError("SSH host requires a target (user@host or alias)")
            if kind == "ssh":
                merged["remote_zipapp"] = (
                    str(merged.get("remote_zipapp") or "").strip()
                    or config_mod.DEFAULT_REMOTE_ZIPAPP)
            merged["name"] = (str(merged.get("name") or "").strip()
                              or merged.get("ssh_target")
                              or merged["id"])
            # Replace the raw dict in the list so it holds the merged host.
            index = hosts.index(existing)
            hosts[index] = merged
            config_mod.save_config(self.config)
        hosts_mod.clear_remote_cache()
        return config_mod.public_host(merged)

    def set_host_password(self, host_id, password):
        with self._lock:
            host = config_mod.find_host(self.config, host_id)
            if host is None:
                raise NotFoundError(f"unknown host {host_id!r}")
            host["ssh_password"] = str(password or "")
            config_mod.save_config(self.config)
            return config_mod.public_host(host)

    def delete_host(self, host_id):
        with self._lock:
            if host_id == "local":
                raise ChatError("the default local host cannot be deleted")
            host = config_mod.find_host(self.config, host_id)
            if host is None:
                raise NotFoundError(f"unknown host {host_id!r}")
            self.config["hosts"] = [h for h in self.config["hosts"]
                                    if h["id"] != host_id]
            archived = self.config.get("archived_sessions")
            if isinstance(archived, dict):
                for key in list(archived.keys()):
                    record = archived.get(key)
                    if (isinstance(record, dict)
                            and str(record.get("host_id") or "") == host_id):
                        archived.pop(key, None)
            if self.config.get("last_host") == host_id:
                self.config["last_host"] = self.config["hosts"][0]["id"]
            config_mod.save_config(self.config)
        for chat in list(self.chats.values()):
            if chat.host_id == host_id:
                self.close_chat(chat.id)
        hosts_mod.clear_remote_cache()

    def test_host(self, host_id):
        host = self.get_host(host_id)
        return hosts_mod.probe_host(host, self.config)

    def install_host(self, host_id):
        host = self.get_host(host_id)
        return hosts_mod.install_remote_zipapp(host, self.config)

    def _remember_session_provider(self, host_id, session_id, provider_id):
        if not host_id or not session_id:
            return
        with self._lock:
            mapping = self.config.setdefault("session_providers", {})
            key = f"{host_id}:{session_id}"
            if provider_id:
                if mapping.get(key) == provider_id:
                    return
                mapping[key] = str(provider_id)
            else:
                if key not in mapping:
                    return
                mapping.pop(key, None)
            if len(mapping) > 1000:
                for stale in list(mapping.keys())[:-1000]:
                    mapping.pop(stale, None)
            config_mod.save_config(self.config)

    @staticmethod
    def _provider_for_session(session, providers):
        server_url = str(session.get("server_url") or "").rstrip("/")
        model = str(session.get("model") or "")
        if not server_url and not model:
            return None
        for provider in providers:
            url = str(provider.get("base_url") or "").rstrip("/")
            provider_model = str(provider.get("model") or "")
            if url and url != server_url:
                continue
            if provider_model and model and provider_model != model:
                continue
            if url == server_url and (not provider_model or provider_model == model):
                return provider.get("id")
            if model and provider_model == model and not url and not server_url:
                return provider.get("id")
        return None

    def _archived_sessions_locked(self):
        archived = self.config.get("archived_sessions")
        if not isinstance(archived, dict):
            return []
        result = []
        for key, record in archived.items():
            if not isinstance(record, dict):
                continue
            host_id = str(record.get("host_id") or "").strip()
            session_id = str(record.get("id") or "").strip()
            if not host_id or not session_id:
                continue
            try:
                archived_at = float(record.get("archived_at") or 0)
            except (TypeError, ValueError):
                archived_at = 0.0
            result.append({
                "host_id": host_id,
                "id": session_id,
                "title": str(record.get("title") or ""),
                "workdir": str(record.get("workdir") or ""),
                "archived_at": archived_at,
            })
        result.sort(key=lambda item: item.get("archived_at") or 0,
                    reverse=True)
        return result

    def archived_sessions(self):
        with self._lock:
            return self._archived_sessions_locked()

    def archive_session(self, host_id, session_id, title="", workdir=""):
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ChatError("session id is required")
        self.get_host(host_id)
        key = f"{host_id}:{session_id}"
        with self._lock:
            archived = self.config.setdefault("archived_sessions", {})
            existing = archived.get(key)
            existing = existing if isinstance(existing, dict) else {}
            record = {
                "host_id": host_id,
                "id": session_id,
                "title": str(title or existing.get("title") or ""),
                "workdir": str(workdir or existing.get("workdir") or ""),
                "archived_at": existing.get("archived_at") or time.time(),
            }
            archived[key] = record
            config_mod.save_config(self.config)
            return {
                "ok": True,
                "archived": dict(record),
                "archived_sessions": self._archived_sessions_locked(),
            }

    def unarchive_session(self, host_id, session_id):
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ChatError("session id is required")
        key = f"{host_id}:{session_id}"
        with self._lock:
            archived = self.config.get("archived_sessions")
            changed = False
            if isinstance(archived, dict) and archived.pop(key, None) is not None:
                changed = True
            if changed:
                config_mod.save_config(self.config)
            return {
                "ok": True,
                "archived_sessions": self._archived_sessions_locked(),
            }

    def list_sessions(self, host_id, workdir=None):
        host = self.get_host(host_id)
        sessions = hosts_mod.list_host_sessions(host, self.config,
                                                workdir=workdir)
        with self._lock:
            mapping = dict(self.config.get("session_providers") or {})
            active = {
                chat.mini_session_id: chat.provider_id
                for chat in self.chats.values()
                if chat.host_id == host_id and chat.mini_session_id
            }
            providers = list(self.config.get("providers", []))
        for session in sessions:
            if not isinstance(session, dict):
                continue
            session_id = str(session.get("id") or "")
            if session_id in active:
                provider_id = active[session_id]
            else:
                provider_id = mapping.get(f"{host_id}:{session_id}")
                if not provider_id:
                    provider_id = self._provider_for_session(session, providers)
            session["provider_id"] = provider_id or None
        if workdir:
            with self._lock:
                config_mod.remember_workdir(self.config, workdir)
                config_mod.save_config(self.config)
        return sessions

    def delete_session(self, host_id, session_id, workdir=None):
        session_id = str(session_id or "").strip()
        if not session_id:
            raise ChatError("session id is required")
        host = self.get_host(host_id)
        with self._lock:
            matching = [
                chat for chat in self.chats.values()
                if chat.host_id == host_id
                and chat.mini_session_id == session_id
            ]
        closed = []
        for chat in matching:
            with self._lock:
                self.chats.pop(chat.id, None)
            try:
                chat.close()
            except Exception:
                pass
            closed.append(chat.id)
        result = hosts_mod.delete_host_session(
            host, self.config, session_id, workdir=workdir)
        with self._lock:
            mapping = self.config.get("session_providers")
            changed = False
            key = f"{host_id}:{session_id}"
            if isinstance(mapping, dict):
                if mapping.pop(key, None) is not None:
                    changed = True
            archived = self.config.get("archived_sessions")
            if isinstance(archived, dict):
                if archived.pop(key, None) is not None:
                    changed = True
            if changed:
                config_mod.save_config(self.config)
            archived_sessions = self._archived_sessions_locked()
        return {"ok": True, "id": session_id, "closed_chats": closed,
                "archived_sessions": archived_sessions}

    def export_session_to_local(self, host_id, session_id, workdir=""):
        host = self.get_host(host_id)
        if host.get("kind") != "ssh":
            raise ChatError("only remote SSH sessions can be exported to Local")
        local_workdir = str(workdir or "").strip()
        resolved_workdir = ""
        if local_workdir:
            resolved_workdir = os.path.abspath(os.path.expanduser(local_workdir))
            if not os.path.isdir(resolved_workdir):
                raise ChatError(
                    f"local working directory does not exist: {resolved_workdir}")
        with self._lock:
            local_chats = [
                chat for chat in self.chats.values()
                if chat.host_id == "local"
                and chat.mini_session_id == session_id
            ]
        for chat in local_chats:
            with self._lock:
                self.chats.pop(chat.id, None)
            try:
                chat.close()
            except Exception:
                pass
        result = hosts_mod.export_host_session(
            host, self.config, session_id, resolved_workdir)
        # Remember the exported session's provider for grouping on Local.
        with self._lock:
            providers = list(self.config.get("providers", []))
            provider_id = self._provider_for_session(result, providers)
            if provider_id:
                mapping = self.config.setdefault("session_providers", {})
                mapping[f"local:{session_id}"] = provider_id
                config_mod.save_config(self.config)
            result["provider_id"] = provider_id
        return result

    def remember_workdir(self, workdir):
        if not str(workdir or "").strip():
            return
        with self._lock:
            config_mod.remember_workdir(self.config, workdir)
            config_mod.save_config(self.config)

    def set_last_host(self, host_id):
        with self._lock:
            if config_mod.find_host(self.config, host_id) is None:
                raise NotFoundError(f"unknown host {host_id!r}")
            self.config["last_host"] = host_id
            config_mod.save_config(self.config)

    # -- global model providers --------------------------------------------

    def providers_public(self):
        with self._lock:
            return [config_mod.public_provider(p)
                    for p in self.config.get("providers", [])]

    def get_provider(self, provider_id):
        with self._lock:
            provider = next((p for p in self.config.get("providers", [])
                             if p.get("id") == provider_id), None)
        if provider is None:
            raise NotFoundError(f"unknown provider {provider_id!r}")
        return copy.deepcopy(provider)

    def providers_state(self):
        with self._lock:
            return {
                "providers": [config_mod.public_provider(p)
                              for p in self.config.get("providers", [])],
                "default_provider": self.config.get("default_provider"),
            }

    def upsert_provider(self, payload):
        if not isinstance(payload, dict):
            raise ChatError("provider payload must be an object")
        with self._lock:
            providers = self.config.setdefault("providers", [])
            requested_id = str(payload.get("id") or "").strip()
            existing = None
            if requested_id:
                existing = next((p for p in providers
                                 if p["id"] == requested_id), None)
            if existing is None:
                name = str(payload.get("name") or payload.get("model")
                           or payload.get("base_url") or "provider").strip()
                slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
                provider_id = requested_id or slug or "provider"
                if any(p["id"] == provider_id for p in providers):
                    provider_id = f"{provider_id}-{len(providers) + 1}"
                merged = {"id": provider_id, "name": name, "base_url": "",
                          "model": "", "api_key": ""}
            else:
                merged = dict(existing)
            for key in ("name", "base_url", "model"):
                if key in payload:
                    merged[key] = str(payload.get(key) or "").strip()
            if payload.get("clear_api_key"):
                merged["api_key"] = ""
            elif str(payload.get("api_key") or "").strip():
                merged["api_key"] = str(payload.get("api_key")).strip()
            merged.setdefault("api_key", "")
            merged["base_url"] = str(merged.get("base_url") or "").strip()
            merged["model"] = str(merged.get("model") or "").strip()
            merged["name"] = (str(merged.get("name") or "").strip()
                              or merged["model"] or merged["base_url"]
                              or merged["id"])
            if not merged["base_url"]:
                raise ChatError(
                    "Provider needs a base URL (e.g. http://localhost:30000)")
            if not merged["base_url"].startswith(("http://", "https://")):
                raise ChatError(
                    "Provider base URL must start with http:// or https://")
            if existing is None:
                providers.append(merged)
            else:
                providers[providers.index(existing)] = merged
            default_flag = payload.get("set_default")
            if default_flag is True:
                self.config["default_provider"] = merged["id"]
            elif default_flag is False:
                if self.config.get("default_provider") == merged["id"]:
                    self.config["default_provider"] = None
            elif not self.config.get("default_provider"):
                self.config["default_provider"] = merged["id"]
            config_mod.save_config(self.config)
            return {
                "provider": config_mod.public_provider(merged),
                "providers": [config_mod.public_provider(p)
                              for p in providers],
                "default_provider": self.config.get("default_provider"),
            }

    def delete_provider(self, provider_id):
        with self._lock:
            providers = self.config.get("providers", [])
            if not any(p["id"] == provider_id for p in providers):
                raise NotFoundError(f"unknown provider {provider_id!r}")
            self.config["providers"] = [
                p for p in providers if p["id"] != provider_id]
            if self.config.get("default_provider") == provider_id:
                self.config["default_provider"] = None
            config_mod.save_config(self.config)
            return self.providers_state()

    def set_default_provider(self, provider_id):
        with self._lock:
            if provider_id:
                if not any(p["id"] == provider_id
                           for p in self.config.get("providers", [])):
                    raise NotFoundError(f"unknown provider {provider_id!r}")
                self.config["default_provider"] = provider_id
            else:
                self.config["default_provider"] = None
            config_mod.save_config(self.config)
            return self.providers_state()

    def apply_provider_to_chat(self, chat_id, provider_id):
        chat = self.get_chat(chat_id)
        provider = self.get_provider(provider_id)
        changes = {}
        if provider.get("base_url"):
            changes["url"] = provider["base_url"]
        if provider.get("model"):
            changes["model"] = provider["model"]
        if provider.get("api_key"):
            changes["api-key"] = provider["api_key"]
        if not changes:
            raise ChatError("this provider has no model or connection settings")
        result = chat.set_settings(changes)
        with chat.lock:
            chat.provider_id = provider["id"]
            host_id = chat.host_id
            mini_session_id = chat.mini_session_id
            chat._broadcast_locked({
                "type": "provider",
                "provider_id": provider["id"],
                "provider_name": provider.get("name") or provider["id"],
            })
        self._remember_session_provider(host_id, mini_session_id,
                                        provider["id"])
        try:
            self.remember_session(chat)
        except Exception:
            pass
        # Choosing a provider in a session makes it the default for new ones.
        with self._lock:
            if self.config.get("default_provider") != provider["id"]:
                self.config["default_provider"] = provider["id"]
                config_mod.save_config(self.config)
            return {
                **result,
                "provider_id": provider["id"],
                "providers": [config_mod.public_provider(item)
                              for item in self.config.get("providers", [])],
                "default_provider": self.config.get("default_provider"),
            }

    def update_chat_settings(self, chat_id, changes):
        """Apply session settings and make model-provider edits sticky."""
        chat = self.get_chat(chat_id)
        if not isinstance(changes, dict) or not changes:
            raise ChatError("no changes provided")
        result = chat.set_settings(changes)
        if any(key in changes for key in ("model", "url", "api-key")):
            self._sticky_provider_from_settings(chat, changes)
        with self._lock:
            providers = [config_mod.public_provider(item)
                         for item in self.config.get("providers", [])]
            default_provider = self.config.get("default_provider")
        with chat.lock:
            provider_id = chat.provider_id
            state = copy.deepcopy(chat.state)
        return {
            **result,
            "state": result.get("state", state),
            "provider_id": provider_id,
            "providers": providers,
            "default_provider": default_provider,
        }

    def _sticky_provider_from_settings(self, chat, changes):
        """Keep a provider edit made in Session settings for future sessions."""
        model = str(changes.get("model") or "").strip()
        url = str(changes.get("url") or "").strip()
        has_key = "api-key" in changes
        key = str(changes.get("api-key") or "")
        with chat.lock:
            state = dict(chat.state or {})
            provider_id = chat.provider_id
            host_id = chat.host_id
            session_id = chat.mini_session_id
        if not model:
            model = str(state.get("model") or "").strip()
        if not url:
            url = str(state.get("server_url") or "").strip()
        if not url and not model:
            return
        with self._lock:
            providers = self.config.setdefault("providers", [])
            provider = next((item for item in providers
                             if item.get("id") == provider_id), None) if provider_id else None
            if provider is None and url:
                provider = next((item for item in providers
                                 if str(item.get("base_url") or "").strip() == url
                                 and (not model or str(item.get("model") or "").strip() == model)),
                                None)
            if provider is None:
                if not url.startswith(("http://", "https://")):
                    return
                base_name = model or url
                slug = re.sub(r"[^a-z0-9]+", "-", base_name.lower()).strip("-") or "provider"
                candidate = slug
                counter = 2
                while any(item.get("id") == candidate for item in providers):
                    candidate = f"{slug}-{counter}"
                    counter += 1
                provider = {
                    "id": candidate,
                    "name": model or "Session provider",
                    "base_url": url,
                    "model": model,
                    "api_key": key if has_key else "",
                }
                providers.append(provider)
            else:
                if url.startswith(("http://", "https://")):
                    provider["base_url"] = url
                if model:
                    provider["model"] = model
                if has_key:
                    provider["api_key"] = key
            self.config["default_provider"] = provider["id"]
            config_mod.save_config(self.config)
            target_id = provider["id"]
        with chat.lock:
            chat.provider_id = target_id
        self._remember_session_provider(host_id, session_id, target_id)

    # -- chat lifecycle ----------------------------------------------------

    def spawn_spec_for(self, chat, reconnect=False):
        host = self.get_host(chat.host_id)
        resume = None
        if reconnect:
            resume = chat.mini_session_id or chat.resume_session
        else:
            resume = chat.resume_session
        options = copy.deepcopy(chat.options)
        return hosts_mod.spawn_spec(
            host, self.config, workdir=chat.workdir,
            resume_session=resume, options=options)

    def open_chat(self, payload):
        if not isinstance(payload, dict):
            raise ChatError("chat payload must be an object")
        host_id = str(payload.get("host_id")
                      or self.config.get("last_host") or "local")
        host = self.get_host(host_id)
        workdir = str(payload.get("workdir")
                      or host.get("workdir")
                      or host.get("remote_working_dir") or "").strip()
        if not workdir:
            if host.get("kind") == "ssh":
                workdir = "~"
            else:
                workdir = os.path.expanduser("~")
        if host.get("kind") == "local":
            workdir = os.path.abspath(os.path.expanduser(workdir))
        options = payload.get("options")
        if not isinstance(options, dict):
            options = {}
        allowed_bool = ("ask_permission", "sudo", "enable_shell",
                        "full_file_access", "plan",
                        "enable_subagents", "background",
                        "dynamic_todo_tracking", "auto_mode", "scratchpad",
                        "skills", "strict_verify", "allow_nudge")
        cleaned = {key: bool(options.get(key)) for key in allowed_bool
                   if key in options}
        for key in ("plan_strategy", "compaction_strategy", "model", "url",
                    "api_key", "extra_args"):
            if options.get(key):
                cleaned[key] = str(options[key])
        if options.get("max_tokens") not in (None, ""):
            cleaned["max_tokens"] = options.get("max_tokens")
        resume = str(payload.get("resume_session_id")
                     or payload.get("session_id") or "").strip() or None
        if resume:
            # Reattach to an already-running live chat instead of spawning a
            # second mini-code process for the same saved session.
            with self._lock:
                live = None
                for existing in self.chats.values():
                    if (existing.closed or existing.host_id != host_id
                            or existing.mini_session_id != resume):
                        continue
                    status = (existing.transport or {}).get("status")
                    if (existing.connected or existing.busy
                            or status in ("connecting", "reconnecting")):
                        live = existing
                        break
            if live is not None:
                return live.snapshot()
        provider_id = str(payload.get("provider_id") or "").strip() or None
        if not provider_id and resume:
            with self._lock:
                stored = (self.config.get("session_providers") or {}).get(
                    f"{host_id}:{resume}")
                if stored and not any(
                        p.get("id") == stored
                        for p in self.config.get("providers", [])):
                    stored = None
            provider_id = stored
        provider = self.get_provider(provider_id) if provider_id else None
        if provider:
            if not cleaned.get("url") and provider.get("base_url"):
                cleaned["url"] = provider["base_url"]
            if not cleaned.get("model") and provider.get("model"):
                cleaned["model"] = provider["model"]
            if not cleaned.get("api_key") and provider.get("api_key"):
                cleaned["api_key"] = provider["api_key"]
            provider_id = provider["id"]
        else:
            provider_id = None
        chat_id = uuid.uuid4().hex[:16]
        chat = Chat(self, chat_id, host_id, workdir, cleaned,
                    resume_session=resume, provider_id=provider_id)
        with self._lock:
            self.chats[chat_id] = chat
            self.config["last_host"] = host_id
            config_mod.remember_workdir(self.config, workdir)
            config_mod.save_config(self.config)
        try:
            chat.start(timeout=float(payload.get("ready_timeout", 12.0)))
        except Exception:
            with self._lock:
                self.chats.pop(chat_id, None)
            if chat.mini_session_id:
                # Restoring may have failed cleanly inside mini-code; the chat
                # itself is gone, report the error.
                pass
            raise
        if provider_id:
            self._remember_session_provider(host_id, chat.mini_session_id,
                                            provider_id)
        return chat.snapshot()

    def get_chat(self, chat_id):
        with self._lock:
            chat = self.chats.get(chat_id)
        if chat is None:
            raise NotFoundError(f"unknown chat {chat_id!r}")
        return chat

    def close_chat(self, chat_id):
        with self._lock:
            chat = self.chats.pop(chat_id, None)
        if chat is None:
            raise NotFoundError(f"unknown chat {chat_id!r}")
        host_id, session_id = chat.host_id, chat.mini_session_id
        chat.close()
        if session_id:
            self.forget_last_session(host_id, session_id)
        return {"ok": True}

    def close_all(self):
        with self._lock:
            chats = list(self.chats.values())
            self.chats.clear()
        for chat in chats:
            try:
                chat.close()
            except Exception:
                pass

    def chat_updated(self, chat):
        # Hook for future server-push sidebars. The UI polls /api/state or
        # refreshes the session rail after turns; nothing to do here.
        return None

    # -- state -------------------------------------------------------------

    def state(self):
        with self._lock:
            chats = [chat.summary() for chat in self.chats.values()]
            hosts = [config_mod.public_host(h)
                     for h in self.config.get("hosts", [])]
            last_host = self.config.get("last_host")
            recent = list(self.config.get("recent_workdirs", []))
            providers = [config_mod.public_provider(p)
                         for p in self.config.get("providers", [])]
            default_provider = self.config.get("default_provider")
            archived_sessions = self._archived_sessions_locked()
            last_session = copy.deepcopy(self.config.get("last_session"))
            ui_preferences = copy.deepcopy(self.config.get("ui") or {})
        return {
            "app": "SuperAgent",
            "version": __version__,
            "hosts": hosts,
            "last_host": last_host,
            "recent_workdirs": recent,
            "providers": providers,
            "default_provider": default_provider,
            "archived_sessions": archived_sessions,
            "last_session": last_session,
            "ui": ui_preferences,
            "chats": chats,
        }
