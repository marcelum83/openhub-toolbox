"""
Shared LLM routing layer for OpenHub (`ollama`, `gemini`, `simple_agent`, `firebase`).
Used by AgentChatEngine, ForgeEngine, Mutation World, and embodied world pilots.
"""
import json
import time
import urllib.request

from core.config import ConfigManager


def _is_thinking_model(model_name):
    low = str(model_name or "").strip().lower()
    return any(tok in low for tok in ("gemma4", "qwen3", "deepseek-r1"))


def _read_ollama_stream(resp, mode="chat", on_chunk=None):
    if not hasattr(resp, "__iter__"):
        data = json.loads(resp.read().decode("utf-8"))
        if mode == "chat":
            return (data.get("message") or {}).get("content", "")
        return data.get("response", "")

    parts = []
    total_len = 0
    for raw_line in resp:
        line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, (bytes, bytearray)) else str(raw_line)
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if mode == "chat":
            piece = (obj.get("message") or {}).get("content", "")
        else:
            piece = obj.get("response", "")
        if piece:
            parts.append(piece)
            total_len += len(piece)
            if callable(on_chunk):
                try:
                    on_chunk(piece, total_len)
                except Exception:
                    pass
        if obj.get("done"):
            break
    return "".join(parts)


class LLMRouter:
    """Unified multi-provider LLM transport with ConfigManager defaults and fallbacks."""

    def __init__(self, app_root=None, config=None):
        self.config = config or ConfigManager(app_root=app_root)
        self.ollama_port = "11434"

    def reload(self):
        return self.config.load()

    def _resolve_server_ip(self, server_host=None):
        host = (server_host or self.config.get_server_host() or "127.0.0.1:8080").strip()
        return host.split(":")[0].strip() or "127.0.0.1"

    def _resolve_ollama_generate_url(self, ollama_url=None, server_host=None):
        if ollama_url:
            return ollama_url
        base = self.config.get_ollama_host()
        if server_host:
            ip = self._resolve_server_ip(server_host)
            base = f"http://{ip}:{self.ollama_port}"
        return f"{base}/api/generate"

    def call_ollama_generate(
        self,
        prompt,
        model=None,
        server_host=None,
        ollama_url=None,
        timeout=120,
        images=None,
        on_chunk=None,
        keep_alive="15m",
    ):
        url = self._resolve_ollama_generate_url(ollama_url=ollama_url, server_host=server_host)
        chosen_model = (model or self.config.get_ollama_model()).strip()
        payload_dict = {
            "model": chosen_model,
            "prompt": prompt,
            "stream": True,
            "keep_alive": keep_alive,
        }
        if _is_thinking_model(chosen_model):
            payload_dict["think"] = False
        if images:
            payload_dict["images"] = list(images)
        payload = json.dumps(payload_dict).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _read_ollama_stream(resp, mode="generate", on_chunk=on_chunk), ""
        except Exception as e:
            return "", f"Ollama error ({url}): {e}"

    def call_ollama_chat(
        self,
        messages,
        system_prompt="",
        model=None,
        server_host=None,
        timeout=120,
        temperature=0.3,
        on_chunk=None,
        keep_alive="15m",
    ):
        ip = self._resolve_server_ip(server_host)
        url = f"http://{ip}:{self.ollama_port}/api/chat"
        chosen_model = (model or self.config.get_ollama_model()).strip()
        history = []
        if system_prompt:
            history.append({"role": "system", "content": system_prompt})
        for m in messages:
            history.append({"role": m.get("role", "user"), "content": m.get("content", "")})
        payload_dict = {
            "model": chosen_model,
            "messages": history,
            "stream": True,
            "keep_alive": keep_alive,
            "options": {
                "temperature": temperature,
                "top_p": 0.9,
            },
        }
        if _is_thinking_model(chosen_model):
            payload_dict["think"] = False
        payload = json.dumps(payload_dict).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return _read_ollama_stream(resp, mode="chat", on_chunk=on_chunk), ""
        except Exception as e:
            return "", f"Local Ollama error ({ip}:{self.ollama_port}): {e}"

    def call_gemini(self, prompt_or_contents, api_key=None, model=None, system_prompt="", timeout=45):
        key = (api_key or self.config.get_gemini_api_key() or "").strip()
        if not key:
            return "", "No Gemini API Key found in settings."
        chosen_model = (model or self.config.get_gemini_model()).strip()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{chosen_model}:generateContent?key={key}"

        if isinstance(prompt_or_contents, list):
            contents = []
            if system_prompt:
                contents.append({"role": "user", "parts": [{"text": system_prompt}]})
                contents.append({"role": "model", "parts": [{"text": "Understood."}]})
            for m in prompt_or_contents:
                role = "user" if m.get("role") == "user" else "model"
                contents.append({"role": role, "parts": [{"text": m.get("content", "")}]})
        else:
            full = f"{system_prompt}\n\n{prompt_or_contents}".strip() if system_prompt else str(prompt_or_contents)
            contents = [{"parts": [{"text": full}]}]

        payload = json.dumps({"contents": contents}).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return text, ""
        except Exception as e:
            return "", f"Gemini API error: {e}"

    def call_simple_agent(
        self,
        user_prompt,
        history=None,
        sensor_info="",
        conversation_id=None,
        model=None,
        image_base64=None,
        server_host=None,
        timeout=90,
    ):
        ip = self._resolve_server_ip(server_host)
        url = f"http://{ip}:8080/api/simple_agent/chat"
        payload_dict = {
            "prompt": user_prompt,
            "history": history or [],
            "conversation_id": conversation_id,
            "sensor_context": sensor_info,
            "model": model or self.config.get_ollama_model(),
        }
        if image_base64:
            payload_dict["image_base64"] = image_base64
        payload = json.dumps(payload_dict).encode("utf-8")
        try:
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                resp_text = data.get("response", "")
                tools_run = data.get("tools_executed", [])
                if tools_run and not resp_text.startswith("🔧"):
                    summary = ", ".join([t.get("name", "tool") for t in tools_run])
                    resp_text = f"🔧 *[Tools executed: {summary}]*\n\n{resp_text}"
                meta = {
                    "conversation_id": data.get("conversation_id"),
                    "active_layer": data.get("active_layer"),
                }
                return resp_text, "", meta
        except Exception as e:
            return "", f"SimpleAgent API error: {e}", {}

    def call_firebase_telepathy(self, user_prompt, sensor_info=""):
        url = "https://firestore.googleapis.com/v1/projects/nexus-ops-2026/databases/(default)/documents/agent_commands"
        payload = {
            "fields": {
                "target_app": {"stringValue": "simple_agent"},
                "action": {"stringValue": "prompt"},
                "status": {"stringValue": "PENDING"},
                "timestamp": {"integerValue": str(int(time.time() * 1000))},
                "payload": {
                    "mapValue": {
                        "fields": {
                            "text": {"stringValue": user_prompt},
                            "sensor_context": {"stringValue": sensor_info},
                        }
                    }
                },
            }
        }
        try:
            req_data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=req_data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                doc_path = data.get("name", "")
                doc_name = doc_path.split("/")[-1]

            poll_url = f"https://firestore.googleapis.com/v1/{doc_path}"
            for _ in range(10):
                time.sleep(1.5)
                try:
                    p_req = urllib.request.Request(poll_url)
                    with urllib.request.urlopen(p_req, timeout=4) as p_resp:
                        p_data = json.loads(p_resp.read().decode("utf-8"))
                        fields = p_data.get("fields", {})
                        st = fields.get("status", {}).get("stringValue", "")
                        if st == "COMPLETED":
                            reply = fields.get("response", {}).get("stringValue", "")
                            if reply:
                                return reply, ""
                        elif st == "ERROR":
                            err = fields.get("error", {}).get("stringValue", "Remote agent execution failed.")
                            return "", err
                except Exception:
                    pass

            return (
                f"📡 **Command Dispatched via Cloud Telepathy!**\n"
                f"Doc: `{doc_name}`\n"
                f"SimpleAgent on your workstation received this prompt. If SimpleAgent is running, it will complete shortly.",
                "",
            )
        except Exception as e:
            return "", f"Firebase Telepathy error: {e}"

    def generate(
        self,
        prompt,
        provider=None,
        system_prompt="",
        ollama_model=None,
        ollama_url=None,
        gemini_api_key=None,
        server_host=None,
        fallback=True,
    ):
        """Single-shot text generation across configured provider with optional fallback."""
        prov = (provider or self.config.get_agent_provider() or "ollama").strip().lower()
        key = (gemini_api_key if gemini_api_key is not None else self.config.get_gemini_api_key()).strip()
        full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt

        if prov == "gemini":
            text, err = self.call_gemini(prompt, api_key=key, system_prompt=system_prompt)
            if (not text or err) and fallback:
                text2, err2 = self.call_ollama_generate(
                    full_prompt, model=ollama_model, server_host=server_host, ollama_url=ollama_url
                )
                if text2 and not err2:
                    return text2, ""
                if err and err2:
                    return text, f"{err} | Ollama fallback: {err2}"
            return text, err

        # Default: Ollama first, optional Gemini fallback
        text, err = self.call_ollama_generate(
            full_prompt, model=ollama_model, server_host=server_host, ollama_url=ollama_url
        )
        if (not text or err) and fallback and key:
            text2, err2 = self.call_gemini(prompt, api_key=key, system_prompt=system_prompt)
            if text2 and not err2:
                return text2, ""
            if err and err2:
                return text, f"{err} | Gemini fallback: {err2}"
        return text, err

