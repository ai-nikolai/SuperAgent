"""SuperAgent backend tests: protocol, hosts (local + fake SSH), server."""
import hashlib
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from superagent import config as config_mod
from superagent import hosts as hosts_mod
from superagent.manager import Manager, NotFoundError
from superagent.server import start_server
from superagent.updater import Updater, UpdaterError
from superagent import shell as shell_mod


class MockLLM:
    """OpenAI-compatible streaming mock with scripted turns."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                body = json.dumps({"data": [{"id": "mock-model"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length) or b"{}")
                with outer.lock:
                    outer.requests.append(payload)
                    index = min(len(outer.requests) - 1,
                                len(outer.responses) - 1)
                    scripted = outer.responses[index]
                if callable(scripted):
                    scripted(self, payload)
                else:
                    self.stream_scripted(scripted)

            def stream_scripted(self, scripted):
                if scripted.get("kind") == "tool_call":
                    chunks = [
                        {"choices": [{"delta": {"tool_calls": [{
                            "index": 0,
                            "id": scripted.get("call_id", "call-1"),
                            "type": "function",
                            "function": {
                                "name": scripted["name"],
                                "arguments": scripted["arguments"],
                            },
                        }]}, "finish_reason": None}]},
                        {"choices": [{"delta": {},
                                      "finish_reason": "tool_calls"}]},
                        {"usage": {"prompt_tokens": 10,
                                   "completion_tokens": 2,
                                   "total_tokens": 12}, "choices": []},
                    ]
                else:
                    text = scripted.get("text", "")
                    chunks = [
                        {"choices": [{"delta": {"content": text},
                                      "finish_reason": None}]},
                        {"choices": [{"delta": {},
                                      "finish_reason": "stop"}]},
                        {"usage": {"prompt_tokens": 6,
                                   "completion_tokens": 3,
                                   "total_tokens": 9}, "choices": []},
                    ]
                if scripted.get("reasoning"):
                    chunks.insert(0, {"choices": [{"delta": {
                        "reasoning_content": scripted["reasoning"]},
                        "finish_reason": None}]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in chunks:
                    self.wfile.write(
                        ("data: " + json.dumps(chunk) + "\n\n").encode())
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def collect_until(chat, predicate, timeout=15.0, start_index=0):
    inbox, _ = chat.subscribe()
    events = []
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                event = inbox.get(timeout=0.2)
            except Exception:
                continue
            events.append(event)
            if predicate(event):
                return events
        raise AssertionError(
            "timed out; saw " + str([e.get("type") for e in events]))
    finally:
        chat.unsubscribe(inbox)


class SuperAgentBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="superagent-test-")
        self.old_home = os.environ.get("SUPERAGENT_HOME")
        self.old_mini_path = os.environ.get("MINI_CODE_PATH")
        os.environ["SUPERAGENT_HOME"] = os.path.join(self.tmp, "home")
        # Ensure the sibling mini-code checkout is found for local tests.
        sibling = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))),
            "mini-code-cli")
        if os.path.isdir(os.path.join(sibling, "mini_code_cli")):
            os.environ["MINI_CODE_PATH"] = sibling
        self.cache = os.path.join(self.tmp, "cache")
        self.llm = None
        self.manager = None

    def tearDown(self):
        if self.manager is not None:
            try:
                self.manager.close_all()
            except Exception:
                pass
        if self.llm is not None:
            self.llm.close()
        if self.old_home is None:
            os.environ.pop("SUPERAGENT_HOME", None)
        else:
            os.environ["SUPERAGENT_HOME"] = self.old_home
        if self.old_mini_path is None:
            os.environ.pop("MINI_CODE_PATH", None)
        else:
            os.environ["MINI_CODE_PATH"] = self.old_mini_path
        shutil.rmtree(self.tmp, ignore_errors=True)

    def local_manager(self):
        self.manager = Manager()
        self.manager.upsert_host({
            "id": "local", "kind": "local", "workdir": self.tmp,
            "extra_args": f"--cache-dir {self.cache}",
        })
        return self.manager

    def chat_options(self, **extra):
        options = {"model": "mock-model", "url": self.llm.url,
                   "auto_mode": True}
        options.update(extra)
        return options


class VersionTest(unittest.TestCase):
    def test_package_version_matches_pyproject(self):
        """`superagent --version` reads __version__, the release reads pyproject.

        They drifted once (0.1.41 shipped binaries reporting 0.1.40), so the two
        are pinned together here and again in the release workflow.
        """
        import re
        import superagent
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        text = open(os.path.join(root, "pyproject.toml"), encoding="utf-8").read()
        match = re.search(r'(?m)^version = "([^"]+)"', text)
        self.assertIsNotNone(match, "no static version in pyproject.toml")
        self.assertEqual(
            superagent.__version__, match.group(1),
            "bump superagent/__init__.py __version__ together with pyproject.toml")


class HostBuilderTest(SuperAgentBase):
    def test_build_mc_args(self):
        args = hosts_mod.build_mc_args(
            "/tmp/project", resume_session="sid",
            options={"ask_permission": True, "enable_shell": True,
                     "full_file_access": True, "plan": True,
                     "auto_mode": True, "model": "m",
                     "url": "http://x", "extra_args": "--verbose"},
            host={"extra_args": "--compaction-strategy predict-files"})
        self.assertEqual(args[:4],
                         ["--protocol", "--allowed-dir", "/tmp/project",
                          "--restore-session"])
        self.assertIn("--ask-permission", args)
        self.assertIn("--enable-shell", args)
        self.assertIn("--full-file-access", args)
        self.assertIn("--plan", args)
        self.assertIn("--auto-mode", args)
        self.assertIn("--verbose", args)
        self.assertIn("predict-files", args)

    def test_relaunch_env_drops_stale_pyinstaller_extraction_vars(self):
        from superagent import __main__ as main_mod
        old_env = dict(os.environ)
        try:
            os.environ["_PYI_ARCHIVE_FILE"] = "/Applications/SuperAgent.app/Contents/MacOS/SuperAgent"
            os.environ["_PYI_APPLICATION_HOME_DIR"] = "/tmp/_MEIold"
            os.environ["_PYI_PARENT_PROCESS_LEVEL"] = "1"
            os.environ["_MEIPASS2"] = "/tmp/_MEIold"
            os.environ["KEEP_ME"] = "yes"
            env = main_mod._relaunch_env()
            self.assertNotIn("_PYI_ARCHIVE_FILE", env)
            self.assertNotIn("_PYI_APPLICATION_HOME_DIR", env)
            self.assertNotIn("_PYI_PARENT_PROCESS_LEVEL", env)
            self.assertNotIn("_MEIPASS2", env)
            self.assertEqual(env.get("KEEP_ME"), "yes")
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_local_and_remote_paths_include_common_tool_directories(self):
        env = hosts_mod._local_env(
            {"id": "local", "kind": "local",
             "environment": {"PATH": "/custom/bin", "CUSTOM": "1"}},
            {})
        parts = env["PATH"].split(os.pathsep)
        self.assertEqual(parts[0], "/custom/bin")
        for expected in ("/opt/homebrew/bin", "/usr/local/bin",
                         os.path.expanduser("~/.local/bin")):
            self.assertIn(expected, parts)
        self.assertEqual(env["CUSTOM"], "1")
        remote = hosts_mod._remote_script(
            {"id": "remote", "kind": "ssh"},
            {"type": "module", "python": "python3"}, "~",
            ["--protocol"])
        for expected in ("/opt/homebrew/bin", "/usr/local/bin",
                         "$HOME/.local/bin", "$HOME/.cargo/bin"):
            self.assertIn(expected, remote)

    def test_ssh_command_options_and_remote_spec_rendering(self):
        host = {
            "id": "h", "kind": "ssh", "ssh_target": "me@example.com",
            "port": 2222, "identity_file": "~/.ssh/key",
            "ssh_options": "-o ProxyJump=bastion",
            "environment": {"FOO": "a b"},
            "remote_zipapp": ".local/share/superagent/mini_code.pyz",
        }
        base = hosts_mod.ssh_base_command(host)
        self.assertEqual(base[0], "ssh")
        self.assertIn("BatchMode=yes", base)
        self.assertIn("ServerAliveInterval=15", base)
        self.assertIn("2222", base)
        self.assertIn(os.path.expanduser("~/.ssh/key"), base)
        self.assertIn("ProxyJump=bastion", base)
        self.assertEqual(base[-1], "me@example.com")
        module_spec = {"type": "module", "python": "python3.12"}
        cmd = hosts_mod.remote_spec_command(
            module_spec, host,
            ["--protocol", "--allowed-dir", hosts_mod.WORKDIR_PLACEHOLDER,
             "some value"])
        self.assertIn("python3.12 -m mini_code_cli", cmd)
        self.assertIn('"$WD"', cmd)
        self.assertIn("'some value'", cmd)
        zip_spec = {"type": "zipapp", "python": "python3"}
        cmd = hosts_mod.remote_spec_command(
            zip_spec, host, ["--protocol", "--allowed-dir",
                             hosts_mod.WORKDIR_PLACEHOLDER])
        self.assertIn('"$HOME"/.local/share/superagent/mini_code.pyz', cmd)

    def test_ssh_password_uses_askpass_and_stays_private(self):
        manager = Manager()
        host = manager.upsert_host({
            "kind": "ssh", "name": "Password Box",
            "ssh_target": "me@example.com", "ssh_password": "s3cret",
        })
        self.assertTrue(host["has_ssh_password"])
        self.assertNotIn("ssh_password", host)
        stored = manager.get_host(host["id"])
        self.assertEqual(stored["ssh_password"], "s3cret")
        base = hosts_mod.ssh_base_command(stored)
        self.assertIn("BatchMode=no", base)
        self.assertIn("StrictHostKeyChecking=accept-new", base)
        env, pass_file = hosts_mod._prepare_ssh_env(stored)
        try:
            self.assertTrue(os.path.exists(pass_file))
            self.assertEqual(stat.S_IMODE(os.stat(pass_file).st_mode), 0o600)
            out = __import__("subprocess").run(
                [env["SSH_ASKPASS"], "Password:"], env=env,
                capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertEqual(out.stdout, "s3cret\n")
        finally:
            try:
                os.unlink(pass_file)
            except OSError:
                pass
        cleared = manager.upsert_host({
            "id": host["id"], "kind": "ssh", "name": "Password Box",
            "ssh_target": "me@example.com", "clear_ssh_password": True,
        })
        self.assertFalse(cleared["has_ssh_password"])
        self.assertEqual(
            manager.get_host(host["id"]).get("ssh_password"), "")

    def test_dynamic_ssh_askpass_broker_prompts_and_cancels(self):
        import subprocess
        from superagent.ssh_prompts import AskpassBroker, _prompt_flags
        self.assertEqual(_prompt_flags("Verification code:"), (True, False))
        self.assertEqual(_prompt_flags("Password:"), (True, True))
        remembered = []
        broker = AskpassBroker(
            on_remember=lambda host_id, password: remembered.append(
                (host_id, password)))
        hosts_mod.set_askpass_broker(broker.host, broker.port, broker.token)
        try:
            host = {"id": "remote-x", "kind": "ssh",
                    "ssh_target": "u@example.com"}
            base = hosts_mod.ssh_base_command(host)
            self.assertIn("BatchMode=no", base)
            env, pass_file = hosts_mod._prepare_ssh_env(host)
            self.assertIsNone(pass_file)
            proc = subprocess.Popen(
                [sys.executable, "-m", "superagent", "--ssh-askpass",
                 "Password:"],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True)
            deadline = time.time() + 8
            prompt = None
            while time.time() < deadline and prompt is None:
                pending = broker.pending()
                if pending:
                    prompt = pending[0]
                else:
                    time.sleep(0.05)
            self.assertIsNotNone(prompt)
            self.assertEqual(prompt["host_id"], "remote-x")
            self.assertTrue(prompt["rememberable"])
            broker.respond(prompt["id"], "dynamic-secret", remember=True)
            out, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, err)
            self.assertEqual(out, "dynamic-secret\n")
            self.assertEqual(remembered, [("remote-x", "dynamic-secret")])
            # Cancelling the prompt makes ssh fail cleanly.
            env2, _ = hosts_mod._prepare_ssh_env(host)
            proc2 = subprocess.Popen(
                [sys.executable, "-m", "superagent", "--ssh-askpass",
                 "Password:"],
                env=env2, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True)
            deadline = time.time() + 8
            prompt2 = None
            while time.time() < deadline and prompt2 is None:
                pending = broker.pending()
                if pending:
                    prompt2 = pending[0]
                else:
                    time.sleep(0.05)
            self.assertIsNotNone(prompt2)
            broker.respond(prompt2["id"], None)
            proc2.communicate(timeout=10)
            self.assertNotEqual(proc2.returncode, 0)
        finally:
            hosts_mod.clear_askpass_broker()
            broker.close()

    def test_ssl_context_loads_ca_certificates(self):
        from mini_code_cli import utils as mini_utils
        from superagent import updater
        self.assertTrue(mini_utils._ssl_context().get_ca_certs())
        self.assertTrue(updater._ssl_context().get_ca_certs())

    def test_app_icon_assets_exist(self):
        for name in ("icon.png", "icon.ico", "icon.icns"):
            path = shell_mod._icon_file(name)
            self.assertTrue(path, name)
            self.assertTrue(os.path.isfile(path), name)
            self.assertGreater(os.path.getsize(path), 1000, name)

    def test_build_zipapp_runs(self):
        source = hosts_mod.resolve_local_source()
        if not source:
            self.skipTest("mini-code checkout not available")
        payload = hosts_mod.build_mini_code_zipapp(source)
        self.assertGreater(len(payload), 1000)
        path = os.path.join(self.tmp, "mini_code.pyz")
        with open(path, "wb") as handle:
            handle.write(payload)
        result = __import__("subprocess").run(
            [sys.executable, path, "--list-sessions", "--cache-dir",
             os.path.join(self.tmp, "empty-cache")],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["sessions"], [])

    def test_multiple_hosts_can_be_added(self):
        manager = Manager()
        manager.upsert_host({"kind": "ssh", "name": "Server A",
                             "ssh_target": "a@example.com",
                             "workdir": "/srv/a"})
        manager.upsert_host({"kind": "ssh", "name": "Server B",
                             "ssh_target": "b@example.com",
                             "workdir": "/srv/b"})
        hosts = manager.state()["hosts"]
        self.assertEqual([h["id"] for h in hosts],
                         ["local", "server-a", "server-b"])
        self.assertEqual([h.get("ssh_target") for h in hosts
                          if h["kind"] == "ssh"],
                         ["a@example.com", "b@example.com"])

    def test_installed_mini_code_runtime_supports_protocol(self):
        bundled = hosts_mod.installed_mini_code_source()
        self.assertIsNotNone(bundled)
        self.assertTrue(os.path.isdir(
            os.path.join(bundled, "mini_code_cli")))
        env = {
            "PYTHONPATH": bundled,
            "PATH": os.environ.get("PATH", ""),
            "HOME": self.tmp,
        }
        result = __import__("subprocess").run(
            [sys.executable, "-m", "mini_code_cli", "--list-sessions",
             "--cache-dir", os.path.join(self.tmp, "empty-cache")],
            capture_output=True, text=True, timeout=20, env=env,
            cwd=self.tmp)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["sessions"], [])
        help_result = __import__("subprocess").run(
            [sys.executable, "-m", "mini_code_cli", "--help"],
            capture_output=True, text=True, timeout=20, env=env, cwd=self.tmp)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("--protocol", help_result.stdout)
        payload = hosts_mod.build_mini_code_zipapp(bundled)
        self.assertGreater(len(payload), 1000)


class ChatFlowTest(SuperAgentBase):
    def test_streaming_settings_and_sessions(self):
        self.llm = MockLLM([{"text": "Hello from SuperAgent"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        chat = manager.get_chat(snapshot["id"])
        self.assertEqual(snapshot["transport"]["status"], "connected")
        self.assertTrue(snapshot["mini_session_id"])
        # Subscribe before prompting so no event is missed.
        inbox, snap = chat.subscribe()
        try:
            self.assertIn("transcript", snap)
            chat.send_prompt("hi")
            events = []
            deadline = time.time() + 12
            got_end = False
            got_state = False
            while time.time() < deadline:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                events.append(event)
                if event.get("type") == "turn.end":
                    got_end = True
                if event.get("type") == "state":
                    got_state = True
                if got_end and got_state:
                    break
            self.assertTrue(got_end and got_state,
                            [e.get("type") for e in events])
            types = [e["type"] for e in events]
            self.assertIn("user.message", types)
            self.assertIn("assistant.delta", types)
            self.assertIn("assistant.message", types)
            final = chat.snapshot()
            messages = [e for e in final["transcript"]
                        if e["type"] == "message"]
            self.assertEqual([m["role"] for m in messages],
                             ["user", "assistant"])
            self.assertEqual(messages[0]["content"], "hi")
            self.assertEqual(messages[1]["content"],
                             "Hello from SuperAgent")
            self.assertTrue(all(entry.get("created_at") > 0
                                for entry in messages))
            self.assertEqual(final["state"]["usage"]["total_tokens"], 9)
            self.assertEqual(final["title"], "hi")
            breakdown = final["state"]["context"]["breakdown"]
            self.assertGreater(breakdown["system prompt"], 0)
            self.assertGreater(breakdown["user messages"], 0)
            self.assertGreater(breakdown["assistant messages"], 0)
            # Streaming was requested from the model server.
            self.assertTrue(self.llm.requests[0].get("stream"))
        finally:
            chat.unsubscribe(inbox)
        # Settings round-trip: every strategy and option is exposed.
        settings = chat.get_settings()
        by_name = {row["name"]: row for row in settings}
        for required in (
                "model", "url", "api-key", "temperature", "max-tokens",
                "max-context-tokens", "plan", "plan-strategy",
                "strict-verify", "allow-nudge", "nudge-limit",
                "compaction-strategy", "enable-shell", "full-file-access",
                "enable-subagents", "enable-skills", "sudo",
                "ask-permission", "background",
                "tool-timeout", "llm-timeout", "display-mode",
                "runtime-strategy", "dynamic-todo-tracking", "auto-mode",
                "scratchpad"):
            self.assertIn(required, by_name)
        self.assertIn("plan-verify2", by_name["plan-strategy"]["choices"])
        self.assertIn("predict-files",
                      by_name["compaction-strategy"]["choices"])
        self.assertTrue(by_name["plan-strategy"]["label"])
        self.assertTrue(by_name["plan-strategy"]["help"])
        self.assertIn("plan-verify2",
                      by_name["plan-strategy"]["choice_help"])
        self.assertEqual(by_name["display-mode"]["group"], "Display")
        self.assertEqual(settings[-1]["name"], "display-mode")
        self.assertEqual(by_name["display-mode"]["choices"],
                         ["normal", "verbose", "collapsed"])
        result = chat.set_settings({
            "display-mode": "collapsed",
            "compaction-strategy": "predict-files",
            "plan-strategy": "open-plan",
            "runtime-strategy": "prompt-change-plan",
            "max-context-tokens": "50000",
            "full-file-access": "on",
        })
        self.assertTrue(result["ok"])
        self.assertTrue(result["state"]["full_file_access"])
        by_name = {row["name"]: row for row in chat.get_settings()}
        self.assertEqual(by_name["compaction-strategy"]["value"],
                         "predict-files")
        self.assertEqual(by_name["plan-strategy"]["value"], "open-plan")
        self.assertEqual(by_name["runtime-strategy"]["value"],
                         "prompt-change-plan")
        self.assertEqual(by_name["max-context-tokens"]["value"], "50000")
        self.assertEqual(by_name["display-mode"]["value"], "collapsed")
        self.assertEqual(by_name["full-file-access"]["value"], "on")
        self.assertEqual(result["state"]["display_mode"], "collapsed")
        # Session listing includes workdir metadata for restoring.
        sessions = manager.list_sessions("local", self.tmp)
        found = [s for s in sessions
                 if s["id"] == snapshot["mini_session_id"]]
        self.assertTrue(found)
        self.assertEqual(os.path.realpath(found[0]["allowed_dir"]),
                         os.path.realpath(self.tmp))
        # Restoring a session after closing it works and keeps the transcript.
        manager.close_chat(snapshot["id"])
        restored_snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "resume_session_id": snapshot["mini_session_id"],
            "options": {},
        })
        self.assertTrue(restored_snapshot["state"]["restored"])
        restored = manager.get_chat(restored_snapshot["id"])
        contents = [e.get("content") for e in restored.transcript
                    if e.get("type") == "message"]
        self.assertIn("hello from superagent", " ".join(contents).lower())
        manager.close_chat(restored_snapshot["id"])

    def test_session_keeps_running_when_switching_and_reattaches_live_chat(self):
        started = threading.Event()
        release = threading.Event()

        def slow(handler, payload):
            started.set()
            release.wait(10)
            handler.stream_scripted({"text": "background reply"})

        self.llm = MockLLM([slow])
        manager = self.local_manager()
        first = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        other = None
        try:
            first_chat = manager.get_chat(first["id"])
            first_chat.send_prompt("keep running")
            self.assertTrue(started.wait(5))
            # Adding a host and opening another session must not stop it.
            manager.upsert_host({
                "id": "other-host", "kind": "ssh", "name": "Other",
                "ssh_target": "example@example.com",
            })
            other = manager.open_chat({
                "host_id": "local", "workdir": self.tmp,
                "options": self.chat_options(),
            })
            self.assertNotEqual(other["id"], first["id"])
            self.assertTrue(first_chat.busy)
            # Returning to the first session reattaches to its live chat.
            reattached = manager.open_chat({
                "host_id": "local", "workdir": self.tmp,
                "resume_session_id": first["mini_session_id"],
                "options": {},
            })
            self.assertEqual(reattached["id"], first["id"])
            self.assertTrue(reattached["busy"])
            release.set()
            deadline = time.time() + 15
            while time.time() < deadline:
                snap = first_chat.snapshot()
                if (not snap["busy"] and any(
                        e.get("type") == "message"
                        and e.get("role") == "assistant"
                        and e.get("content") == "background reply"
                        for e in snap["transcript"])):
                    break
                time.sleep(0.15)
            snap = first_chat.snapshot()
            self.assertFalse(snap["busy"])
            self.assertTrue(any(
                e.get("type") == "message"
                and e.get("role") == "assistant"
                and e.get("content") == "background reply"
                for e in snap["transcript"]))
        finally:
            release.set()
            manager.close_chat(first["id"])
            if other is not None:
                manager.close_chat(other["id"])

    def test_queued_prompts_are_exposed_and_cleared_when_consumed(self):
        started = threading.Event()
        release = threading.Event()

        def slow(handler, payload):
            started.set()
            release.wait(10)
            handler.stream_scripted({"text": "first reply"})

        self.llm = MockLLM([slow, {"text": "second reply"},
                            {"text": "third reply"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("first")
            self.assertTrue(started.wait(5))
            first = chat.send_prompt("queued one")
            second = chat.send_prompt("queued two")
            self.assertTrue(first.get("queued"))
            self.assertTrue(second.get("queued"))
            queued = chat.snapshot()["queued"]
            self.assertEqual([item["text"] for item in queued],
                             ["queued one", "queued two"])
            queue_events = []
            deadline = time.time() + 5
            while time.time() < deadline:
                if any(len(e.get("queued") or []) == 2
                       for e in queue_events):
                    break
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "queue.updated":
                    queue_events.append(event)
            self.assertTrue(queue_events)
            self.assertEqual([item["text"] for item in queue_events[-1]["queued"]],
                             ["queued one", "queued two"])
            release.set()
            deadline = time.time() + 20
            while time.time() < deadline:
                snap = chat.snapshot()
                if (not snap["busy"] and not snap["queued"]
                        and any(e.get("type") == "message"
                                and e.get("role") == "assistant"
                                and e.get("content") == "third reply"
                                for e in snap["transcript"])):
                    break
                time.sleep(0.15)
            snap = chat.snapshot()
            self.assertEqual(snap["queued"], [])
            user_texts = [e.get("content") for e in snap["transcript"]
                          if e.get("type") == "message"
                          and e.get("role") == "user"]
            self.assertEqual(user_texts,
                             ["first", "queued one", "queued two"])
        finally:
            release.set()
            chat.unsubscribe(inbox)
            manager.close_chat(snapshot["id"])

    def test_session_state_lists_available_skills(self):
        skill_dir = os.path.join(self.tmp, ".mini", "demo")
        os.makedirs(skill_dir)
        with open(os.path.join(skill_dir, "skill.md"), "w",
                  encoding="utf-8") as handle:
            handle.write("# Demo Skill\n\nSummary: Does demo things.\n")
        self.llm = MockLLM([{"text": "ok"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(skills=True),
        })
        try:
            self.assertTrue(snapshot["state"]["skills_enabled"])
            self.assertEqual(snapshot["state"]["skills"], [{
                "name": "demo",
                "title": "Demo Skill",
                "description": "Does demo things.",
                "scripts": [],
            }])
        finally:
            manager.close_chat(snapshot["id"])

    def test_previous_thoughts_are_kept_per_step_and_after_restore(self):
        target = os.path.join(self.tmp, "thoughts.txt")
        with open(target, "w", encoding="utf-8") as handle:
            handle.write("hello\n")
        self.llm = MockLLM([
            {"kind": "tool_call", "call_id": "c1", "name": "read_file",
             "arguments": json.dumps({"file_path": target}),
             "reasoning": "first thought before reading"},
            {"text": "Done", "reasoning": "second thought before replying"},
        ])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        chat = manager.get_chat(snapshot["id"])
        restored_snapshot = None
        try:
            chat.send_prompt("read it")
            collect_until(chat, lambda e: e.get("type") == "turn.end")
            final = chat.snapshot()
            assistant = [e for e in final["transcript"]
                         if e.get("type") == "message"
                         and e.get("role") == "assistant"]
            self.assertEqual(len(assistant), 2)
            self.assertEqual(assistant[0].get("content"), "")
            self.assertEqual(assistant[0].get("reasoning"),
                             "first thought before reading")
            self.assertEqual(assistant[1].get("content"), "Done")
            self.assertEqual(assistant[1].get("reasoning"),
                             "second thought before replying")
            # Reload/restore keeps every previous thought readable.
            manager.close_chat(snapshot["id"])
            restored_snapshot = manager.open_chat({
                "host_id": "local", "workdir": self.tmp,
                "resume_session_id": snapshot["mini_session_id"],
                "options": {},
            })
            restored = [e for e in restored_snapshot["transcript"]
                        if e.get("type") == "message"
                        and e.get("role") == "assistant"]
            self.assertEqual(
                [e.get("reasoning") for e in restored],
                ["first thought before reading",
                 "second thought before replying"])
        finally:
            if snapshot["id"] in manager.chats:
                manager.close_chat(snapshot["id"])
            if (restored_snapshot is not None
                    and restored_snapshot["id"] in manager.chats):
                manager.close_chat(restored_snapshot["id"])

    def test_open_chat_keeps_full_file_access_option(self):
        self.llm = MockLLM([{"text": "ok"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(full_file_access=True),
        })
        try:
            self.assertTrue(snapshot["options"]["full_file_access"])
            self.assertTrue(snapshot["state"]["full_file_access"])
            prompt = snapshot["state"].get("model")
            self.assertTrue(prompt)
        finally:
            manager.close_chat(snapshot["id"])

    def test_settings_save_pauses_and_resumes_busy_turn(self):
        self.llm = MockLLM([
            {"kind": "tool_call", "call_id": "c1",
             "name": "run_shell_command",
             "arguments": json.dumps({"command": "sleep 1"})},
            {"text": "resumed reply"},
        ])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(enable_shell=True),
        })
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("run a slow tool")
            deadline = time.time() + 8
            started = False
            while time.time() < deadline and not started:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "tool.start"
                        and event.get("name") == "run_shell_command"):
                    started = True
            self.assertTrue(started)
            result = manager.update_chat_settings(
                chat.id, {"display-mode": "collapsed"})
            self.assertTrue(result["ok"])
            self.assertEqual(result["state"]["display_mode"], "collapsed")
            deadline = time.time() + 12
            replied = False
            ended = False
            while time.time() < deadline and not (replied and ended):
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "assistant.message"
                        and event.get("content") == "resumed reply"):
                    replied = True
                if event.get("type") == "turn.end":
                    ended = True
            self.assertTrue(replied and ended)
            self.assertFalse(chat.paused)
        finally:
            chat.unsubscribe(inbox)
            manager.close_chat(snapshot["id"])

    def test_global_model_providers_and_apply_to_session(self):
        self.llm = MockLLM([{"text": "provider reply"}])
        manager = self.local_manager()
        saved = manager.upsert_provider({
            "name": "Mock Provider",
            "base_url": self.llm.url,
            "model": "mock-model",
            "api_key": "sk-test-secret-123456",
        })
        self.assertTrue(saved["default_provider"])
        self.assertTrue(saved["provider"]["has_api_key"])
        self.assertNotIn("api_key", saved["provider"])
        self.assertNotIn("sk-test-secret", json.dumps(manager.state()))
        with open(config_mod.config_path(), "r", encoding="utf-8") as handle:
            stored = json.load(handle)
        self.assertEqual(stored["providers"][0]["api_key"],
                         "sk-test-secret-123456")
        provider_id = saved["provider"]["id"]
        # A new chat launched with only provider_id gets URL/model/key.
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "provider_id": provider_id,
            "options": {"auto_mode": True},
        })
        self.assertEqual(snapshot["provider_id"], provider_id)
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("hi provider")
            deadline = time.time() + 12
            got = False
            while time.time() < deadline and not got:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "assistant.message"
                        and event.get("content") == "provider reply"):
                    got = True
            self.assertTrue(got)
            settings = {row["name"]: row for row in chat.get_settings()}
            self.assertEqual(settings["model"]["value"], "mock-model")
            self.assertEqual(settings["url"]["value"], self.llm.url.rstrip("/"))
            # Add a second provider, make it default, and apply it live.
            second = manager.upsert_provider({
                "name": "Second Provider",
                "base_url": self.llm.url,
                "model": "model-two",
                "set_default": True,
            })
            self.assertEqual(second["default_provider"],
                             second["provider"]["id"])
            self.assertEqual(len(second["providers"]), 2)
            self.assertEqual(
                [p["name"] for p in manager.providers_state()["providers"]],
                ["Mock Provider", "Second Provider"])
            self.assertNotIn("sk-test-secret", json.dumps(manager.state()))
            manager.apply_provider_to_chat(chat.id, second["provider"]["id"])
            deadline = time.time() + 8
            while time.time() < deadline:
                if chat.state.get("model") == "model-two":
                    break
                time.sleep(0.1)
            self.assertEqual(chat.state.get("model"), "model-two")
            self.assertEqual(chat.provider_id, second["provider"]["id"])
            self.assertEqual(
                manager.providers_state()["default_provider"],
                second["provider"]["id"])
            # Editing provider fields in Session settings keeps them sticky.
            saved_settings = manager.update_chat_settings(
                chat.id, {"model": "model-three"})
            self.assertEqual(saved_settings["provider_id"],
                             second["provider"]["id"])
            self.assertEqual(
                manager.providers_state()["default_provider"],
                second["provider"]["id"])
            self.assertEqual(
                manager.get_provider(second["provider"]["id"])["model"],
                "model-three")
            listed = manager.list_sessions("local", workdir=self.tmp)
            session_row = next(
                row for row in listed if row["id"] == chat.mini_session_id)
            self.assertEqual(session_row["provider_id"],
                             second["provider"]["id"])
            # Deleting the default provider clears the default.
            state = manager.delete_provider(second["provider"]["id"])
            self.assertIsNone(state["default_provider"])
        finally:
            chat.unsubscribe(inbox)
            manager.close_chat(snapshot["id"])

    def test_delete_session_removes_files_and_closes_active_chat(self):
        self.llm = MockLLM([{"text": "hello"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("hi")
            deadline = time.time() + 12
            got = False
            while time.time() < deadline and not got:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "assistant.message"
                        and event.get("content") == "hello"):
                    got = True
            self.assertTrue(got)
            session_id = chat.mini_session_id
            session_dir = chat.state.get("session_dir")
            self.assertTrue(session_id)
            self.assertTrue(os.path.isdir(session_dir))
            listed = manager.list_sessions("local", workdir=self.tmp)
            self.assertTrue(any(row["id"] == session_id for row in listed))
            # Archiving is persisted in config and removed by unarchive/delete.
            archived = manager.archive_session(
                "local", session_id, "hi", self.tmp)
            self.assertTrue(archived["ok"])
            self.assertTrue(any(
                row["host_id"] == "local" and row["id"] == session_id
                for row in manager.state()["archived_sessions"]))
            reloaded = config_mod.load_config()
            self.assertIn(f"local:{session_id}",
                          reloaded["archived_sessions"])
            self.assertEqual(reloaded["archived_sessions"][
                f"local:{session_id}"]["title"], "hi")
            unarchived = manager.unarchive_session("local", session_id)
            self.assertEqual(unarchived["archived_sessions"], [])
            self.assertNotIn(f"local:{session_id}",
                             config_mod.load_config()["archived_sessions"])
            manager.archive_session("local", session_id, "hi")
            result = manager.delete_session("local", session_id)
            self.assertEqual(result["id"], session_id)
            self.assertEqual(result["archived_sessions"], [])
            self.assertFalse(os.path.exists(session_dir))
            with self.assertRaises(NotFoundError):
                manager.get_chat(snapshot["id"])
            listed = manager.list_sessions("local", workdir=self.tmp)
            self.assertFalse(any(row["id"] == session_id for row in listed))
            with self.assertRaises(hosts_mod.HostError):
                manager.delete_session("local", session_id)
        finally:
            chat.unsubscribe(inbox)
            if snapshot["id"] in manager.chats:
                manager.close_chat(snapshot["id"])

    def test_permission_allow_and_deny(self):
        target = os.path.join(self.tmp, "hello.txt")
        self.llm = MockLLM([
            {"kind": "tool_call", "call_id": "c1", "name": "write_file",
             "arguments": json.dumps({"file_path": target,
                                      "content": "hi there"})},
            {"text": "finished"},
        ])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(ask_permission=True),
        })
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("write the file")
            deadline = time.time() + 12
            request = None
            events = []
            while time.time() < deadline and request is None:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                events.append(event)
                if event.get("type") == "permission.request":
                    request = event
            self.assertIsNotNone(request)
            self.assertEqual(request["name"], "write_file")
            self.assertEqual(request["params"]["file_path"], target)
            chat.respond(request["id"], True)
            deadline = time.time() + 12
            done = False
            while time.time() < deadline and not done:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                events.append(event)
                if event.get("type") == "turn.end":
                    done = True
            self.assertTrue(done)
            with open(target, "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "hi there")
            tools = [e for e in chat.transcript if e["type"] == "tool"]
            self.assertTrue(any(t["name"] == "write_file"
                                and t["status"] == "ok" for t in tools))
        finally:
            chat.unsubscribe(inbox)
            manager.close_chat(snapshot["id"])

    def test_cancel_and_reconnect(self):
        release = threading.Event()

        def slow(handler, payload):
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            try:
                handler.wfile.write(
                    b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n')
                handler.wfile.flush()
                release.wait(8)
            except Exception:
                pass

        self.llm = MockLLM([slow, {"text": "after cancel"}])
        manager = self.local_manager()
        snapshot = manager.open_chat({
            "host_id": "local", "workdir": self.tmp,
            "options": self.chat_options(),
        })
        chat = manager.get_chat(snapshot["id"])
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("slow please")
            deadline = time.time() + 10
            saw_delta = False
            while time.time() < deadline and not saw_delta:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "assistant.delta":
                    saw_delta = True
            self.assertTrue(saw_delta)
            chat.send_cancel()
            deadline = time.time() + 6
            cancelled = False
            while time.time() < deadline and not cancelled:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "turn.end" and event.get("cancelled"):
                    cancelled = True
            self.assertTrue(cancelled)
            release.set()
            # Wait for the state event after the cancelled turn.
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "state":
                    break
            # Session survives and answers the next prompt.
            chat.send_prompt("next")
            deadline = time.time() + 10
            got_final = False
            while time.time() < deadline and not got_final:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "assistant.message"
                        and event.get("content") == "after cancel"):
                    got_final = True
            self.assertTrue(got_final)
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "turn.end":
                    break
            # Now kill the transport; the manager must auto-reconnect with
            # --restore-session and keep the transcript.
            session_id = chat.mini_session_id
            chat.connection._process.kill()
            deadline = time.time() + 16
            reconnected = False
            while time.time() < deadline and not reconnected:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "ready":
                    reconnected = True
            self.assertTrue(reconnected)
            self.assertEqual(chat.mini_session_id, session_id)
            self.assertTrue(chat.connected)
            contents = [e.get("content") for e in chat.transcript
                        if e.get("type") == "message"]
            self.assertIn("after cancel", contents)
        finally:
            release.set()
            chat.unsubscribe(inbox)
            manager.close_chat(snapshot["id"])


class FakeSshTest(SuperAgentBase):
    def setUp(self):
        super().setUp()
        self.remote_home = os.path.join(self.tmp, "remote-home")
        os.makedirs(os.path.join(self.remote_home, "project"))
        fake_bin = os.path.join(self.tmp, "bin")
        os.makedirs(fake_bin)
        ssh_path = os.path.join(fake_bin, "ssh")
        with open(ssh_path, "w", encoding="utf-8") as handle:
            handle.write(
                "#!/bin/sh\n"
                "while [ $# -gt 0 ]; do\n"
                "  case \"$1\" in\n"
                "    -T) shift ;;\n"
                "    -o|-p|-i) shift 2 ;;\n"
                "    -*) shift ;;\n"
                "    *) shift; break ;;\n"
                "  esac\n"
                "done\n"
                "export HOME=\"$FAKE_SSH_HOME\"\n"
                "export PATH=\"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin\"\n"
                "exec sh -c \"$*\"\n")
        os.chmod(ssh_path, 0o755)
        self.old_path = os.environ.get("PATH")
        self.old_fake_home = os.environ.get("FAKE_SSH_HOME")
        os.environ["PATH"] = fake_bin + os.pathsep + (self.old_path or "")
        os.environ["FAKE_SSH_HOME"] = self.remote_home

    def tearDown(self):
        super().tearDown()
        if self.old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = self.old_path
        if self.old_fake_home is None:
            os.environ.pop("FAKE_SSH_HOME", None)
        else:
            os.environ["FAKE_SSH_HOME"] = self.old_fake_home

    def test_install_probe_and_run_session_over_fake_ssh(self):
        source = hosts_mod.resolve_local_source()
        if not source:
            self.skipTest("mini-code checkout not available")
        self.llm = MockLLM([{"text": "hello from remote"}])
        self.manager = Manager()
        host = self.manager.upsert_host({
            "id": "remote", "kind": "ssh", "name": "Remote",
            "ssh_target": "fakehost", "workdir": "~/project",
            # Do not point the fake remote at this interpreter: the package
            # under test is installed into it, while the simulated remote
            # starts without mini-code and must probe as unavailable until
            # the zipapp is uploaded.
            "python": "", "mini_code_source": source,
        })
        full_host = self.manager.get_host("remote")
        # Before installing there is no mini-code on the simulated remote.
        before = hosts_mod.probe_host(full_host, self.manager.config)
        self.assertFalse(before["ok"])
        installed = hosts_mod.install_remote_zipapp(full_host,
                                                    self.manager.config)
        self.assertTrue(installed["ok"])
        self.assertTrue(os.path.isfile(os.path.join(
            self.remote_home, ".local", "share", "superagent",
            "mini_code.pyz")))
        after = self.manager.test_host("remote")
        self.assertTrue(after["ok"], after)
        # The remote spec is resolved and spawn spec uses the zipapp.
        spec = hosts_mod.resolve_remote_spec(full_host)
        self.assertEqual(spec["type"], "zipapp")
        snapshot = self.manager.open_chat({
            "host_id": "remote", "workdir": "~/project",
            "options": {"model": "mock-model", "url": self.llm.url,
                        "auto_mode": True},
            "ready_timeout": 15,
        })
        chat = self.manager.get_chat(snapshot["id"])
        self.assertEqual(snapshot["transport"]["status"], "connected")
        inbox, _ = chat.subscribe()
        try:
            chat.send_prompt("remote hi")
            deadline = time.time() + 12
            got = False
            while time.time() < deadline and not got:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if (event.get("type") == "assistant.message"
                        and event.get("content") == "hello from remote"):
                    got = True
            self.assertTrue(got)
            deadline = time.time() + 8
            while time.time() < deadline:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "turn.end":
                    break
            # Sessions are stored on the remote host (fake home) and listed.
            sessions = self.manager.list_sessions("remote", "~/project")
            self.assertTrue(any(s["id"] == snapshot["mini_session_id"]
                                for s in sessions))
            remote_cache = os.path.join(self.remote_home, ".cache", "mini",
                                        "sessions", snapshot["mini_session_id"])
            self.assertTrue(os.path.isdir(remote_cache))
            # Export copies the remote session into the Local session store.
            local_home = os.path.join(self.tmp, "local-home")
            local_project = os.path.join(self.tmp, "local-project")
            os.makedirs(local_home)
            os.makedirs(local_project)
            old_home = os.environ.get("HOME")
            os.environ["HOME"] = local_home
            try:
                default_export = self.manager.export_session_to_local(
                    "remote", snapshot["mini_session_id"], "")
                self.assertTrue(default_export["ok"])
                host_root = os.path.join(
                    local_home, ".cache", "mini", "sessions", "hosts",
                    "remote")
                self.assertEqual(
                    os.path.realpath(default_export["path"]),
                    os.path.realpath(os.path.join(
                        host_root, snapshot["mini_session_id"])))
                default_workdir = os.path.join(
                    host_root, "workspaces", snapshot["mini_session_id"])
                self.assertEqual(
                    os.path.realpath(default_export["workdir"]),
                    os.path.realpath(default_workdir))
                self.assertTrue(os.path.isdir(default_workdir))
                exported = self.manager.export_session_to_local(
                    "remote", snapshot["mini_session_id"], local_project)
                self.assertTrue(exported["ok"])
                local_dir = os.path.join(host_root, snapshot["mini_session_id"])
                self.assertTrue(os.path.isdir(local_dir))
                with open(os.path.join(local_dir, "session_info.json"),
                          "r", encoding="utf-8") as handle:
                    info = json.load(handle)
                self.assertEqual(
                    os.path.realpath(info["allowed_dir"]),
                    os.path.realpath(local_project))
                local_sessions = self.manager.list_sessions("local")
                self.assertTrue(any(
                    row["id"] == snapshot["mini_session_id"]
                    for row in local_sessions))
                restored = self.manager.open_chat({
                    "host_id": "local", "workdir": local_project,
                    "resume_session_id": snapshot["mini_session_id"],
                    "options": {"model": "mock-model", "url": self.llm.url,
                                "auto_mode": True},
                    "ready_timeout": 15,
                })
                try:
                    messages = [entry.get("content")
                                for entry in restored["transcript"]
                                if entry.get("type") == "message"]
                    self.assertIn("remote hi", messages)
                finally:
                    self.manager.close_chat(restored["id"])
            finally:
                if old_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = old_home
            # A dropped SSH transport reconnects and resumes the remote session.
            session_id = chat.mini_session_id
            chat.connection._process.kill()
            deadline = time.time() + 18
            reconnected = False
            while time.time() < deadline and not reconnected:
                try:
                    event = inbox.get(timeout=0.2)
                except Exception:
                    continue
                if event.get("type") == "ready":
                    reconnected = True
            self.assertTrue(reconnected)
            self.assertTrue(chat.connected)
            self.assertEqual(chat.mini_session_id, session_id)
            contents = [e.get("content") for e in chat.transcript
                        if e.get("type") == "message"]
            self.assertIn("remote hi", contents)
        finally:
            chat.unsubscribe(inbox)
            self.manager.close_chat(snapshot["id"])


class UpdaterTest(SuperAgentBase):
    def _serve_pypi(self, version):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                body = json.dumps({"info": {"version": version}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/json"

    def test_check_and_install_schedules_relaunch(self):
        pypi_url = self._serve_pypi("9.9.9")
        calls = []
        relaunched = threading.Event()

        class Runner:
            def __call__(self, command, **kwargs):
                calls.append(list(command))
                return __import__("subprocess").CompletedProcess(
                    command, 0, stdout="Successfully installed", stderr="")

        updater = Updater(
            on_relaunch=relaunched.set, pypi_url=pypi_url,
            current_version="0.1.3", frozen=False, runner=Runner(),
            relaunch_delay=0.05)
        info = updater.check(refresh=True)
        self.assertEqual(info["current_version"], "0.1.3")
        self.assertEqual(info["latest_version"], "9.9.9")
        self.assertTrue(info["update_available"])
        self.assertTrue(info["can_update"])
        self.assertIsNone(info["error"])
        result = updater.install_latest()
        self.assertTrue(result["ok"])
        self.assertTrue(result["updated"])
        self.assertEqual(result["latest_version"], "9.9.9")
        self.assertTrue(calls)
        self.assertIn("superagent-desktop", calls[0])
        self.assertIn("--upgrade", calls[0])
        self.assertTrue(relaunched.wait(2.0))

    def test_up_to_date_install_is_a_noop(self):
        pypi_url = self._serve_pypi("0.1.3")
        calls = []

        class Runner:
            def __call__(self, command, **kwargs):
                calls.append(list(command))
                return __import__("subprocess").CompletedProcess(
                    command, 0, stdout="", stderr="")

        updater = Updater(pypi_url=pypi_url, current_version="0.1.3",
                          frozen=False, runner=Runner())
        info = updater.check(refresh=True)
        self.assertFalse(info["update_available"])
        result = updater.install_latest()
        self.assertTrue(result["ok"])
        self.assertFalse(result["updated"])
        self.assertEqual(calls, [])

    def _serve_github_release(self, version, payloads, checksum_text=None):
        assets = dict(payloads)
        if checksum_text is None:
            lines = []
            for name, payload in sorted(assets.items()):
                digest = hashlib.sha256(payload).hexdigest()
                lines.append(f"{digest}  {name}")
            checksum_text = "\n".join(lines) + "\n"
        assets["SHA256SUMS.txt"] = checksum_text.encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_GET(self):
                port = self.server.server_address[1]
                path = self.path.split("?", 1)[0]
                if path == "/releases/latest":
                    body = json.dumps({
                        "tag_name": f"v{version}",
                        "assets": [{
                            "name": name,
                            "size": len(data),
                            "browser_download_url": (
                                f"http://127.0.0.1:{port}/download/{name}"),
                        } for name, data in sorted(assets.items())],
                    }).encode()
                    content_type = "application/json"
                elif path.startswith("/download/"):
                    name = path[len("/download/"):]
                    if name not in assets:
                        self.send_response(404)
                        self.end_headers()
                        return
                    body = assets[name]
                    content_type = "application/octet-stream"
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/releases/latest"

    def test_frozen_standalone_update_replaces_executable(self):
        target = os.path.join(self.tmp, "superagent")
        with open(target, "wb") as handle:
            handle.write(b"old-binary")
        os.chmod(target, 0o755)
        github_url = self._serve_github_release(
            "9.9.9", {"superagent-linux-x86_64": b"new-binary"})
        relaunched = threading.Event()
        updater = Updater(
            on_relaunch=relaunched.set, github_url=github_url,
            current_version="0.1.3", frozen=True,
            platform_name="linux", arch="x86_64",
            executable_path=target, app_bundle="",
            relaunch_delay=0.05)
        info = updater.check(refresh=True)
        self.assertEqual(info["latest_version"], "9.9.9")
        self.assertTrue(info["update_available"])
        self.assertTrue(info["can_update"])
        self.assertEqual(info["asset_name"], "superagent-linux-x86_64")
        self.assertIsNone(info["error"])
        result = updater.install_latest()
        self.assertTrue(result["ok"])
        self.assertTrue(result["updated"])
        self.assertEqual(result["latest_version"], "9.9.9")
        with open(target, "rb") as handle:
            self.assertEqual(handle.read(), b"new-binary")
        self.assertTrue(os.access(target, os.X_OK))
        self.assertTrue(relaunched.wait(2.0))

    def test_frozen_macos_app_bundle_update(self):
        app_dir = os.path.join(self.tmp, "SuperAgent.app")
        macos_dir = os.path.join(app_dir, "Contents", "MacOS")
        os.makedirs(macos_dir)
        executable = os.path.join(macos_dir, "SuperAgent")
        with open(executable, "wb") as handle:
            handle.write(b"old-mac-binary")
        with open(os.path.join(app_dir, "Contents", "Info.plist"), "wb") as handle:
            handle.write(b"old-plist")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            binary_info = zipfile.ZipInfo("SuperAgent.app/Contents/MacOS/SuperAgent")
            binary_info.external_attr = 0o100755 << 16
            archive.writestr(binary_info, b"new-mac-binary")
            plist_info = zipfile.ZipInfo("SuperAgent.app/Contents/Info.plist")
            plist_info.external_attr = 0o100644 << 16
            archive.writestr(plist_info, b"new-plist")
        github_url = self._serve_github_release(
            "9.9.9", {"SuperAgent-macos-arm64.zip": buffer.getvalue()})
        relaunched = threading.Event()
        updater = Updater(
            on_relaunch=relaunched.set, github_url=github_url,
            current_version="0.1.3", frozen=True,
            platform_name="macos", arch="arm64",
            executable_path=executable, app_bundle=app_dir,
            relaunch_delay=0.05)
        info = updater.check(refresh=True)
        self.assertEqual(info["asset_name"], "SuperAgent-macos-arm64.zip")
        result = updater.install_latest()
        self.assertTrue(result["updated"])
        with open(executable, "rb") as handle:
            self.assertEqual(handle.read(), b"new-mac-binary")
        with open(os.path.join(app_dir, "Contents", "Info.plist"), "rb") as handle:
            self.assertEqual(handle.read(), b"new-plist")
        self.assertTrue(relaunched.wait(2.0))

    def test_frozen_update_rejects_bad_checksum(self):
        target = os.path.join(self.tmp, "superagent")
        with open(target, "wb") as handle:
            handle.write(b"old-binary")
        os.chmod(target, 0o755)
        github_url = self._serve_github_release(
            "9.9.9", {"superagent-linux-x86_64": b"new-binary"},
            checksum_text="0" * 64 + "  superagent-linux-x86_64\n")
        updater = Updater(
            github_url=github_url, current_version="0.1.3", frozen=True,
            platform_name="linux", arch="x86_64",
            executable_path=target, app_bundle="")
        with self.assertRaises(UpdaterError) as ctx:
            updater.install_latest()
        self.assertIn("SHA-256", str(ctx.exception))
        with open(target, "rb") as handle:
            self.assertEqual(handle.read(), b"old-binary")

    def test_check_handles_network_errors(self):
        updater = Updater(pypi_url="http://127.0.0.1:1/json",
                          current_version="0.1.0", frozen=False)
        info = updater.check(refresh=True)
        self.assertIsNone(info["latest_version"])
        self.assertFalse(info["update_available"])
        self.assertIn("Could not check PyPI", info["error"])
        frozen = Updater(github_url="http://127.0.0.1:1/json",
                         current_version="0.1.0", frozen=True,
                         platform_name="linux", arch="x86_64",
                         executable_path="/tmp/superagent", app_bundle="")
        info = frozen.check(refresh=True)
        self.assertFalse(info["update_available"])
        self.assertFalse(info["can_update"])
        self.assertIn("Could not check GitHub releases", info["error"])


class ServerTest(SuperAgentBase):
    def test_http_auth_state_chat_and_sse(self):
        self.llm = MockLLM([{"text": "via http"}])
        manager = self.local_manager()

        class FakeUpdater:
            called = False

            def check(self, refresh=False):
                return {
                    "current_version": "0.1.0",
                    "latest_version": "0.2.0",
                    "update_available": True,
                    "can_update": True,
                    "frozen": False,
                    "install_method": "PyPI (superagent-desktop)",
                    "project_url": "https://pypi.org/project/superagent-desktop/",
                    "error": None,
                }

            def install_latest(self):
                self.called = True
                return {"ok": True, "updated": False,
                        "message": "Already up to date."}

        fake_updater = FakeUpdater()
        server = start_server(manager, port=0, updater=fake_updater)
        port = server.server_address[1]
        token = server.token
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{port}"

        def request(path, method="GET", body=None, auth=True, raw=False):
            headers = {}
            if auth:
                headers["X-SuperAgent-Token"] = token
            data = None
            if body is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(body).encode()
            req = urllib.request.Request(base + path, method=method,
                                         data=data, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=20) as res:
                    payload = res.read()
                    return res.status, (payload if raw else json.loads(payload))
            except urllib.error.HTTPError as exc:
                payload = exc.read()
                try:
                    parsed = json.loads(payload)
                except Exception:
                    parsed = payload
                return exc.code, parsed

        try:
            status, _ = request("/api/state", auth=False)
            self.assertEqual(status, 401)
            status, state = request("/api/state")
            self.assertEqual(status, 200)
            self.assertEqual(state["app"], "SuperAgent")
            status, html = request("/", auth=False, raw=True)
            self.assertEqual(status, 200)
            self.assertIn(b"SuperAgent", html)
            status, css = request("/static/styles.css", auth=False, raw=True)
            self.assertEqual(status, 200)
            # Traversal is blocked.
            status, _ = request("/static/../server.py", auth=False, raw=True)
            self.assertIn(status, (403, 404))
            status, update_info = request("/api/update?refresh=1")
            self.assertEqual(status, 200)
            self.assertTrue(update_info["update_available"])
            self.assertEqual(update_info["latest_version"], "0.2.0")
            status, update_result = request("/api/update", "POST", {})
            self.assertEqual(status, 200)
            self.assertFalse(update_result["updated"])
            self.assertTrue(fake_updater.called)
            status, provider = request("/api/providers", "POST", {
                "name": "HTTP Provider", "base_url": self.llm.url,
                "model": "mock-model", "api_key": "sk-http-secret-9999",
                "set_default": True,
            })
            self.assertEqual(status, 200, provider)
            self.assertNotIn("api_key", provider["provider"])
            self.assertTrue(provider["provider"]["has_api_key"])
            status, providers_state = request("/api/providers")
            self.assertEqual(status, 200)
            self.assertEqual(len(providers_state["providers"]), 1)
            status, chat = request("/api/chats", "POST", {
                "host_id": "local", "workdir": self.tmp,
                "provider_id": provider["provider"]["id"],
                "options": {"auto_mode": True},
            })
            self.assertEqual(status, 200, chat)
            chat_id = chat["id"]
            events = []
            sse_done = threading.Event()

            def read_sse():
                url = f"{base}/api/chats/{chat_id}/events?token={token}"
                with urllib.request.urlopen(url, timeout=30) as res:
                    for raw_line in res:
                        line = raw_line.decode("utf-8", "replace").strip()
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        events.append(event)
                        if (event.get("type") == "state"
                                or event.get("type") == "snapshot"):
                            if any(e.get("type") == "turn.end"
                                   for e in events):
                                sse_done.set()
                                break
                        if event.get("type") == "turn.end":
                            # keep reading for trailing state event
                            pass

            # The SSE reader stops after turn.end+state; signal on both.
            def read_sse2():
                url = f"{base}/api/chats/{chat_id}/events?token={token}"
                with urllib.request.urlopen(url, timeout=30) as res:
                    saw_end = False
                    for raw_line in res:
                        line = raw_line.decode("utf-8", "replace").strip()
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        events.append(event)
                        if event.get("type") == "turn.end":
                            saw_end = True
                        if saw_end and event.get("type") == "state":
                            sse_done.set()
                            break

            sse_thread = threading.Thread(target=read_sse2, daemon=True)
            sse_thread.start()
            time.sleep(0.2)
            status, res = request(f"/api/chats/{chat_id}/prompt", "POST",
                                  {"text": "hello http"})
            self.assertEqual(status, 200, res)
            self.assertTrue(sse_done.wait(12), [e.get("type") for e in events])
            types = [e.get("type") for e in events]
            self.assertEqual(types[0], "snapshot")
            self.assertIn("assistant.message", types)
            self.assertIn("state", types)
            status, snap = request(f"/api/chats/{chat_id}")
            self.assertEqual(status, 200)
            contents = [e.get("content") for e in snap["transcript"]
                        if e.get("type") == "message"]
            self.assertIn("via http", contents)
            status, settings = request(f"/api/chats/{chat_id}/settings")
            self.assertEqual(status, 200)
            self.assertTrue(settings["settings"])
            status, history = request(
                f"/api/chats/{chat_id}/history", "POST", {})
            self.assertEqual(status, 200, history)
            self.assertTrue(history.get("rows"))
            status, closed = request(f"/api/chats/{chat_id}", "DELETE")
            self.assertEqual(status, 200)
            status, archived = request(
                "/api/hosts/local/sessions/http-demo/archive", "POST",
                {"title": "Archived over HTTP"})
            self.assertEqual(status, 200, archived)
            self.assertEqual(archived["archived_sessions"][0]["id"],
                             "http-demo")
            self.assertEqual(archived["archived_sessions"][0]["title"],
                             "Archived over HTTP")
            status, state = request("/api/state")
            self.assertEqual(status, 200)
            self.assertEqual(state["archived_sessions"][0]["id"],
                             "http-demo")
            status, unarchived = request(
                "/api/hosts/local/sessions/http-demo/unarchive", "POST",
                {})
            self.assertEqual(status, 200, unarchived)
            self.assertEqual(unarchived["archived_sessions"], [])
            status, deleted = request(
                f"/api/providers/{provider['provider']['id']}", "DELETE")
            self.assertEqual(status, 200)
            self.assertEqual(deleted["providers"], [])
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
