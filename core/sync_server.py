"""
OpenHub Central Sync & Cloud Registry Server
Accepts mobile tool publications, syncs modules to disk, auto-commits to GitHub, and serves the module catalog.
"""
import os
import sys
import json
import shutil
import subprocess
import threading
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import urllib.parse

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)
MODULES_DIR = os.path.join(REPO_DIR, "modules")
BIN_DIR = os.path.join(REPO_DIR, "bin")


def find_agy_binary():
    """Locate the Antigravity CLI (`agy`) binary on this host."""
    found = shutil.which("agy")
    if found:
        return found
    for cand in (
        os.path.expanduser("~/.local/bin/agy"),
        "/usr/local/bin/agy",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def build_agy_command(
    prompt,
    conversation_id=None,
    mode="auto",
    timeout_s=180,
    agy_bin=None,
    output_format="json",
):
    """Build non-interactive `agy` CLI argv for a single turn."""
    exe = agy_bin or find_agy_binary() or "agy"
    cmd = [exe, "-p", str(prompt), "--output-format", str(output_format or "json")]
    if mode in ("accept-edits", "plan"):
        cmd.extend(["--mode", mode])
    elif mode == "auto":
        # Avoid AppArmor/Jetski `--mode auto` sandbox failures in non-interactive relay mode
        cmd.append("--dangerously-skip-permissions")
    if conversation_id:
        cmd.extend(["--conversation", str(conversation_id)])
    if timeout_s and int(timeout_s) > 0:
        cmd.extend(["--print-timeout", f"{int(timeout_s)}s"])
    return cmd


def parse_agy_stream_event(line):
    """Parse one NDJSON line from `agy --output-format stream-json` into a normalized event dict."""
    raw = (line or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except Exception:
        return {"type": "delta", "text": raw + "\n"}

    if not isinstance(obj, dict):
        return None

    ev = obj.get("event")
    if ev == "init":
        return {"type": "init", "conversation_id": obj.get("conversation_id")}

    if ev == "step_update":
        su = obj.get("step_update") or {}
        conv_id = su.get("conversation_id")
        delta = su.get("text_delta")
        if delta:
            return {"type": "delta", "text": str(delta), "conversation_id": conv_id}
        step_type = str(su.get("step_type") or "")
        state = str(su.get("state") or "")
        if step_type and step_type not in ("user_input", "agent_response") and state == "ACTIVE":
            tool_name = su.get("tool_name") or su.get("name") or step_type
            return {"type": "tool", "text": f"[{tool_name}]", "conversation_id": conv_id}
        return None

    if ev == "result":
        res = obj.get("result") or {}
        status = str(res.get("status") or "SUCCESS").upper()
        ok = status in ("SUCCESS", "OK")
        return {
            "type": "result",
            "ok": ok,
            "output": str(res.get("response") or res.get("error") or ""),
            "conversation_id": res.get("conversation_id"),
            "returncode": 0 if ok else 1,
        }

    return None


def stream_agy_prompt(prompt, conversation_id=None, mode="auto", cwd=None, timeout_s=180):
    """Generator yielding normalized live events from `agy --output-format stream-json`."""
    agy_bin = find_agy_binary()
    if not agy_bin:
        yield {
            "type": "result",
            "ok": False,
            "output": "Antigravity CLI (`agy`) not found on this machine.",
            "conversation_id": conversation_id,
            "returncode": 127,
        }
        return

    work_dir = cwd if (cwd and os.path.isdir(cwd)) else REPO_DIR
    cmd = build_agy_command(
        prompt,
        conversation_id=conversation_id,
        mode=mode,
        timeout_s=timeout_s,
        agy_bin=agy_bin,
        output_format="stream-json",
    )
    proc = None
    saw_result = False
    last_conv = conversation_id
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            ev = parse_agy_stream_event(line)
            if not ev:
                continue
            if ev.get("conversation_id"):
                last_conv = ev["conversation_id"]
            if ev.get("type") == "result":
                saw_result = True
                if not ev.get("conversation_id") and last_conv:
                    ev["conversation_id"] = last_conv
            yield ev
        proc.wait(timeout=15)
        if not saw_result:
            err_txt = proc.stderr.read().strip() if proc.stderr else ""
            yield {
                "type": "result",
                "ok": proc.returncode == 0,
                "output": err_txt or "(completed)",
                "conversation_id": last_conv,
                "returncode": int(proc.returncode or 0),
            }
    except Exception as exc:
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        yield {
            "type": "result",
            "ok": False,
            "output": f"Stream error: {exc}",
            "conversation_id": last_conv,
            "returncode": 1,
        }


def parse_agy_json_output(stdout_text, stderr_text="", returncode=0):
    """Parse `agy --output-format json` stdout into `{ok, output, conversation_id, returncode}`."""
    raw = (stdout_text or "").strip()
    conv_id = None
    out_text = raw
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                conv_id = obj.get("conversation_id") or obj.get("conversationId") or obj.get("session_id")
                for key in ("result", "response", "text", "output", "message"):
                    if key in obj and obj[key] is not None:
                        val = obj[key]
                        out_text = val if isinstance(val, str) else json.dumps(val, indent=2)
                        break
        except Exception:
            pass
    if not out_text and stderr_text:
        out_text = stderr_text.strip()
    return {
        "ok": returncode == 0,
        "output": out_text or "(no output)",
        "conversation_id": conv_id,
        "returncode": int(returncode),
    }


def run_agy_prompt(prompt, conversation_id=None, mode="auto", cwd=None, timeout_s=180):
    """Execute a turn against the local Antigravity CLI (`agy`)."""
    agy_bin = find_agy_binary()
    if not agy_bin:
        return {
            "ok": False,
            "output": "Antigravity CLI (`agy`) not found on this machine.",
            "conversation_id": conversation_id,
            "returncode": 127,
        }
    work_dir = cwd if (cwd and os.path.isdir(cwd)) else REPO_DIR
    cmd = build_agy_command(
        prompt,
        conversation_id=conversation_id,
        mode=mode,
        timeout_s=timeout_s,
        agy_bin=agy_bin,
    )
    try:
        proc = subprocess.run(
            cmd,
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=max(15, int(timeout_s) + 15),
        )
        res = parse_agy_json_output(proc.stdout, proc.stderr, proc.returncode)
        if not res.get("conversation_id") and conversation_id:
            res["conversation_id"] = conversation_id
        return res
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "output": f"agy timed out after {timeout_s}s.",
            "conversation_id": conversation_id,
            "returncode": 124,
        }
    except Exception as exc:
        return {
            "ok": False,
            "output": f"Error invoking agy: {exc}",
            "conversation_id": conversation_id,
            "returncode": 1,
        }


def run_pc_shell(command, cwd=None, timeout_s=30):
    """Run a quick shell command on the host PC and return captured stdout/stderr."""
    work_dir = cwd if (cwd and os.path.isdir(cwd)) else REPO_DIR
    try:
        proc = subprocess.run(
            str(command),
            shell=True,
            cwd=work_dir,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=max(5, int(timeout_s)),
        )
        combined = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        return {
            "ok": proc.returncode == 0,
            "output": combined.strip() or f"(exited {proc.returncode})",
            "returncode": int(proc.returncode),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": f"Command timed out after {timeout_s}s.", "returncode": 124}
    except Exception as exc:
        return {"ok": False, "output": f"Shell error: {exc}", "returncode": 1}

LATEST_TELEMETRY = {
    "pitch": 0.0,
    "roll": 0.0,
    "heading": 0.0,
    "lux": 0.0,
    "db": 0.0,
    "timestamp": 0
}

LATEST_OFFGRID_SENSORS = {
    "source": "idle",
    "cabin_temp_c": None,
    "tank_temp_c": None,
    "outdoor_temp_c": None,
    "solar_w": None,
    "battery_v": None,
    "battery_soc_pct": None,
    "load_w": None,
    "water_level_pct": None,
    "actuators": {},
    "timestamp": 0.0,
}
_SENSORS_LOCK = threading.RLock()


def ingest_offgrid_sensors(payload):
    """Merge an ESP32 / Raspberry Pi / MQTT sensor reading packet into live twin state."""
    import time
    if not isinstance(payload, dict):
        raise ValueError("Sensor payload must be a JSON object.")
    with _SENSORS_LOCK:
        for k in (
            "source",
            "node",
            "cabin_temp_c",
            "tank_temp_c",
            "outdoor_temp_c",
            "solar_w",
            "battery_v",
            "battery_soc_pct",
            "load_w",
            "water_level_pct",
        ):
            if k in payload and payload[k] is not None:
                if k == "node":
                    LATEST_OFFGRID_SENSORS["source"] = str(payload[k])
                else:
                    LATEST_OFFGRID_SENSORS[k] = payload[k]
        if isinstance(payload.get("actuators"), dict):
            LATEST_OFFGRID_SENSORS["actuators"].update(payload["actuators"])
        LATEST_OFFGRID_SENSORS["timestamp"] = time.time()
        return dict(LATEST_OFFGRID_SENSORS)


def get_offgrid_sensors():
    with _SENSORS_LOCK:
        snap = dict(LATEST_OFFGRID_SENSORS)
        snap["actuators"] = dict(LATEST_OFFGRID_SENSORS.get("actuators") or {})
        return snap


def push_jit_module(code, name=None, mod_id=None, category="Apps", description=None):
    """Validate and install a Just-In-Time Python OpenHubModule pushed by ACE/Nexus."""
    from core.module_manager import ModuleManager
    from core.runner import verify_module_code
    import build_catalog

    mgr = ModuleManager(REPO_DIR)
    ok, msg = verify_module_code(code, dry_run=False)
    if not ok:
        raise ValueError(f"Module verification failed: {msg}")
    desc = mgr.create_python_module(
        code=code,
        name=name,
        category=category or "Apps",
        description=description,
        mod_id=mod_id,
        overwrite=bool(mod_id),
    )
    try:
        build_catalog.generate_catalog()
    except Exception:
        pass
    return {
        "status": "installed",
        "id": desc.id,
        "name": desc.name,
        "entrypoint": desc.entrypoint,
        "category": desc.category,
    }

class OpenHubSyncHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BIN_DIR, **kwargs)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        
        # 1. API: Module Catalog
        if parsed.path == "/api/modules/catalog":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            
            catalog = []
            if os.path.exists(MODULES_DIR):
                for item in sorted(os.listdir(MODULES_DIR)):
                    if item == "scratch" or not os.path.isdir(os.path.join(MODULES_DIR, item)):
                        continue
                    m_path = os.path.join(MODULES_DIR, item, "manifest.json")
                    if os.path.exists(m_path):
                        try:
                            with open(m_path, 'r', encoding='utf-8') as f:
                                data = json.load(f)
                            entry_name = data.get("entrypoint", "main.py")
                            entry_path = os.path.join(MODULES_DIR, item, entry_name)
                            data["dir_name"] = item
                            if os.path.isfile(entry_path):
                                data["mtime"] = os.path.getmtime(entry_path)
                            catalog.append(data)
                        except Exception:
                            pass
            self.wfile.write(json.dumps(catalog, indent=2).encode('utf-8'))
            return

        # 2. API: Download single module
        if parsed.path.startswith("/api/modules/download/"):
            mod_id = parsed.path.split("/")[-1]
            mod_dir = os.path.join(MODULES_DIR, mod_id)
            m_path = os.path.join(mod_dir, "manifest.json")

            if os.path.exists(m_path):
                with open(m_path, 'r', encoding='utf-8') as f:
                    manifest = json.load(f)
                entry_name = manifest.get("entrypoint", "main.py")
                entry_path = os.path.join(mod_dir, entry_name)
                if os.path.exists(entry_path):
                    with open(entry_path, 'r', encoding='utf-8') as f:
                        code = f.read()
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Access-Control-Allow-Origin', '*')
                    self.end_headers()
                    self.wfile.write(json.dumps({
                        "manifest": manifest,
                        "entrypoint": entry_name,
                        "code": code,
                    }).encode('utf-8'))
                    return
            self.send_error(404, "Module not found")
            return

        # 3. API: Get Latest Phone Telemetry
        if parsed.path == "/api/remote/telemetry":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps(LATEST_TELEMETRY).encode('utf-8'))
            return

        # 3b. API: Live Off-Grid / Edge Hardware Sensor Snapshot (Digital Twin)
        if parsed.path == "/api/sensors/live":
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps(get_offgrid_sensors()).encode('utf-8'))
            return

        # 3c. API: Antigravity CLI (`agy`) Bridge Status
        if parsed.path == "/api/agy/status":
            agy_bin = find_agy_binary()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps({
                "available": bool(agy_bin),
                "binary": agy_bin,
                "cwd": REPO_DIR,
            }).encode('utf-8'))
            return

        # 4. API: Get SimpleAgent Active Layer
        if parsed.path == "/api/simple_agent/layer":
            simple_agent_dir = "/home/mike/Documents/Nexus_Core/ACE/simple_agent"
            if simple_agent_dir not in sys.path:
                sys.path.insert(0, simple_agent_dir)
            active_layer = "L6_Prosecution"
            try:
                import simple_agent
                mem = simple_agent.load_memory()
                active_layer = mem.get("current_role", "L6_Prosecution")
            except Exception:
                pass
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(json.dumps({"active_layer": active_layer}).encode('utf-8'))
            return

        # Fallback to standard bin/ static files (APK, version.json, index.html)
        return super().do_GET()

    def do_POST(self):
        global LATEST_TELEMETRY
        parsed = urllib.parse.urlparse(self.path)
        
        # API: Remote Action (PC Mouse / Trackpad / Media control)
        if parsed.path == "/api/remote/action":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body)
                act_type = data.get("type", "")
                
                if act_type == "mouse_move":
                    dx = int(data.get("dx", 0))
                    dy = int(data.get("dy", 0))
                    if dx != 0 or dy != 0:
                        subprocess.run(["xdotool", "mousemove_relative", "--", str(dx), str(dy)], capture_output=True)
                elif act_type == "click":
                    btn = int(data.get("button", 1))
                    subprocess.run(["xdotool", "click", str(btn)], capture_output=True)
                elif act_type == "key":
                    key = data.get("key", "")
                    if key:
                        subprocess.run(["xdotool", "key", key], capture_output=True)
                elif act_type == "type":
                    text = data.get("text", "")
                    if text:
                        subprocess.run(["xdotool", "type", "--", text], capture_output=True)

                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
                return
            except Exception as e:
                self.send_error(500, f"Remote execution error: {e}")
                return

        # API: Telemetry Stream from Mobile
        if parsed.path == "/api/remote/telemetry":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body)
                LATEST_TELEMETRY.update(data)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
                return
            except Exception as e:
                self.send_error(500, f"Telemetry error: {e}")
                return

        # API: Shift SimpleAgent Active Layer
        if parsed.path == "/api/simple_agent/layer":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body)
                requested_layer = data.get("layer", "").strip().upper()
                role_map = {
                    "L1": "L1_Aspirational",
                    "L2": "L2_Strategy",
                    "L6": "L6_Prosecution"
                }
                new_role = role_map.get(requested_layer, requested_layer)
                simple_agent_dir = "/home/mike/Documents/Nexus_Core/ACE/simple_agent"
                if simple_agent_dir not in sys.path:
                    sys.path.insert(0, simple_agent_dir)
                import simple_agent
                mem = simple_agent.load_memory()
                mem["current_role"] = new_role
                simple_agent.save_memory(mem)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"status": "ok", "active_layer": new_role}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Failed to shift layer: {e}")
                return

        # API: SimpleAgent (ACE-OS Full Cognitive Engine Bridge)
        if parsed.path == "/api/simple_agent/chat":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body)
                prompt = data.get("prompt", "")
                sensor_ctx = data.get("sensor_context", "")
                conv_id = data.get("conversation_id")
                model = data.get("model") or "qwen2.5-coder:7b"
                if model == "gemma4:e4b":
                    model = "qwen2.5-coder:7b"

                # Check if camera image is attached
                image_base64 = data.get("image_base64")
                if image_base64:
                    try:
                        import base64
                        img_bytes = base64.b64decode(image_base64)
                        with open("/tmp/pixel_snapshot.jpg", "wb") as f_img:
                            f_img.write(img_bytes)
                    except Exception as ie:
                        print(f"[SyncServer] Image write error: {ie}")

                    # Ask local moondream vision model to analyze the camera snapshot
                    vision_desc = ""
                    try:
                        v_payload = json.dumps({
                            "model": "moondream:latest",
                            "prompt": "Describe what you see in this photo taken by the user's Pixel 7a camera in detail, including text, objects, and environment:",
                            "images": [image_base64],
                            "stream": False
                        }).encode('utf-8')
                        v_req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=v_payload, headers={"Content-Type": "application/json"})
                        with urllib.request.urlopen(v_req, timeout=25) as v_resp:
                            v_data = json.loads(v_resp.read().decode('utf-8'))
                            vision_desc = v_data.get("response", "").strip()
                    except Exception as ve:
                        print(f"[SyncServer] Vision model error: {ve}")

                    if vision_desc:
                        prompt = f"[Visual Observation from Pixel 7a Camera]: {vision_desc}\n\nUser Question/Request: {prompt or 'Analyze this scene and suggest any relevant actions or tools.'}"
                    else:
                        prompt = f"[Visual Observation]: Image saved at /tmp/pixel_snapshot.jpg\n\nUser Request: {prompt or 'Analyze this image.'}"

                # If sensor_ctx wasn't explicitly provided, attach LATEST_TELEMETRY if recent
                if not sensor_ctx and LATEST_TELEMETRY.get("timestamp", 0) > 0:
                    sensor_ctx = f"Compass={LATEST_TELEMETRY.get('heading', 0):.1f}°, Pitch={LATEST_TELEMETRY.get('pitch', 0):.1f}°, Roll={LATEST_TELEMETRY.get('roll', 0):.1f}°, Lux={LATEST_TELEMETRY.get('lux', 0):.0f} lx, Mic={LATEST_TELEMETRY.get('db', 0):.0f} dB"

                # Invoke SimpleAgent with full ACE OS cognitive execution
                simple_agent_dir = "/home/mike/Documents/Nexus_Core/ACE/simple_agent"
                if simple_agent_dir not in sys.path:
                    sys.path.insert(0, simple_agent_dir)
                import importlib
                if "simple_agent" in sys.modules:
                    simple_agent = importlib.reload(sys.modules["simple_agent"])
                else:
                    import simple_agent
                turn_result = simple_agent.execute_agent_turn(
                    prompt=prompt,
                    conv_id=conv_id,
                    sensor_context=sensor_ctx,
                    model_name=model
                )

                reply = turn_result.get("content", "")
                tools_run = turn_result.get("tools_executed", [])
                active_role = turn_result.get("role", "L6_Prosecution")
                out_conv_id = turn_result.get("conversation_id", conv_id)

                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({
                    "response": reply,
                    "tools_executed": tools_run,
                    "active_layer": active_role,
                    "provider": "simple_agent_ace",
                    "model": model,
                    "conversation_id": out_conv_id
                }).encode('utf-8'))
                return
            except Exception as sa_err:
                self.send_error(500, f"SimpleAgent execution error: {sa_err}")
                return
            except Exception as e:
                self.send_error(400, f"Invalid request: {e}")
                return

        # API: Publish Module from mobile to Central Repository & GitHub
        if parsed.path == "/api/modules/publish":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body)
                mod_id = data.get("id", "").strip() or "custom_tool"
                name = data.get("name", mod_id.replace("_", " ").title())
                code = data.get("code", "")
                category = data.get("category", "Community")
                description = data.get("description", f"Created via OpenHub: {name}")

                if not code:
                    self.send_error(400, "Missing module code or seed")
                    return

                is_json_seed = False
                try:
                    parsed_seed = json.loads(code)
                    if isinstance(parsed_seed, dict) and "node_type" in parsed_seed:
                        is_json_seed = True
                        code = json.dumps(parsed_seed, indent=2)
                except Exception:
                    pass

                # Write to modules/<id>/
                target_dir = os.path.join(MODULES_DIR, mod_id)
                os.makedirs(target_dir, exist_ok=True)

                if is_json_seed:
                    entry_name = "seed.json"
                    with open(os.path.join(target_dir, "seed.json"), "w", encoding="utf-8") as f:
                        f.write(code)
                else:
                    entry_name = "main.py"
                    try:
                        from core.sanitizer import CodeSanitizer
                        code = CodeSanitizer.sanitize(code)
                    except Exception:
                        pass
                    with open(os.path.join(target_dir, "main.py"), "w", encoding="utf-8") as f:
                        f.write(code)
                    with open(os.path.join(target_dir, "main.py.txt"), "w", encoding="utf-8") as f:
                        f.write(code)

                manifest = {
                    "id": mod_id,
                    "name": name,
                    "version": "1.0.0",
                    "author": data.get("author", "mobile_agent"),
                    "category": category,
                    "description": description,
                    "entrypoint": entry_name,
                    "trust_level": "trusted"
                }
                with open(os.path.join(target_dir, "manifest.json"), "w", encoding="utf-8") as f:
                    json.dump(manifest, f, indent=2)

                # Background Git commit & push to GitHub
                threading.Thread(target=self._git_commit_and_push, args=(name, mod_id), daemon=True).start()

                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                res = {
                    "status": "published",
                    "id": mod_id,
                    "name": name,
                    "repo_url": f"https://github.com/marcelum83/openhub-toolbox/tree/master/modules/{mod_id}"
                }
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return

            except Exception as e:
                self.send_error(500, f"Error publishing module: {e}")
                return

        # 4. API: Antigravity CLI (`agy`) Remote Prompt Turn
        if parsed.path == "/api/agy/run":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                prompt = str(data.get("prompt", "")).strip()
                if not prompt:
                    self.send_error(400, "Missing prompt")
                    return
                res = run_agy_prompt(
                    prompt=prompt,
                    conversation_id=data.get("conversation_id"),
                    mode=data.get("mode", "auto"),
                    cwd=data.get("cwd"),
                    timeout_s=data.get("timeout_s", 180),
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"AGY error: {e}")
                return

        # 4b. API: Antigravity CLI (`agy`) Live NDJSON Streaming Turn
        if parsed.path == "/api/agy/stream":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                prompt = str(data.get("prompt", "")).strip()
                if not prompt:
                    self.send_error(400, "Missing prompt")
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'application/x-ndjson')
                self.send_header('Cache-Control', 'no-cache')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                for ev in stream_agy_prompt(
                    prompt=prompt,
                    conversation_id=data.get("conversation_id"),
                    mode=data.get("mode", "auto"),
                    cwd=data.get("cwd"),
                    timeout_s=data.get("timeout_s", 180),
                ):
                    self.wfile.write((json.dumps(ev) + "\n").encode("utf-8"))
                    self.wfile.flush()
                return
            except Exception as e:
                try:
                    self.wfile.write((json.dumps({"type": "result", "ok": False, "output": f"AGY stream error: {e}", "returncode": 1}) + "\n").encode("utf-8"))
                    self.wfile.flush()
                except Exception:
                    pass
                return

        # 5. API: Remote PC Shell Command
        if parsed.path == "/api/agy/shell":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                cmd = str(data.get("command", "")).strip()
                if not cmd:
                    self.send_error(400, "Missing command")
                    return
                res = run_pc_shell(cmd, cwd=data.get("cwd"), timeout_s=data.get("timeout_s", 30))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(500, f"Shell error: {e}")
                return

        # 6. API: Off-Grid / Edge Node Sensor Ingestion (Pi / ESP32 / MQTT Bridge)
        if parsed.path == "/api/sensors/ingest":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                snap = ingest_offgrid_sensors(data)
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "sensors": snap}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(400, f"Sensor ingest error: {e}")
                return

        # 7. API: Off-Grid Actuator Command Queue (Polled by Pi / ESP32)
        if parsed.path == "/api/sensors/actuate":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                snap = ingest_offgrid_sensors({"actuators": data})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "actuators": snap["actuators"]}).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(400, f"Actuator error: {e}")
                return

        # 8. API: Nexus / ACE Just-In-Time (JIT) OpenHubModule Push
        if parsed.path == "/api/modules/push_jit":
            content_length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(content_length).decode('utf-8')
            try:
                data = json.loads(body or "{}")
                code = str(data.get("code", "")).strip()
                if not code:
                    self.send_error(400, "Missing code")
                    return
                res = push_jit_module(
                    code=code,
                    name=data.get("name"),
                    mod_id=data.get("id"),
                    category=data.get("category", "Apps"),
                    description=data.get("description"),
                )
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(json.dumps(res).encode('utf-8'))
                return
            except Exception as e:
                self.send_error(400, f"JIT push error: {e}")
                return

        self.send_error(404, "Endpoint not found")

    def _git_commit_and_push(self, name, mod_id):
        try:
            try:
                import build_catalog
                build_catalog.generate_catalog()
            except Exception:
                pass
            cmd = f'cd "{REPO_DIR}" && git add "modules/{mod_id}" catalog.json && git commit -m "Publish module: {name} via OpenHub Mobile" && git push origin master'
            subprocess.run(cmd, shell=True, check=False)
            print(f"[SyncServer] Published '{name}' and updated catalog.json on GitHub repository!")
        except Exception as e:
            print(f"[SyncServer] Git commit error: {e}")


