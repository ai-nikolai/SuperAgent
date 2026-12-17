"""Dynamic SSH askpass broker.

When ssh needs a password, key passphrase, or an interactive challenge (OTP,
2FA), SuperAgent's ``SSH_ASKPASS`` helper connects to this tiny loopback broker.
The broker exposes a pending prompt to the web UI and waits for the user's
answer via ``/api/ssh/respond``. No password is ever written to disk unless the
user chooses to remember it for that host.
"""
from __future__ import annotations

import json
import secrets
import socket
import threading
import time


_CHALLENGE_WORDS = (
    "verification", "one-time", "one time", "otp", "passcode", "code",
    "token", "duo", "challenge", "2fa", "mfa",
)


def _prompt_flags(prompt):
    lowered = str(prompt or "").lower()
    challenge = any(word in lowered for word in _CHALLENGE_WORDS)
    rememberable = (
        ("password" in lowered or "passphrase" in lowered)
        and not challenge
    )
    return True, rememberable


class AskpassBroker:
    """Loopback prompt broker shared by the SSH askpass helper and the UI."""

    def __init__(self, on_remember=None):
        self._on_remember = on_remember
        self._lock = threading.Lock()
        self._pending = {}
        self._next = 0
        self._closed = False
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self.host, self.port = self._sock.getsockname()
        self.token = secrets.token_urlsafe(18)
        self._thread = threading.Thread(
            target=self._accept_loop, name="ssh-askpass-broker", daemon=True)
        self._thread.start()

    def _accept_loop(self):
        while not self._closed:
            try:
                connection, _ = self._sock.accept()
            except OSError:
                break
            if self._closed:
                try:
                    connection.close()
                except OSError:
                    pass
                break
            threading.Thread(
                target=self._handle_client, args=(connection,),
                name="ssh-askpass-client", daemon=True).start()

    def _handle_client(self, connection):
        prompt_id = None
        try:
            connection.settimeout(10)
            buffer = b""
            while b"\n" not in buffer:
                chunk = connection.recv(4096)
                if not chunk:
                    return
                buffer += chunk
            message = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
            if not secrets.compare_digest(
                    str(message.get("token") or ""), self.token):
                return
            prompt_text = str(message.get("prompt") or "Password:").strip()
            host_id = str(message.get("host_id") or "")
            secret, rememberable = _prompt_flags(prompt_text)
            event = threading.Event()
            entry = {
                "id": prompt_id,
                "host_id": host_id,
                "prompt": prompt_text,
                "secret": secret,
                "rememberable": rememberable,
                "created_at": time.time(),
                "event": event,
                "result": None,
            }
            with self._lock:
                self._next += 1
                prompt_id = f"ssh-{self._next}"
                entry["id"] = prompt_id
                self._pending[prompt_id] = entry
            event.wait(timeout=300)
            result = entry.get("result")
            if not result:
                result = {"cancelled": True}
            connection.settimeout(5)
            connection.sendall(
                (json.dumps(result) + "\n").encode("utf-8"))
        except Exception:
            pass
        finally:
            if prompt_id is not None:
                with self._lock:
                    self._pending.pop(prompt_id, None)
            try:
                connection.close()
            except OSError:
                pass

    def pending(self):
        with self._lock:
            return [
                {key: item[key] for key in
                 ("id", "host_id", "prompt", "secret", "rememberable",
                  "created_at")}
                for item in self._pending.values()
            ]

    def respond(self, prompt_id, value, remember=False):
        with self._lock:
            entry = self._pending.pop(str(prompt_id or ""), None)
        if entry is None:
            return False
        if value is None:
            result = {"cancelled": True}
        else:
            text = str(value)
            result = {"value": text, "cancelled": False}
            if (remember and entry.get("rememberable")
                    and entry.get("host_id") and self._on_remember):
                try:
                    self._on_remember(entry["host_id"], text)
                except Exception:
                    pass
        entry["result"] = result
        entry["event"].set()
        return True

    def close(self):
        self._closed = True
        try:
            self._sock.close()
        except OSError:
            pass
        with self._lock:
            entries = list(self._pending.values())
            self._pending.clear()
        for entry in entries:
            entry["result"] = {"cancelled": True}
            entry["event"].set()
