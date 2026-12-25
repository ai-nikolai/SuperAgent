"""Configuration and on-disk state for SuperAgent.

Everything lives in one JSON file (``~/.config/superagent/config.json`` unless
``SUPERAGENT_HOME`` overrides the directory):

* ``hosts`` - local and SSH machines that can run ``mini-code --protocol``;
* UI / workflow preferences.

The file is written atomically with mode 0600 because a host's ``environment``
mapping may contain API keys.
"""
from __future__ import annotations

import copy
import json
import os
import tempfile

APP_NAME = "SuperAgent"
CONFIG_VERSION = 1
DEFAULT_REMOTE_ZIPAPP = ".local/share/superagent/mini_code.pyz"


def config_dir():
    override = os.environ.get("SUPERAGENT_HOME")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".config", "superagent")


def config_path():
    return os.path.join(config_dir(), "config.json")


def cache_dir():
    """Where SuperAgent keeps restorable session records.

    Not the same thing as mini-code's session cache (``~/.cache/mini/sessions``,
    which owns the transcript): this is SuperAgent's own note of which sessions
    it opened, with what options, so a new install - a fresh webview with empty
    localStorage, or a restarted server - can put the user back where they were.
    """
    override = os.environ.get("SUPERAGENT_CACHE")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".cache", "superagent")


def sessions_cache_dir():
    return os.path.join(cache_dir(), "sessions")


def _default_local_host():
    return {
        "id": "local",
        "name": "Local",
        "kind": "local",
        "workdir": "",
        "python": "",
        "mini_code_command": "",
        "mini_code_source": "",
        "extra_args": "",
        "environment": {},
        "ssh_password": "",
    }


def default_config():
    return {
        "version": CONFIG_VERSION,
        "hosts": [_default_local_host()],
        "last_host": "local",
        "recent_workdirs": [],
        "providers": [],
        "default_provider": None,
        "session_providers": {},
        "archived_sessions": {},
        "last_session": None,
        "ui": {},
    }


def _normalise_provider(raw, index=0):
    if not isinstance(raw, dict):
        return None
    provider_id = str(raw.get("id") or "").strip() or f"provider-{index + 1}"
    base_url = str(raw.get("base_url") or raw.get("url") or "").strip()
    model = str(raw.get("model") or "").strip()
    name = str(raw.get("name") or "").strip() or model or base_url or provider_id
    return {
        "id": provider_id,
        "name": name,
        "base_url": base_url,
        "model": model,
        "api_key": str(raw.get("api_key") or ""),
    }


def _normalise_host(raw, index=0):
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "local").lower()
    if kind not in ("local", "ssh"):
        kind = "ssh" if raw.get("ssh_target") else "local"
    host_id = str(raw.get("id") or "").strip() or (
        "local" if kind == "local" else f"host-{index + 1}")
    host = {
        "id": host_id,
        "name": str(raw.get("name") or host_id),
        "kind": kind,
        "workdir": str(raw.get("workdir") or ""),
        "python": str(raw.get("python") or ""),
        "mini_code_command": str(raw.get("mini_code_command") or ""),
        "mini_code_source": str(raw.get("mini_code_source") or ""),
        "extra_args": str(raw.get("extra_args") or ""),
        "environment": {},
        "ssh_password": "",
    }
    env = raw.get("environment")
    if isinstance(env, dict):
        host["environment"] = {str(k): str(v) for k, v in env.items()}
    if kind == "ssh":
        host.update({
            "ssh_target": str(raw.get("ssh_target") or ""),
            "port": raw.get("port") or None,
            "identity_file": str(raw.get("identity_file") or ""),
            "ssh_options": raw.get("ssh_options") or "",
            "remote_zipapp": str(raw.get("remote_zipapp")
                                  or DEFAULT_REMOTE_ZIPAPP),
            "remote_working_dir": str(raw.get("remote_working_dir") or ""),
            "ssh_password": str(raw.get("ssh_password") or ""),
        })
        try:
            if host["port"] is not None:
                host["port"] = int(host["port"])
        except (TypeError, ValueError):
            host["port"] = None
    return host


