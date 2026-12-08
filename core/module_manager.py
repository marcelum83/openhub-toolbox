"""
OpenHub Module Manager
The single source of truth for creating, forking, mutating, promoting, and deleting modules.
Usable by both the UI layer and autonomous AI agents.
"""
import ast
import os
import re
import json
import shutil
from core.scanner import ModuleDescriptor, ModuleScanner
from core.security import TrustLevel


def infer_python_module_meta(code, fallback_name=None):
    """
    Extract a human-friendly (name, description, badge) from Python module source
    using its module/class docstring, falling back to `fallback_name`.
    """
    raw_name = None
    raw_desc = None
    try:
        tree = ast.parse(code or "")
        mod_doc = ast.get_docstring(tree)
        if mod_doc:
            lines = [ln.strip() for ln in mod_doc.splitlines() if ln.strip()]
            if lines:
                raw_name = re.sub(r"\s*\(OpenHubModule\)\s*$", "", lines[0], flags=re.IGNORECASE).strip(" -:\t")
            if len(lines) > 1:
                raw_desc = " ".join(lines[1:]).strip()
        if not raw_name:
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and node.name == "OpenHubModule":
                    cls_doc = ast.get_docstring(node)
                    if cls_doc:
                        raw_name = cls_doc.splitlines()[0].strip().rstrip(".")
                    break
    except SyntaxError:
        pass

    if not raw_name:
        if fallback_name:
            base = os.path.splitext(os.path.basename(str(fallback_name)))[0]
            raw_name = base.replace("_", " ").replace("-", " ").strip().title()
        else:
            raw_name = "Python Module"

    # Keep name readable and concise
    clean_name = re.sub(r"\s+", " ", raw_name).strip() or "Python Module"
    if len(clean_name) > 48:
        clean_name = clean_name[:48].rstrip()

    desc = raw_desc or f"Custom Python OpenHub module: {clean_name}"
    words = [w for w in re.findall(r"[A-Za-z0-9]+", clean_name) if w]
    if len(words) >= 2:
        badge = "".join(w[0] for w in words[:4]).upper()
    elif words:
        badge = words[0][:4].upper()
    else:
        badge = "PY"
    return clean_name, desc, badge


def strip_markdown_code_fences(text):
    """Extract Python source if pasted from an LLM response wrapped in ```python ... ```."""
    if not text or not isinstance(text, str):
        return ""
    m = re.search(r"```(?:python|py)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return text.strip()


def extract_python_pcb_pins(path):
    """
    Statically inspect a `.py` module for an opt-in `PCB_PINS` declaration
    (either module-level or on `class OpenHubModule`).
    Returns `{"inputs": [...], "outputs": [...]}` or `None` if not declared.
    """
    if not path or not str(path).lower().endswith(".py") or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
    except Exception:
        return None

    def _eval_assign(stmts):
        for node in stmts:
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name) and tgt.id == "PCB_PINS":
                        try:
                            val = ast.literal_eval(node.value)
                            if isinstance(val, dict):
                                ins = [str(x) for x in val.get("inputs", []) if str(x).strip()]
                                outs = [str(x) for x in val.get("outputs", []) if str(x).strip()]
                                if ins or outs:
                                    return {"inputs": ins, "outputs": outs}
                        except Exception:
                            return None
        return None

    # Prefer OpenHubModule.PCB_PINS, then module-level PCB_PINS
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "OpenHubModule":
            found = _eval_assign(node.body)
            if found:
                return found
    return _eval_assign(tree.body)


def is_pcb_circuit_file(path):
    """Return True if `path` points to a native Wireworld+ `.json` PCB chip definition."""
    if not path or not str(path).lower().endswith(".json") or not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return isinstance(data, dict) and (
            data.get("format") == "wireworld_pcb"
            or ("cols" in data and "rows" in data and "tiles" in data)
        )
    except Exception:
        return False