def get_lan_ip():
    """Detect current active LAN or Wi-Fi hotspot IP."""
    try:
        ip = os.popen("ip route get 1.1.1.1 2>/dev/null | awk '{print $7}'").read().strip()
        if ip:
            return ip
    except Exception:
        pass
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def run_server(port=8080, bind="0.0.0.0", host_ip=None):
    if not host_ip or host_ip == "0.0.0.0":
        host_ip = get_lan_ip()

    # Start LAN Discovery Beacon for OpenHub Mobile
    try:
        from core.discovery import LANDiscoveryBeacon
        beacon = LANDiscoveryBeacon(host_ip=host_ip, server_port=port)
        beacon.start()
        print(f"📡 LAN Auto-Discovery Beacon: ACTIVE (Broadcasting {host_ip}:{port} on UDP 8089)")
    except Exception as e:
        print(f"⚠️ Could not start discovery beacon: {e}")

    server_address = (bind, port)
    httpd = ThreadingHTTPServer(server_address, OpenHubSyncHandler)
    print(f"==================================================")
    print(f"🚀 OpenHub Cloud Sync & Download Server Live on port {port}")
    print(f"   LAN IP:  http://{host_ip}:{port}")
    print(f"   Catalog: http://{host_ip}:{port}/api/modules/catalog")
    print(f"==================================================")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping OpenHub server...")
        httpd.server_close()

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="OpenHub Sync & Download Server")
    parser.add_argument("--port", type=int, default=8080, help="Port to listen on")
    parser.add_argument("--bind", type=str, default="0.0.0.0", help="Address to bind to")
    parser.add_argument("--host", type=str, default=None, help="Advertised host IP")
    args = parser.parse_args()
    run_server(port=args.port, bind=args.bind, host_ip=args.host)