def load_config():
    """Load and normalise config, creating the default on first run."""
    path = config_path()
    config = None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, dict):
            config = loaded
    except (OSError, ValueError):
        config = None
    if config is None:
        config = default_config()
        save_config(config)
        return config
    hosts = []
    raw_hosts = config.get("hosts")
    if isinstance(raw_hosts, list):
        for index, raw in enumerate(raw_hosts):
            host = _normalise_host(raw, index)
            if host is not None and all(h["id"] != host["id"] for h in hosts):
                hosts.append(host)
    if not any(host["kind"] == "local" for host in hosts):
        hosts.insert(0, _default_local_host())
    result = default_config()
    result.update(config)
    result["hosts"] = hosts
    if not any(host["id"] == result.get("last_host") for host in hosts):
        result["last_host"] = hosts[0]["id"]
    result["recent_workdirs"] = [
        str(item) for item in (config.get("recent_workdirs") or [])
        if str(item).strip()
    ][:20]
    if not isinstance(result.get("ui"), dict):
        result["ui"] = {}
    # The session the user was last in, so a fresh webview (new install,
    # cleared storage) or a restarted server can reopen it.
    raw_last = config.get("last_session")
    last_session = None
    if isinstance(raw_last, dict):
        host_id = str(raw_last.get("host_id") or "").strip()
        session_id = str(raw_last.get("session_id") or "").strip()
        if host_id and session_id and any(h["id"] == host_id for h in hosts):
            last_session = {
                "host_id": host_id,
                "session_id": session_id,
                "workdir": str(raw_last.get("workdir") or ""),
                "title": str(raw_last.get("title") or ""),
                "updated_at": raw_last.get("updated_at"),
            }
    result["last_session"] = last_session
    providers = []
    raw_providers = config.get("providers")
    if isinstance(raw_providers, list):
        for index, raw in enumerate(raw_providers):
            provider = _normalise_provider(raw, index)
            if provider is not None and all(
                    p["id"] != provider["id"] for p in providers):
                providers.append(provider)
    result["providers"] = providers
    default_provider = config.get("default_provider")
    if not any(p["id"] == default_provider for p in providers):
        default_provider = None
    result["default_provider"] = default_provider
    raw_session_providers = config.get("session_providers")
    session_providers = {}
    if isinstance(raw_session_providers, dict):
        for key, value in raw_session_providers.items():
            key = str(key or "").strip()
            value = str(value or "").strip()
            if key and value:
                session_providers[key] = value
    result["session_providers"] = session_providers
    raw_archived = config.get("archived_sessions")
    archived_sessions = {}
    if isinstance(raw_archived, dict):
        for key, value in raw_archived.items():
            if not isinstance(value, dict):
                continue
            host_id = str(value.get("host_id") or "").strip()
            session_id = str(value.get("id") or "").strip()
            key_text = str(key or "").strip()
            if (not host_id or not session_id) and ":" in key_text:
                host_part, session_part = key_text.split(":", 1)
                host_id = host_id or host_part.strip()
                session_id = session_id or session_part.strip()
            if not host_id or not session_id:
                continue
            try:
                archived_at = float(value.get("archived_at") or 0)
            except (TypeError, ValueError):
                archived_at = 0.0
            archived_sessions[f"{host_id}:{session_id}"] = {
                "host_id": host_id,
                "id": session_id,
                "title": str(value.get("title") or ""),
                "workdir": str(value.get("workdir") or ""),
                "archived_at": archived_at,
            }
    result["archived_sessions"] = archived_sessions
    return result


def save_config(config):
    directory = config_dir()
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, config_path())
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def find_host(config, host_id):
    for host in config.get("hosts", []):
        if host.get("id") == host_id:
            return host
    return None


def remember_workdir(config, path):
    path = str(path or "").strip()
    if not path:
        return
    recent = [p for p in config.get("recent_workdirs", []) if p != path]
    recent.insert(0, path)
    config["recent_workdirs"] = recent[:12]


def public_host(host):
    """Copy of a host record that is safe to send to the frontend."""
    result = copy.deepcopy(host)
    env = result.get("environment")
    if isinstance(env, dict):
        result["environment_keys"] = sorted(env.keys())
        # Values of env vars may be secrets; the UI only edits keys via the
        # config file / advanced form. Keep values out of state responses.
        result.pop("environment", None)
    password = result.pop("ssh_password", "") or ""
    result["has_ssh_password"] = bool(password)
    return result


def public_provider(provider):
    """Copy of a provider record without its secret API key."""
    result = copy.deepcopy(provider or {})
    key = result.pop("api_key", "") or ""
    result["has_api_key"] = bool(key)
    result["api_key_hint"] = (
        key[:3] + "\u2026" + key[-4:] if len(key) > 8
        else ("\u2022\u2022\u2022\u2022" if key else "")
    )
    result.setdefault("name", result.get("id", "Provider"))
    result.setdefault("base_url", "")
    result.setdefault("model", "")
    return result