class ModuleManager:
    def __init__(self, root_dir=None):
        if root_dir is None:
            root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.root_dir = os.path.abspath(root_dir)
        self.modules_dir = os.path.join(self.root_dir, "modules")
        self.scratch_dir = os.path.join(self.modules_dir, "scratch")
        self.circuits_dir = os.path.join(self.root_dir, "circuits")

        os.makedirs(self.modules_dir, exist_ok=True)
        os.makedirs(self.scratch_dir, exist_ok=True)
        os.makedirs(self.circuits_dir, exist_ok=True)
        self.ensure_source_files()
        self.scanner = ModuleScanner(self.modules_dir)
        self.circuit_scanner = ModuleScanner(self.circuits_dir)

    def ensure_source_files(self):
        """Ensures that all permanent modules have their .py source files restored from .txt if stripped by Android packager."""
        if not os.path.exists(self.modules_dir):
            return
        for item in os.listdir(self.modules_dir):
            item_path = os.path.join(self.modules_dir, item)
            if os.path.isdir(item_path):
                main_py = os.path.join(item_path, "main.py")
                main_txt = os.path.join(item_path, "main.py.txt")
                if not os.path.exists(main_py) and os.path.exists(main_txt):
                    try:
                        shutil.copyfile(main_txt, main_py)
                    except Exception as e:
                        print(f"[ModuleManager] Failed to restore {main_py}: {e}")

    def scan(self):
        """Returns (permanent_modules, scratch_modules) from `modules/`."""
        self.ensure_source_files()
        return self.scanner.scan_all()

    def scan_circuits(self):
        """Returns Wireworld+ PCB chip descriptors from `circuits/` (plus any legacy PCB chips in `modules/`)."""
        chips, _ = self.circuit_scanner.scan_all()
        seen = {d.id for d in chips}
        # Include any legacy/test PCB chips stored under modules/
        perm_mods, _ = self.scanner.scan_all()
        for desc in perm_mods:
            if desc.id not in seen and is_pcb_circuit_file(desc.entrypoint):
                chips.append(desc)
                seen.add(desc.id)
        return chips

    def create_scratch(self, code, prompt="custom_tool", extension=".py"):
        """
        Creates a new disposable scratch script or JSON seed in modules/scratch/.
        Filename format: tmp_NNN_<slug><extension>
        """
        ext = extension if extension.startswith(".") else f".{extension}"
        existing = [
            f for f in os.listdir(self.scratch_dir)
            if f.startswith("tmp_") and f.endswith((".py", ".json"))
        ]
        max_idx = 0
        for f in existing:
            m = re.match(r'^tmp_(\d+)_', f)
            if m:
                try:
                    max_idx = max(max_idx, int(m.group(1)))
                except ValueError:
                    pass
        next_idx = max_idx + 1
        
        slug = "_".join(prompt.lower().split()[:4])
        slug = re.sub(r'[^a-z0-9_]', '', slug).strip('_') or "tool"
        filename = f"tmp_{next_idx:03d}_{slug}{ext}"
        file_path = os.path.join(self.scratch_dir, filename)

        if ext == ".py":
            try:
                from core.sanitizer import CodeSanitizer
                code = CodeSanitizer.sanitize(code)
            except Exception:
                pass

        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(code)

        return ModuleDescriptor(
            mod_id=os.path.splitext(filename)[0],
            name=slug.replace("_", " ").title(),
            category="Scratch",
            description=f"Draft: {prompt}",
            entrypoint=file_path,
            trust_level=TrustLevel.EXPERIMENTAL,
            is_scratch=True
        )

    def fork(self, descriptor, new_title=None):
        """
        Forks any module (permanent or scratch) into a new disposable scratchpad for safe experimentation.
        """
        code = self.read_code(descriptor)
        base_name = descriptor.name.lower().replace(" ", "_")
        fork_label = f"fork_{base_name}" if not new_title else new_title.lower().replace(" ", "_")
        ext = ".json" if descriptor.entrypoint.lower().endswith(".json") else ".py"
        return self.create_scratch(code, prompt=fork_label, extension=ext)

    def promote_to_permanent(self, descriptor, name, category="Tools", description=None):
        """
        Graduates a scratch script or JSON seed into a permanent module directory with a manifest.json.
        """
        mod_id = re.sub(r'[^a-z0-9_]', '', name.lower().replace(" ", "_").replace("-", "_"))
        target_dir = os.path.join(self.modules_dir, mod_id)
        os.makedirs(target_dir, exist_ok=True)

        code = self.read_code(descriptor)
        is_json = descriptor.entrypoint.lower().endswith(".json")
        is_pcb = is_pcb_circuit_file(descriptor.entrypoint)
        entry_name = "circuit.json" if is_pcb else ("seed.json" if is_json else "main.py")
        target_main = os.path.join(target_dir, entry_name)
        with open(target_main, 'w', encoding='utf-8') as f:
            f.write(code)
        if entry_name.endswith(".py"):
            try:
                with open(target_main + ".txt", 'w', encoding='utf-8') as f:
                    f.write(code)
            except Exception:
                pass

        desc_text = description or f"Saved tool: {name}"
        manifest = {
            "id": mod_id,
            "name": name,
            "version": "1.0.0",
            "author": "mike",
            "category": category,
            "description": desc_text,
            "entrypoint": entry_name,
            "trust_level": TrustLevel.TRUSTED
        }
        with open(os.path.join(target_dir, "manifest.json"), 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2)

        return ModuleDescriptor(
            mod_id=mod_id,
            name=name,
            category=category,
            description=desc_text,
            entrypoint=target_main,
            trust_level=TrustLevel.TRUSTED,
            path=target_dir,
            is_scratch=False
        )

    def create_pcb_chip(
        self,
        name,
        engine=None,
        category="Basics",
        archetype="pad",
        badge=None,
        color=None,
        description=None,
        mod_id=None,
    ):
        """Create and persist a native `circuit.json` Wireworld+ PCB chip module."""
        from core.wireworld import WireworldEngine, _clean_ascii, _short_badge

        clean_name = _clean_ascii(name, "Custom Chip")
        slug = re.sub(r"[^a-z0-9_]", "_", str(mod_id or clean_name).lower().replace("-", "_")).strip("_") or "custom_chip"
        if mod_id is None:
            cand = slug
            idx = 2
            while os.path.exists(os.path.join(self.circuits_dir, cand)):
                cand = f"{slug}_{idx}"
                idx += 1
            slug = cand

        if engine is None:
            eng = WireworldEngine(cols=13, rows=9, tick_hz=8.0)
            p_in = eng.add_tile_from_preset("pin_in", col=1, row=4, tile_id="pin_in", label="Chip IN")
            p_out = eng.add_tile_from_preset("pin_out", col=10, row=4, tile_id="pin_out", label="Chip OUT")
            if p_in and p_out:
                eng.draw_copper_line(p_in.col + p_in.w, 4, p_out.col - 1, 4)
        else:
            eng = engine

        bdg = _short_badge(badge or clean_name, "CHIP")
        col_rgba = list(color) if color else [0.18, 0.92, 0.76, 1.0]
        target_dir = os.path.join(self.circuits_dir, slug)
        os.makedirs(target_dir, exist_ok=True)

        circuit_data = eng.to_dict()
        circuit_data["format"] = "wireworld_pcb"
        circuit_data["name"] = clean_name
        circuit_data["badge"] = bdg
        circuit_data["color"] = col_rgba

        circuit_path = os.path.join(target_dir, "circuit.json")
        with open(circuit_path, "w", encoding="utf-8") as f:
            json.dump(circuit_data, f, indent=2)

        desc_text = description or f"Custom Wireworld PCB chip: {clean_name}"
        manifest = {
            "id": slug,
            "name": clean_name,
            "version": "1.0.0",
            "author": "user",
            "category": category or "Basics",
            "archetype": archetype or "pad",
            "badge": bdg,
            "color": col_rgba,
            "description": desc_text,
            "entrypoint": "circuit.json",
            "trust_level": TrustLevel.TRUSTED,
        }
        with open(os.path.join(target_dir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        return ModuleDescriptor(
            mod_id=slug,
            name=clean_name,
            category=manifest["category"],
            description=desc_text,
            entrypoint=circuit_path,
            trust_level=TrustLevel.TRUSTED,
            path=target_dir,
            is_scratch=False,
            archetype=manifest["archetype"],
            badge=bdg,
            color=col_rgba,
        )

    def save_pcb_chip(self, descriptor, engine):
        """Overwrite a native `.json` Wireworld PCB module file directly from `engine`."""
        data = engine.to_dict()
        data["format"] = "wireworld_pcb"
        if getattr(descriptor, "name", None):
            data["name"] = descriptor.name
        if getattr(descriptor, "badge", None):
            data["badge"] = descriptor.badge
        if getattr(descriptor, "color", None):
            data["color"] = list(descriptor.color)
        with open(descriptor.entrypoint, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return descriptor.entrypoint

    def create_python_module(
        self,
        code,
        name=None,
        category="Apps",
        description=None,
        mod_id=None,
        badge=None,
        color=None,
        sanitize=True,
        overwrite=False,
    ):
        """Create and persist a permanent Python (`main.py`) OpenHubModule."""
        if not code or not str(code).strip():
            raise ValueError("Python module code is empty.")

        src = str(code)
        if sanitize:
            try:
                from core.sanitizer import CodeSanitizer
                src = CodeSanitizer.sanitize(src)
            except Exception:
                pass

        # Validate Python syntax up front so broken code is rejected cleanly
        ast.parse(src)

        inferred_name, inferred_desc, inferred_badge = infer_python_module_meta(src, fallback_name=name)
        clean_name = (name or inferred_name or "Python Module").strip()
        desc_text = (description or inferred_desc or f"Custom Python OpenHub module: {clean_name}").strip()
        bdg = (badge or inferred_badge or "PY")[:4].upper()
        col_rgba = list(color) if color else [0.02, 0.71, 0.83, 1.0]

        slug_source = str(mod_id or clean_name).lower().replace("-", "_").replace(" ", "_")
        slug = re.sub(r"[^a-z0-9_]", "", slug_source).strip("_") or "python_module"
        if mod_id is None and not overwrite:
            cand = slug
            idx = 2
            while os.path.exists(os.path.join(self.modules_dir, cand)):
                cand = f"{slug}_{idx}"
                idx += 1
            slug = cand

        target_dir = os.path.join(self.modules_dir, slug)
        os.makedirs(target_dir, exist_ok=True)

        main_path = os.path.join(target_dir, "main.py")
        with open(main_path, "w", encoding="utf-8") as f:
            f.write(src)
        try:
            with open(main_path + ".txt", "w", encoding="utf-8") as f:
                f.write(src)
        except Exception:
            pass

        manifest = {
            "id": slug,
            "name": clean_name,
            "version": "1.0.0",
            "author": "user",
            "category": category or "Apps",
            "archetype": "app",
            "badge": bdg,
            "color": col_rgba,
            "description": desc_text,
            "entrypoint": "main.py",
            "trust_level": TrustLevel.TRUSTED,
        }
        with open(os.path.join(target_dir, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2)

        return ModuleDescriptor(
            mod_id=slug,
            name=clean_name,
            category=manifest["category"],
            description=desc_text,
            entrypoint=main_path,
            trust_level=TrustLevel.TRUSTED,
            path=target_dir,
            is_scratch=False,
            archetype=manifest["archetype"],
            badge=bdg,
            color=col_rgba,
        )

    def import_python_file(
        self,
        file_path,
        name=None,
        category="Apps",
        description=None,
        mod_id=None,
        sanitize=True,
        overwrite=False,
    ):
        """Import a standalone `.py` OpenHubModule file into `modules/<id>/main.py`."""
        abs_path = os.path.abspath(os.path.expanduser(str(file_path)))
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"Python module file not found: {abs_path}")
        with open(abs_path, "r", encoding="utf-8") as f:
            code = f.read()
        fallback = name
        if not fallback:
            # Prefer docstring title over generic filenames like gemini-code-1234.py
            inferred_name, _, _ = infer_python_module_meta(code, fallback_name=abs_path)
            fallback = inferred_name
        return self.create_python_module(
            code=code,
            name=fallback,
            category=category,
            description=description,
            mod_id=mod_id,
            sanitize=sanitize,
            overwrite=overwrite,
        )

    def list_input_python_files(self):
        """Return sorted absolute paths to `.py` files placed in `<root>/input/`."""
        input_dir = os.path.join(self.root_dir, "input")
        if not os.path.isdir(input_dir):
            return []
        files = []
        for fn in sorted(os.listdir(input_dir)):
            if fn.endswith(".py") and not fn.startswith("__"):
                full = os.path.join(input_dir, fn)
                if os.path.isfile(full):
                    files.append(full)
        return files

    def list_pcb_chips(self):
        """
        Return metadata for every native `circuit.json` PCB chip in `circuits/`
        plus any opt-in Python OpenHubModule declaring `PCB_PINS`.
        """
        chips = []
        seen = set()
        for desc in self.scan_circuits():
            if is_pcb_circuit_file(desc.entrypoint):
                seen.add(desc.id)
                chips.append({
                    "id": desc.id,
                    "name": desc.name,
                    "badge": desc.badge or desc.id[:4].upper(),
                    "color": desc.color or [0.18, 0.92, 0.76, 1.0],
                    "category": desc.category,
                    "circuit_path": desc.entrypoint,
                    "kind": "circuit",
                })

        permanent, _ = self.scan()
        for desc in permanent:
            if desc.id in seen:
                continue
            pins = extract_python_pcb_pins(desc.entrypoint)
            if pins:
                seen.add(desc.id)
                chips.append({
                    "id": desc.id,
                    "name": desc.name,
                    "badge": desc.badge or desc.id[:4].upper(),
                    "color": desc.color or [0.02, 0.71, 0.83, 1.0],
                    "category": "Apps",
                    "circuit_path": None,
                    "entrypoint": desc.entrypoint,
                    "kind": "python_bridge",
                    "pcb_pins": pins,
                })
        return chips

    def delete(self, descriptor):
        """Deletes a scratch script or permanent module directory."""
        if descriptor.is_scratch:
            if os.path.exists(descriptor.entrypoint):
                os.remove(descriptor.entrypoint)
        else:
            if descriptor.path and os.path.isdir(descriptor.path):
                shutil.rmtree(descriptor.path)

    def read_code(self, descriptor):
        """Reads source code from descriptor's entrypoint."""
        entrypoint = descriptor.entrypoint
        if not os.path.exists(entrypoint):
            txt_path = entrypoint + ".txt"
            if os.path.exists(txt_path):
                try:
                    shutil.copyfile(txt_path, entrypoint)
                except Exception:
                    pass
                with open(txt_path, 'r', encoding='utf-8') as f:
                    return f.read()
            raise FileNotFoundError(f"Source file not found: {entrypoint}")
        with open(entrypoint, 'r', encoding='utf-8') as f:
            return f.read()

    def save_code(self, descriptor, new_code):
        """Overwrites the entrypoint file with updated code."""
        with open(descriptor.entrypoint, 'w', encoding='utf-8') as f:
            f.write(new_code)
        txt_path = descriptor.entrypoint + ".txt"
        try:
            with open(txt_path, 'w', encoding='utf-8') as f:
                f.write(new_code)
        except Exception:
            pass

    def publish_module(self, descriptor, server_host="10.112.214.29:8080", callback=None):
        """Asynchronously publishes a tool to the Central OpenHub & GitHub Repository."""
        def _worker():
            try:
                import urllib.request
                from kivy.clock import Clock
                code = self.read_code(descriptor)
                url = f"http://{server_host}/api/modules/publish"
                payload = json.dumps({
                    "id": descriptor.id,
                    "name": descriptor.name,
                    "category": descriptor.category,
                    "description": descriptor.description,
                    "code": code
                }).encode('utf-8')
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                    if callback:
                        Clock.schedule_once(lambda dt: callback(True, data.get("repo_url", ""), None), 0)
            except Exception as e:
                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt, err=e: callback(False, None, str(err)), 0)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def fetch_github_catalog(self, repo="marcelum83/openhub-toolbox", branch="master", token=None, callback=None):
        """Fetches the module catalog directly from GitHub repository or raw catalog.json."""
        def _worker():
            try:
                import urllib.request
                from kivy.clock import Clock
                headers = {"User-Agent": "OpenHub-Client"}
                if token and token.strip():
                    headers["Authorization"] = f"token {token.strip()}"

                catalog = None
                # Strategy 1: Try reading catalog.json directly
                catalog_url = f"https://raw.githubusercontent.com/{repo}/{branch}/catalog.json"
                try:
                    req = urllib.request.Request(catalog_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=7) as resp:
                        if resp.status == 200:
                            catalog = json.loads(resp.read().decode('utf-8'))
                except Exception as cat_err:
                    # If raw failed with token, try API contents endpoint with raw Accept header
                    if token and token.strip():
                        try:
                            api_url = f"https://api.github.com/repos/{repo}/contents/catalog.json?ref={branch}"
                            api_headers = dict(headers)
                            api_headers["Accept"] = "application/vnd.github.v3.raw"
                            req = urllib.request.Request(api_url, headers=api_headers)
                            with urllib.request.urlopen(req, timeout=7) as resp:
                                if resp.status == 200:
                                    catalog = json.loads(resp.read().decode('utf-8'))
                        except Exception:
                            catalog = None

                # Strategy 2: Fallback to GitHub Contents API for modules/
                if not catalog:
                    from concurrent.futures import ThreadPoolExecutor
                    api_url = f"https://api.github.com/repos/{repo}/contents/modules?ref={branch}"
                    req = urllib.request.Request(api_url, headers=headers)
                    with urllib.request.urlopen(req, timeout=9) as resp:
                        items = json.loads(resp.read().decode('utf-8'))
                    
                    dirs = [it["name"] for it in items if it.get("type") == "dir" and it.get("name") not in ("scratch", "__pycache__")]
                    
                    def _fetch_one_manifest(dir_name):
                        m_url = f"https://raw.githubusercontent.com/{repo}/{branch}/modules/{dir_name}/manifest.json"
                        try:
                            m_req = urllib.request.Request(m_url, headers=headers)
                            with urllib.request.urlopen(m_req, timeout=4) as m_resp:
                                m_data = json.loads(m_resp.read().decode('utf-8'))
                                m_data["dir_name"] = dir_name
                                return m_data
                        except Exception:
                            return {
                                "id": dir_name,
                                "dir_name": dir_name,
                                "name": dir_name.replace("_", " ").title(),
                                "version": "1.0.0",
                                "author": "community",
                                "category": "Tools",
                                "description": f"Sub-app: {dir_name}",
                                "files": ["manifest.json", "main.py"]
                            }

                    with ThreadPoolExecutor(max_workers=8) as executor:
                        catalog = list(executor.map(_fetch_one_manifest, dirs))

                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt: callback(True, catalog, None), 0)
            except Exception as e:
                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt, err=e: callback(False, None, str(err)), 0)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def install_github_module(self, item_or_id, repo="marcelum83/openhub-toolbox", branch="master", token=None, callback=None):
        """Downloads a module directly from GitHub into local modules/ directory."""
        def _worker():
            try:
                import urllib.request
                from kivy.clock import Clock

                if isinstance(item_or_id, dict):
                    dir_name = item_or_id.get("dir_name") or item_or_id.get("id")
                    file_list = item_or_id.get("files") or ["manifest.json", "main.py"]
                else:
                    dir_name = str(item_or_id)
                    file_list = ["manifest.json", "main.py"]

                if "manifest.json" not in file_list:
                    file_list.append("manifest.json")
                if "main.py" not in file_list:
                    file_list.append("main.py")

                headers = {"User-Agent": "OpenHub-Client"}
                if token and token.strip():
                    headers["Authorization"] = f"token {token.strip()}"

                target_dir = os.path.join(self.modules_dir, dir_name)
                os.makedirs(target_dir, exist_ok=True)

                saved_files = []
                for fname in file_list:
                    raw_url = f"https://raw.githubusercontent.com/{repo}/{branch}/modules/{dir_name}/{fname}"
                    content = None
                    try:
                        req = urllib.request.Request(raw_url, headers=headers)
                        with urllib.request.urlopen(req, timeout=8) as resp:
                            if resp.status == 200:
                                content = resp.read()
                    except Exception:
                        # Fallback to GitHub contents API if raw failed
                        if token and token.strip():
                            api_url = f"https://api.github.com/repos/{repo}/contents/modules/{dir_name}/{fname}?ref={branch}"
                            api_headers = dict(headers)
                            api_headers["Accept"] = "application/vnd.github.v3.raw"
                            try:
                                api_req = urllib.request.Request(api_url, headers=api_headers)
                                with urllib.request.urlopen(api_req, timeout=8) as resp:
                                    if resp.status == 200:
                                        content = resp.read()
                            except Exception:
                                pass

                    if content is not None:
                        dest_path = os.path.join(target_dir, fname)
                        with open(dest_path, "wb") as f:
                            f.write(content)
                        saved_files.append(fname)
                        if fname == "main.py":
                            with open(os.path.join(target_dir, "main.py.txt"), "wb") as f:
                                f.write(content)

                if "main.py" not in saved_files:
                    raise RuntimeError(f"Failed to download main.py for module '{dir_name}' from GitHub.")

                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt: callback(True, dir_name, None), 0)
            except Exception as e:
                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt, err=e: callback(False, None, str(err)), 0)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def uninstall_module(self, mod_id_or_dir):
        """Safely uninstalls and removes a permanent module from local modules/ storage."""
        if not mod_id_or_dir or mod_id_or_dir == "scratch":
            return False
        # Try direct directory match
        target_dir = os.path.join(self.modules_dir, mod_id_or_dir)
        if not os.path.isdir(target_dir):
            # Check by manifest id
            found = False
            for item in os.listdir(self.modules_dir):
                m_path = os.path.join(self.modules_dir, item, "manifest.json")
                if os.path.exists(m_path):
                    try:
                        with open(m_path, "r", encoding="utf-8") as f:
                            d = json.load(f)
                            if d.get("id") == mod_id_or_dir:
                                target_dir = os.path.join(self.modules_dir, item)
                                found = True
                                break
                    except Exception:
                        pass
            if not found:
                return False

        try:
            shutil.rmtree(target_dir)
            return True
        except Exception as e:
            print(f"[ModuleManager] Error uninstalling {mod_id_or_dir}: {e}")
            return False

    def fetch_community_catalog(self, server_host="10.112.214.29:8080", callback=None):
        """Fetches catalog of modules from the central workstation LAN server."""
        def _worker():
            try:
                import urllib.request
                from kivy.clock import Clock
                url = f"http://{server_host}/api/modules/catalog"
                req = urllib.request.Request(url, headers={"User-Agent": "OpenHub-Client"})
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                    if callback:
                        Clock.schedule_once(lambda dt: callback(True, data, None), 0)
            except Exception as e:
                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt, err=e: callback(False, None, str(err)), 0)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def install_community_module(self, mod_id, server_host="10.112.214.29:8080", callback=None):
        """Downloads a community tool from the central workstation LAN server into local storage."""
        def _worker():
            try:
                import urllib.request
                from kivy.clock import Clock
                url = f"http://{server_host}/api/modules/download/{mod_id}"
                req = urllib.request.Request(url, headers={"User-Agent": "OpenHub-Client"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                    manifest = data.get("manifest", {})
                    code = data.get("code", "")
                    
                    target_dir = os.path.join(self.modules_dir, mod_id)
                    os.makedirs(target_dir, exist_ok=True)
                    with open(os.path.join(target_dir, "main.py"), "w", encoding="utf-8") as f:
                        f.write(code)
                    with open(os.path.join(target_dir, "main.py.txt"), "w", encoding="utf-8") as f:
                        f.write(code)
                    with open(os.path.join(target_dir, "manifest.json"), "w", encoding="utf-8") as f:
                        json.dump(manifest, f, indent=2)

                    if callback:
                        Clock.schedule_once(lambda dt: callback(True, mod_id, None), 0)
            except Exception as e:
                if callback:
                    from kivy.clock import Clock
                    Clock.schedule_once(lambda dt, err=e: callback(False, None, str(err)), 0)

        import threading
        threading.Thread(target=_worker, daemon=True).start()

    def fetch_catalog(self, updater, callback=None):
        """Unified catalog fetcher based on current settings (GitHub or LAN Server)."""
        src = updater.get_catalog_source()
        if src == "github":
            self.fetch_github_catalog(
                repo=updater.get_github_repo(),
                branch=updater.get_github_branch(),
                token=updater.get_github_token(),
                callback=callback
            )
        else:
            self.fetch_community_catalog(server_host=updater.server_host, callback=callback)

    def install_module(self, item_or_id, updater, callback=None):
        """Unified module installer based on current settings (GitHub or LAN Server)."""
        src = updater.get_catalog_source()
        if src == "github":
            self.install_github_module(
                item_or_id,
                repo=updater.get_github_repo(),
                branch=updater.get_github_branch(),
                token=updater.get_github_token(),
                callback=callback
            )
        else:
            mod_id = item_or_id.get("id") if isinstance(item_or_id, dict) else item_or_id
            self.install_community_module(mod_id, server_host=updater.server_host, callback=callback)
