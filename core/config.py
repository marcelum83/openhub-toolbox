import json
import os
import threading

DEFAULT_SERVER_HOST = "127.0.0.1:8080"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_OLLAMA_MODEL = "gemma4:e4b"
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:7b"
DEFAULT_AGENT_PROVIDER = "ollama"
DEFAULT_GITHUB_REPO = "marcelum83/openhub-toolbox"
DEFAULT_GITHUB_BRANCH = "master"

_CONFIG_LOCK = threading.RLock()


class ConfigManager:
    """Single source of truth for runtime OpenHub configuration (`settings.json`)."""

    DEFAULTS = {
        "server_host": DEFAULT_SERVER_HOST,
        "agent_provider": DEFAULT_AGENT_PROVIDER,
        "ollama_model": DEFAULT_OLLAMA_MODEL,
        "gemini_model": DEFAULT_GEMINI_MODEL,
        "gemini_api_key": "",
        "github_repo": DEFAULT_GITHUB_REPO,
        "github_branch": DEFAULT_GITHUB_BRANCH,
        "github_token": "",
        "catalog_source": "local",
    }

    def __init__(self, app_root=None):
        if app_root:
            self.app_root = os.path.abspath(app_root)
        else:
            self.app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.settings_path = os.path.join(self.app_root, "settings.json")

    def load(self):
        """Return merged configuration dict without crashing on missing or corrupt JSON."""
        data = dict(self.DEFAULTS)
        with _CONFIG_LOCK:
            if os.path.exists(self.settings_path):
                try:
                    with open(self.settings_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        data.update(loaded)
                except Exception as e:
                    print(f"[ConfigManager] Error reading settings.json: {e}")
        return data

    def save(self, updates):
        """Merge updates into settings.json atomically under a lock."""
        if not isinstance(updates, dict):
            return self.load()
        with _CONFIG_LOCK:
            data = self.load()
            for key, value in updates.items():
                if value is not None:
                    data[key] = value
            try:
                os.makedirs(os.path.dirname(self.settings_path), exist_ok=True)
                tmp_path = f"{self.settings_path}.tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
                os.replace(tmp_path, self.settings_path)
            except Exception as e:
                print(f"[ConfigManager] Error saving settings.json: {e}")
            return data

    def get(self, key, default=None):
        data = self.load()
        val = data.get(key)
        if val is None or val == "":
            return default if default is not None else self.DEFAULTS.get(key)
        return val

    def get_server_host(self):
        host = (self.get("server_host", DEFAULT_SERVER_HOST) or DEFAULT_SERVER_HOST).strip()
        return host or DEFAULT_SERVER_HOST

    def save_server_host(self, host):
        clean = (host or "").strip()
        if clean:
            self.save({"server_host": clean})

    def get_ollama_host(self):
        explicit = (self.get("ollama_host", "") or "").strip()
        if explicit:
            if explicit.startswith("http://") or explicit.startswith("https://"):
                return explicit.rstrip("/")
            return f"http://{explicit}:11434"
        server_host = self.get_server_host()
        ip = server_host.split(":")[0].strip() or "127.0.0.1"
        return f"http://{ip}:11434"

    def get_gemini_api_key(self):
        return (self.get("gemini_api_key", "") or os.environ.get("GEMINI_API_KEY", "")).strip()

    def get_gemini_model(self):
        return (self.get("gemini_model", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL).strip()

    def get_ollama_model(self):
        return (self.get("ollama_model", DEFAULT_OLLAMA_MODEL) or DEFAULT_OLLAMA_MODEL).strip()

    def get_agent_provider(self):
        return (self.get("agent_provider", DEFAULT_AGENT_PROVIDER) or DEFAULT_AGENT_PROVIDER).strip().lower()


def get_config(app_root=None):
    return ConfigManager(app_root=app_root)

