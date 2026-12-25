"""Stdlib HTTP/SSE server for the SuperAgent web UI.

All API endpoints require a per-launch bearer token (passed as ``?token=`` by
the native shell or ``X-SuperAgent-Token`` by the frontend).  The server binds
loopback only by default.
"""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import secrets
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .manager import ChatError, Manager, NotFoundError
from .hosts import HostError
from . import hosts as hosts_mod
from .ssh_prompts import AskpassBroker
from .updater import Updater, UpdaterError

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class SuperAgentServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, manager: Manager, host="127.0.0.1", port=0,
                 token=None, web_dir=None, updater=None):
        self.manager = manager
        self.token = token or secrets.token_urlsafe(24)
        self.web_dir = web_dir or WEB_DIR
        self.updater = updater or Updater()
        self.ssh_broker = AskpassBroker(on_remember=self._remember_ssh_password)
        hosts_mod.set_askpass_broker(
            self.ssh_broker.host, self.ssh_broker.port, self.ssh_broker.token)
        super().__init__((host, int(port)), Handler)

    def _remember_ssh_password(self, host_id, password):
        try:
            self.manager.set_host_password(host_id, password)
        except Exception:
            pass

    def server_close(self):
        try:
            hosts_mod.clear_askpass_broker()
            self.ssh_broker.close()
        finally:
            super().server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SuperAgent/0.1"

    # Silence per-request logging; errors still go to stderr.
    def log_message(self, fmt, *args):
        return

    @property
    def manager(self):
        return self.server.manager

    @property
    def web_dir(self):
        return self.server.web_dir

    # -- helpers -----------------------------------------------------------

    def _authorised(self, query):
        supplied = (self.headers.get("X-SuperAgent-Token")
                    or (query.get("token") or [""])[0])
        return bool(supplied) and secrets.compare_digest(
            str(supplied), str(self.server.token))

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise RequestError(400, "invalid Content-Length")
        if length > 4 * 1024 * 1024:
            raise RequestError(413, "request body too large")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise RequestError(400, f"invalid JSON body: {exc}")
        if not isinstance(payload, dict):
            raise RequestError(400, "JSON body must be an object")
        return payload

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, OSError):
            pass
        self.close_connection = True

    def _send_file(self, path, content_type=None):
        try:
            with open(path, "rb") as handle:
                body = handle.read()
        except OSError:
            self._send_json(404, {"error": "not found"})
            return
        ctype = content_type or mimetypes.guess_type(path)[0] or (
            "application/octet-stream")
        if ctype.startswith("text/") or ctype in (
                "application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, OSError):
            pass
        self.close_connection = True

    def _dispatch(self, method):
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if method == "GET":
                self._route_get(path, query)
            elif method == "POST":
                self._route_post(path, query)
            elif method == "DELETE":
                self._route_delete(path, query)
            else:
                raise RequestError(405, "method not allowed")
        except RequestError as exc:
            self._send_json(exc.status, {"error": exc.message})
        except NotFoundError as exc:
            self._send_json(404, {"error": str(exc)})
        except HostError as exc:
            self._send_json(502, {"error": str(exc)})
        except UpdaterError as exc:
            self._send_json(400, {"error": str(exc), "ok": False})
        except ChatError as exc:
            self._send_json(400, {"error": str(exc)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            try:
                self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})
            except Exception:
                pass

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # -- routes ------------------------------------------------------------

    def _api_guard(self, query):
        if not self._authorised(query):
            raise RequestError(401, "unauthorised")

    def _route_get(self, path, query):
        if path in ("/", "/index.html"):
            self._send_file(os.path.join(self.web_dir, "index.html"),
                            "text/html")
            return
        if path == "/favicon.ico":
            favicon = os.path.join(self.web_dir, "favicon.svg")
            if os.path.isfile(favicon):
                self._send_file(favicon, "image/svg+xml")
            else:
                self._send_json(404, {"error": "no favicon"})
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            base = os.path.abspath(self.web_dir)
            target = os.path.abspath(os.path.join(base, rel))
            if not (target == base or target.startswith(base + os.sep)):
                raise RequestError(403, "forbidden")
            if not os.path.isfile(target):
                raise RequestError(404, "not found")
            self._send_file(target)
            return

        self._api_guard(query)
        parts = [p for p in path.split("/") if p]

        if path == "/api/state":
            self._send_json(200, self.manager.state())
            return
        if path == "/api/hosts":
            self._send_json(200, {"hosts": self.manager.hosts_public()})
            return
        if path == "/api/providers":
            self._send_json(200, self.manager.providers_state())
            return
        if path == "/api/ssh/pending":
            self._send_json(200, {
                "prompts": self.server.ssh_broker.pending(),
            })
            return
        if path == "/api/update":
            refresh = (query.get("refresh") or [""])[0] in ("1", "true", "yes")
            self._send_json(200, self.server.updater.check(refresh=refresh))
            return
        if len(parts) == 4 and parts[:2] == ["api", "hosts"] and \
                parts[3] == "sessions":
            workdir = (query.get("workdir") or [""])[0] or None
            sessions = self.manager.list_sessions(parts[2], workdir=workdir)
            self._send_json(200, {"sessions": sessions})
            return
        if len(parts) >= 3 and parts[:2] == ["api", "chats"]:
            chat_id = parts[2]
            chat = self.manager.get_chat(chat_id)
            if len(parts) == 3:
                self._send_json(200, chat.snapshot())
                return
            if parts[3] == "events":
                self._stream_events(chat)
                return
            if parts[3] == "settings":
                self._send_json(200, {"settings": chat.get_settings()})
                return
        raise RequestError(404, "not found")

    def _route_post(self, path, query):
        self._api_guard(query)
        parts = [p for p in path.split("/") if p]
        if path == "/api/preferences":
            payload = self._read_json()
            if payload.get("last_host"):
                self.manager.set_last_host(str(payload["last_host"]))
            if isinstance(payload.get("ui"), dict):
                self.manager.set_ui_preferences(payload["ui"])
            self._send_json(200, self.manager.state())
            return
        if path == "/api/ssh/respond":
            payload = self._read_json()
            prompt_id = str(payload.get("id") or "")
            if not prompt_id:
                raise RequestError(400, "prompt id is required")
            ok = self.server.ssh_broker.respond(
                prompt_id, payload.get("value"),
                remember=bool(payload.get("remember")))
            if not ok:
                raise RequestError(404, "ssh prompt not found")
            self._send_json(200, {"ok": True})
            return
        if path == "/api/hosts":
            payload = self._read_json()
            host = self.manager.upsert_host(payload)
            self._send_json(200, {"host": host,
                                  "hosts": self.manager.hosts_public()})
            return
        if path == "/api/providers":
            self._send_json(200, self.manager.upsert_provider(
                self._read_json()))
            return
        if path == "/api/providers/default":
            payload = self._read_json()
            self._send_json(200, self.manager.set_default_provider(
                payload.get("id") or None))
            return
        if path == "/api/update":
            self._read_json()
            self._send_json(200, self.server.updater.install_latest())
            return
        if (len(parts) == 6 and parts[:2] == ["api", "hosts"]
                and parts[3] == "sessions" and parts[5] == "export"):
            payload = self._read_json()
            self._send_json(200, self.manager.export_session_to_local(
                parts[2], parts[4], str(payload.get("workdir") or "")))
            return
        if (len(parts) == 6 and parts[:2] == ["api", "hosts"]
                and parts[3] == "sessions" and parts[5] in ("archive",
                                                             "unarchive")):
            payload = self._read_json()
            if parts[5] == "archive":
                self._send_json(200, self.manager.archive_session(
                    parts[2], parts[4],
                    title=str(payload.get("title") or ""),
                    workdir=str(payload.get("workdir") or "")))
            else:
                self._send_json(200, self.manager.unarchive_session(
                    parts[2], parts[4]))
            return
        if len(parts) == 4 and parts[:2] == ["api", "hosts"]:
            host_id, action = parts[2], parts[3]
            if action == "test":
                self._send_json(200, self.manager.test_host(host_id))
                return
            if action == "install":
                self._send_json(200, self.manager.install_host(host_id))
                return
        if path == "/api/chats":
            payload = self._read_json()
            snapshot = self.manager.open_chat(payload)
            self._send_json(200, snapshot)
            return
        if len(parts) >= 4 and parts[:2] == ["api", "chats"]:
            chat_id, action = parts[2], parts[3]
            chat = self.manager.get_chat(chat_id)
            payload = self._read_json()
            if action == "prompt":
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise RequestError(400, "prompt text is required")
                self._send_json(200, chat.send_prompt(text))
                return
            if action == "cancel":
                self._send_json(200, chat.send_cancel())
                return
            if action == "respond":
                self._send_json(200, chat.respond(
                    str(payload.get("request_id") or ""),
                    payload.get("value")))
                return
            if action == "command":
                command = str(payload.get("command") or "")
                if not command:
                    raise RequestError(400, "command is required")
                fields = {k: v for k, v in payload.items() if k != "command"}
                self._send_json(200, chat.command(command, **fields))
                return
            if action == "settings":
                changes = payload.get("changes")
                if not isinstance(changes, dict):
                    raise RequestError(400, "changes object is required")
                self._send_json(200, self.manager.update_chat_settings(
                    chat_id, changes))
                return
            if action == "apply-provider":
                provider_id = str(payload.get("provider_id") or "")
                if not provider_id:
                    raise RequestError(400, "provider_id is required")
                self._send_json(200, self.manager.apply_provider_to_chat(
                    chat_id, provider_id))
                return
            if action == "refresh":
                self._send_json(200, {"state": chat.refresh_state()})
                return
            if action == "reconnect":
                chat.reconnect_now()
                self._send_json(200, {"ok": True,
                                      "chat": chat.snapshot()})
                return
            if action == "history":
                self._send_json(200, chat.command("history.list"))
                return
        raise RequestError(404, "not found")

    def _route_delete(self, path, query):
        self._api_guard(query)
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[:2] == ["api", "hosts"]:
            self.manager.delete_host(parts[2])
            self._send_json(200, self.manager.state())
            return
        if len(parts) == 5 and parts[:2] == ["api", "hosts"] and \
                parts[3] == "sessions":
            self._send_json(200, self.manager.delete_session(
                parts[2], parts[4]))
            return
        if len(parts) == 3 and parts[:2] == ["api", "providers"]:
            self._send_json(200, self.manager.delete_provider(parts[2]))
            return
        if len(parts) == 3 and parts[:2] == ["api", "chats"]:
            self.manager.close_chat(parts[2])
            self._send_json(200, {"ok": True})
            return
        raise RequestError(404, "not found")

    # -- SSE ---------------------------------------------------------------

    def _stream_events(self, chat):
        inbox, snapshot = chat.subscribe()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self._sse_send({"type": "snapshot", "chat": snapshot})
            while True:
                try:
                    event = inbox.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    if chat.closed:
                        break
                    continue
                self._sse_send(event)
                if (event.get("type") == "transport"
                        and event.get("status") == "closed"):
                    break
                if chat.closed:
                    break
        except (BrokenPipeError, ConnectionResetError, OSError, ValueError):
            pass
        finally:
            chat.unsubscribe(inbox)
            self.close_connection = True

    def _sse_send(self, event):
        data = json.dumps(event, ensure_ascii=False, default=str)
        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
        self.wfile.flush()


def start_server(manager, host="127.0.0.1", port=0, token=None,
                 web_dir=None, updater=None):
    return SuperAgentServer(manager, host=host, port=port, token=token,
                            web_dir=web_dir, updater=updater)
