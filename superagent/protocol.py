"""NDJSON protocol client: one bidirectional process per mini-code session."""
from __future__ import annotations

import json
import subprocess
import threading
from collections import deque


class TransportError(RuntimeError):
    """The protocol transport could not be spawned or is no longer writable."""


class ProtocolConnection:
    """Owns one subprocess (local or ssh) speaking mini-code's NDJSON protocol."""

    def __init__(self, spec, on_event, on_exit=None):
        self.spec = spec
        self._on_event = on_event
        self._on_exit = on_exit
        self._stdin_lock = threading.Lock()
        self._process = None
        self._closed = False
        self._exit_notified = False
        self._stderr_tail = deque(maxlen=160)
        self._reader_thread = None
        self._stderr_thread = None

    # -- lifecycle ---------------------------------------------------------

    def start(self):
        cmd = self.spec.get("cmd")
        if not cmd:
            raise TransportError("empty spawn command")
        try:
            self._process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.spec.get("cwd"),
                env=self.spec.get("env"),
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except (OSError, ValueError) as exc:
            raise TransportError(str(exc)) from exc
        self._reader_thread = threading.Thread(
            target=self._read_loop, name="superagent-proto-out", daemon=True)
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, name="superagent-proto-err", daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()
        return self

    def _read_stderr(self):
        process = self._process
        if process is None or process.stderr is None:
            return
        try:
            for line in process.stderr:
                text = line.rstrip("\n")
                if text:
                    self._stderr_tail.append(text)
        except (ValueError, OSError):
            pass

    def _read_loop(self):
        process = self._process
        if process is None or process.stdout is None:
            return
        try:
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    # Non-protocol output on stdout is unexpected, but keep the
                    # session alive and surface it as a diagnostic event.
                    self._dispatch({"type": "error",
                                    "message": "protocol line was not JSON: "
                                               + line[:300]})
                    continue
                if isinstance(event, dict):
                    self._dispatch(event)
                else:
                    self._dispatch({"type": "error",
                                    "message": "protocol message was not an object"})
        except (ValueError, OSError):
            pass
        finally:
            try:
                process.wait(timeout=1.0)
            except Exception:
                pass
            if (self._stderr_thread is not None
                    and self._stderr_thread is not threading.current_thread()):
                self._stderr_thread.join(timeout=0.5)
            self._close_streams()
            self._notify_exit()

    def _dispatch(self, event):
        try:
            self._on_event(event)
        except Exception:
            pass

    def _notify_exit(self):
        if self._exit_notified:
            return
        self._exit_notified = True
        if self._on_exit is not None:
            code = None
            if self._process is not None:
                code = self._process.poll()
            try:
                self._on_exit(code, self.stderr_tail())
            except Exception:
                pass

    def stderr_tail(self):
        return "\n".join(self._stderr_tail)

    def is_running(self):
        return bool(self._process is not None
                    and self._process.poll() is None
                    and not self._closed)

    # -- sending -----------------------------------------------------------

    def send(self, payload):
        if self._closed or self._process is None or self._process.stdin is None:
            raise TransportError("connection is closed")
        line = json.dumps(payload, ensure_ascii=False)
        with self._stdin_lock:
            try:
                self._process.stdin.write(line + "\n")
                self._process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                raise TransportError(f"connection lost: {exc}") from exc

    def prompt(self, text, message_id=None):
        payload = {"type": "prompt", "text": text}
        if message_id is not None:
            payload["id"] = message_id
        self.send(payload)

    def command(self, command, command_id=None, **fields):
        payload = {"type": "command", "command": command}
        payload.update(fields)
        if command_id is not None:
            payload["id"] = command_id
        self.send(payload)

    def respond(self, request_id, value):
        self.send({"type": "response", "id": request_id, "value": value})

    def cancel(self, request_id=None):
        payload = {"type": "cancel"}
        if request_id is not None:
            payload["id"] = request_id
        self.send(payload)

    def close(self, graceful=True):
        if self._closed:
            if self._process is not None and self._process.poll() is None:
                try:
                    self._process.terminate()
                except OSError:
                    pass
            return
        self._closed = True
        process = self._process
        if process is None:
            return
        try:
            if process.stdin is not None:
                process.stdin.close()
        except (OSError, ValueError):
            pass
        if graceful:
            try:
                process.wait(timeout=2.0)
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.terminate()
                process.wait(timeout=1.0)
            except Exception:
                pass
        if process.poll() is None:
            try:
                process.kill()
                process.wait(timeout=1.0)
            except Exception:
                pass
        self._close_streams()

    def _close_streams(self):
        process = self._process
        if process is None:
            return
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is None:
                continue
            try:
                stream.close()
            except (OSError, ValueError):
                pass
