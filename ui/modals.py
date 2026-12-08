"""
OpenHub Launcher Modals:
- ProgressBarWidget
- UpdateModal
- SettingsModal
- CommunityHubModal
- AppContextModal
"""
import time
from kivy.metrics import dp, sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.textinput import TextInput
from kivy.uix.modalview import ModalView
from kivy.uix.widget import Widget
from kivy.graphics import Color, RoundedRectangle, Line
from kivy.clock import Clock

from ui.themes import ColorSystem

class ProgressBarWidget(Widget):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.progress = 0.0
        self.bind(size=self.draw, pos=self.draw)

    def set_progress(self, val):
        self.progress = max(0.0, min(1.0, val))
        self.draw()

    def draw(self, *args):
        self.canvas.clear()
        with self.canvas:
            Color(0.15, 0.15, 0.22, 1.0)
            RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(6)])
            if self.progress > 0:
                Color(0.02, 0.71, 0.83, 1.0)
                RoundedRectangle(pos=self.pos, size=(self.width * self.progress, self.height), radius=[dp(6)])


class UpdateModal(ModalView):
    def __init__(self, update_info, updater, **kwargs):
        super().__init__(size_hint=(0.92, 0.65), auto_dismiss=True, **kwargs)
        self.update_info = update_info
        self.updater = updater

        root = BoxLayout(orientation='vertical', padding=dp(18), spacing=dp(12))
        with root.canvas.before:
            Color(0.09, 0.09, 0.13, 1.0)
            self.bg_rect = RoundedRectangle(size=root.size, pos=root.pos, radius=[dp(18)])
            Color(0.02, 0.71, 0.83, 0.8)
            self.border_rect = Line(rounded_rectangle=(root.x, root.y, root.width, root.height, dp(18)), width=1.5)
        root.bind(size=self._update_bg, pos=self._update_bg)

        lbl_title = Label(
            text="🚀 NEW UPDATE AVAILABLE",
            font_size="20sp",
            bold=True,
            color=(0.02, 0.71, 0.83, 1.0),
            size_hint_y=None,
            height=dp(36),
            halign='center'
        )
        root.add_widget(lbl_title)

        v_str = update_info.get("version", "1.0.0")
        b_date = update_info.get("build_date", "Latest")
        lbl_meta = Label(
            text=f"Version: v{v_str}  •  Built: {b_date}",
            font_size="13sp",
            color=(0.7, 0.7, 0.8, 1.0),
            size_hint_y=None,
            height=dp(24),
            halign='center'
        )
        root.add_widget(lbl_meta)

        changelog = update_info.get("changelog", "Core updates and sensor improvements.")
        lbl_change = Label(
            text=f"What's New:\n{changelog}",
            font_size="14sp",
            color=(0.9, 0.9, 0.95, 1.0),
            halign='left',
            valign='top'
        )
        lbl_change.bind(size=lbl_change.setter('text_size'))
        root.add_widget(lbl_change)

        self.progress_bar = ProgressBarWidget(size_hint_y=None, height=dp(12))
        root.add_widget(self.progress_bar)

        self.lbl_status = Label(
            text="Ready to download and install.",
            font_size="13sp",
            color=(0.6, 0.6, 0.7, 1.0),
            size_hint_y=None,
            height=dp(24),
            halign='center'
        )
        root.add_widget(self.lbl_status)

        btn_box = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(52), spacing=dp(10))
        self.btn_install = Button(
            text="⬇️ INSTALL UPDATE",
            background_normal="",
            background_color=(0.15, 0.68, 0.38, 1.0),
            color=(1, 1, 1, 1),
            bold=True,
            font_size="15sp",
            always_release=True
        )
        self.btn_install.bind(on_release=self.start_update)
        btn_box.add_widget(self.btn_install)

        btn_close = Button(
            text="LATER",
            size_hint_x=0.35,
            background_normal="",
            background_color=(0.18, 0.18, 0.26, 1.0),
            color=(0.8, 0.8, 0.9, 1.0),
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_close.bind(on_release=lambda x: self.dismiss())
        btn_box.add_widget(btn_close)
        root.add_widget(btn_box)

        self.add_widget(root)

    def _update_bg(self, inst, val):
        self.bg_rect.pos = inst.pos
        self.bg_rect.size = inst.size
        self.border_rect.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(18))

    def start_update(self, *args):
        self.btn_install.disabled = True
        self.btn_install.text = "DOWNLOADING..."
        self.lbl_status.text = "Starting download..."
        self.updater.start_download_and_install(
            self.update_info,
            on_progress=self.on_download_progress,
            on_complete=self.on_download_complete
        )

    def on_download_progress(self, percent, downloaded, total):
        self.progress_bar.set_progress(percent / 100.0)
        mb_down = downloaded / (1024.0 * 1024.0)
        mb_tot = total / (1024.0 * 1024.0) if total > 0 else 0
        self.lbl_status.text = f"Downloading: {mb_down:.1f} MB / {mb_tot:.1f} MB ({int(percent)}%)"

    def on_download_complete(self, success, path, error):
        if success:
            self.updater.latest_update_info = None
            self.progress_bar.set_progress(1.0)
            self.lbl_status.text = "✅ Launching Package Installer..."
            self.btn_install.text = "LAUNCHING..."
            Clock.schedule_once(lambda dt: self.dismiss(), 1.5)
        else:
            self.lbl_status.text = f"❌ {error or 'Download failed'}"
            self.btn_install.disabled = False
            self.btn_install.text = "RETRY INSTALL"


class SettingsModal(ModalView):
    def __init__(self, updater, on_check_updates_cb, app_manager=None, **kwargs):
        super().__init__(size_hint=(0.94, 0.85), auto_dismiss=True, **kwargs)
        self.updater = updater
        self.on_check_updates_cb = on_check_updates_cb
        self.app_manager = app_manager

        outer = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(10))
        with outer.canvas.before:
            Color(0.09, 0.09, 0.13, 1.0)
            self.bg_rect = RoundedRectangle(size=outer.size, pos=outer.pos, radius=[dp(18)])
            Color(0.54, 0.36, 0.96, 0.8)
            self.border_rect = Line(rounded_rectangle=(outer.x, outer.y, outer.width, outer.height, dp(18)), width=1.5)
        outer.bind(size=self._update_bg, pos=self._update_bg)

        lbl_title = Label(text="⚙️ SETTINGS & CONFIGURATION", font_size="17sp", bold=True, color=(0.54, 0.36, 0.96, 1.0), size_hint_y=None, height=dp(30))
        outer.add_widget(lbl_title)

        scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        form = BoxLayout(orientation='vertical', spacing=dp(10), size_hint_y=None)
        form.bind(minimum_height=form.setter('height'))

        # 1. Catalog Source Toggle
        lbl_source = Label(text="Sub-App Catalog Source:", font_size="13sp", bold=True, color=(0.02, 0.71, 0.83, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_source.bind(size=lbl_source.setter('text_size'))
        form.add_widget(lbl_source)

        self.current_source = self.updater.get_catalog_source()
        self.btn_source = Button(
            text=f"🌐 SOURCE: {'GitHub (Remote)' if self.current_source == 'github' else 'Local Server (LAN)'}",
            background_normal="",
            background_color=(0.14, 0.28, 0.44, 1.0) if self.current_source == 'github' else (0.35, 0.20, 0.50, 1.0),
            color=(0.9, 0.95, 1.0, 1.0),
            bold=True,
            font_size="13sp",
            size_hint_y=None,
            height=dp(38),
            always_release=True
        )
        self.btn_source.bind(on_release=self.toggle_source)
        form.add_widget(self.btn_source)

        # 2. GitHub Settings
        lbl_gh = Label(text="GitHub Repository (owner/repo):", font_size="13sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_gh.bind(size=lbl_gh.setter('text_size'))
        form.add_widget(lbl_gh)

        self.txt_github_repo = TextInput(text=self.updater.get_github_repo(), multiline=False, font_size="14sp", size_hint_y=None, height=dp(40))
        form.add_widget(self.txt_github_repo)

        lbl_branch = Label(text="GitHub Branch:", font_size="13sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_branch.bind(size=lbl_branch.setter('text_size'))
        form.add_widget(lbl_branch)

        self.txt_github_branch = TextInput(text=self.updater.get_github_branch(), multiline=False, font_size="14sp", size_hint_y=None, height=dp(40))
        form.add_widget(self.txt_github_branch)

        lbl_token = Label(text="GitHub Token (PAT) (Optional - private apps & 5k req/hr):", font_size="13sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_token.bind(size=lbl_token.setter('text_size'))
        form.add_widget(lbl_token)

        self.txt_github_token = TextInput(
            text=self.updater.get_github_token(),
            password=True,
            multiline=False,
            font_size="14sp",
            hint_text="ghp_xxx or access token...",
            size_hint_y=None,
            height=dp(40)
        )
        form.add_widget(self.txt_github_token)

        # 3. LAN Server Settings
        lbl_host = Label(text="Local Server Address (IP:PORT):", font_size="13sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_host.bind(size=lbl_host.setter('text_size'))
        form.add_widget(lbl_host)

        self.txt_host = TextInput(text=self.updater.server_host, multiline=False, font_size="14sp", size_hint_y=None, height=dp(40))
        form.add_widget(self.txt_host)

        btn_discover = Button(
            text="📡 AUTO-DISCOVER DESKTOP (WI-FI / HOTSPOT)",
            background_normal="",
            background_color=(0.14, 0.20, 0.32, 1.0),
            color=(0.02, 0.71, 0.83, 1.0),
            bold=True,
            font_size="12sp",
            size_hint_y=None,
            height=dp(36),
            always_release=True
        )
        btn_discover.bind(on_release=self.run_autodiscover)
        form.add_widget(btn_discover)

        # 4. Gemini AI Key
        lbl_api = Label(text="Gemini API Key (for Live AI Generation):", font_size="13sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(20), halign='left')
        lbl_api.bind(size=lbl_api.setter('text_size'))
        form.add_widget(lbl_api)

        current_key = self.updater.get_api_key()
        self.txt_api_key = TextInput(
            text=current_key,
            password=True,
            multiline=False,
            font_size="14sp",
            hint_text="Paste AI Studio API Key here...",
            size_hint_y=None,
            height=dp(40)
        )
        form.add_widget(self.txt_api_key)

        scroll.add_widget(form)
        outer.add_widget(scroll)

        self.lbl_feedback = Label(text="Manage GitHub repo, token, LAN server, and AI keys.", font_size="12sp", color=(0.6, 0.6, 0.7, 1.0), size_hint_y=None, height=dp(20))
        outer.add_widget(self.lbl_feedback)

        # Bottom Button Row
        btn_row = BoxLayout(orientation='horizontal', spacing=dp(10), size_hint_y=None, height=dp(42))
        btn_check = Button(
            text="🔍 CHECK APK UPDATE",
            background_normal="",
            background_color=(0.02, 0.71, 0.83, 1.0),
            color=(0.05, 0.05, 0.08, 1.0),
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_check.bind(on_release=self.check_now)
        btn_row.add_widget(btn_check)

        btn_close = Button(
            text="💾 SAVE & CLOSE",
            background_normal="",
            background_color=(0.15, 0.68, 0.38, 1.0),
            color=(1, 1, 1, 1),
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_close.bind(on_release=self.save_and_close)
        btn_row.add_widget(btn_close)
        outer.add_widget(btn_row)

        self.add_widget(outer)

    def _update_bg(self, inst, val):
        self.bg_rect.pos = inst.pos
        self.bg_rect.size = inst.size
        self.border_rect.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(18))

    def toggle_source(self, *args):
        if self.current_source == "github":
            self.current_source = "server"
            self.btn_source.text = "📡 SOURCE: Local Server (LAN)"
            self.btn_source.background_color = (0.35, 0.20, 0.50, 1.0)
        else:
            self.current_source = "github"
            self.btn_source.text = "🌐 SOURCE: GitHub (Remote)"
            self.btn_source.background_color = (0.14, 0.28, 0.44, 1.0)

    def run_autodiscover(self, *args):
        self.lbl_feedback.text = "🔍 Searching Wi-Fi/Hotspot for Desktop Server..."
        self.lbl_feedback.color = (0.02, 0.71, 0.83, 1.0)
        try:
            from core.discovery import discover_server
            def _on_found(discovered):
                if discovered:
                    self.txt_host.text = discovered
                    self.updater.save_server_host(discovered)
                    self.lbl_feedback.text = f"✅ Auto-discovered Desktop at {discovered}!"
                    self.lbl_feedback.color = (0.15, 0.85, 0.4, 1.0)
                else:
                    self.lbl_feedback.text = "⚠️ Desktop not found. Ensure server.sh is running on PC."
                    self.lbl_feedback.color = (0.95, 0.75, 0.1, 1.0)
            discover_server(
                timeout=1.5,
                callback=_on_found,
                extra_hosts=[self.txt_host.text.strip(), self.updater.server_host],
            )
        except Exception as e:
            self.lbl_feedback.text = f"❌ Discovery error: {e}"
            self.lbl_feedback.color = (0.9, 0.3, 0.3, 1.0)

    def check_now(self, *args):
        new_host = self.txt_host.text.strip()
        new_key = self.txt_api_key.text.strip()
        new_repo = self.txt_github_repo.text.strip()
        new_branch = self.txt_github_branch.text.strip()
        new_token = self.txt_github_token.text.strip()
        self.updater.save_settings(
            server_host=new_host,
            gemini_api_key=new_key,
            github_repo=new_repo,
            github_branch=new_branch,
            github_token=new_token,
            catalog_source=self.current_source
        )
        if self.app_manager and hasattr(self.app_manager, 'forge'):
            self.app_manager.forge.gemini_api_key = new_key
        self.lbl_feedback.text = "Checking server..."
        self.updater.check_for_updates(self._on_check_cb)

    def _on_check_cb(self, has_update, data, error):
        if error:
            self.lbl_feedback.text = f"❌ Server unreachable: {error}"
        elif has_update:
            self.lbl_feedback.text = "🚀 New update found!"
            self.dismiss()
            if self.on_check_updates_cb:
                self.on_check_updates_cb(has_update, data, None)
        else:
            self.lbl_feedback.text = "✅ You have the latest version."

    def save_and_close(self, *args):
        new_host = self.txt_host.text.strip()
        new_key = self.txt_api_key.text.strip()
        new_repo = self.txt_github_repo.text.strip()
        new_branch = self.txt_github_branch.text.strip()
        new_token = self.txt_github_token.text.strip()
        self.updater.save_settings(
            server_host=new_host,
            gemini_api_key=new_key,
            github_repo=new_repo,
            github_branch=new_branch,
            github_token=new_token,
            catalog_source=self.current_source
        )
        if self.app_manager and hasattr(self.app_manager, 'forge'):
            self.app_manager.forge.gemini_api_key = new_key
        self.dismiss()


class CommunityHubModal(ModalView):
    def __init__(self, app_manager, **kwargs):
        super().__init__(size_hint=(0.95, 0.88), auto_dismiss=True, **kwargs)
        self.app_manager = app_manager
        self.raw_catalog = []
        self.active_category = "ALL"
        self.search_query = ""
        self.category_buttons = {}

        root = BoxLayout(orientation='vertical', padding=dp(14), spacing=dp(8))
        with root.canvas.before:
            Color(0.09, 0.09, 0.13, 1.0)
            self.bg_rect = RoundedRectangle(size=root.size, pos=root.pos, radius=[dp(18)])
            Color(0.02, 0.71, 0.83, 0.8)
            self.border_rect = Line(rounded_rectangle=(root.x, root.y, root.width, root.height, dp(18)), width=1.5)
        root.bind(size=self._update_bg, pos=self._update_bg)

        # 1. Header Row
        head = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(36), spacing=dp(8))
        lbl_title = Label(text="🌐 SUB-APP STORE", font_size="17sp", bold=True, color=(0.02, 0.71, 0.83, 1.0), halign='left')
        lbl_title.bind(size=lbl_title.setter('text_size'))
        head.add_widget(lbl_title)

        curr_src = self.app_manager.updater.get_catalog_source()
        self.btn_src_toggle = Button(
            text="🌐 GITHUB" if curr_src == "github" else "📡 LAN",
            size_hint_x=None,
            width=dp(92),
            background_normal="",
            background_color=(0.14, 0.28, 0.44, 1.0) if curr_src == "github" else (0.35, 0.20, 0.50, 1.0),
            color=(0.9, 0.95, 1.0, 1.0),
            bold=True,
            font_size="11sp",
            always_release=True
        )
        self.btn_src_toggle.bind(on_release=self.quick_toggle_source)
        head.add_widget(self.btn_src_toggle)

        btn_refresh = Button(text="🔄", size_hint_x=None, width=dp(40), background_normal="", background_color=(0.18, 0.18, 0.26, 1.0), always_release=True)
        btn_refresh.bind(on_release=lambda x: self.load_catalog())
        head.add_widget(btn_refresh)
        root.add_widget(head)

        # 2. Source Info & Token Status Bar
        self.lbl_source_info = Label(
            text="Fetching repository metadata...",
            font_size="11sp",
            color=(0.6, 0.65, 0.75, 1.0),
            size_hint_y=None,
            height=dp(18),
            halign='left'
        )
        self.lbl_source_info.bind(size=self.lbl_source_info.setter('text_size'))
        root.add_widget(self.lbl_source_info)

        # 3. Real-time Search Box
        self.txt_search = TextInput(
            hint_text="🔍 Search sub-apps, categories, authors...",
            multiline=False,
            font_size="13sp",
            size_hint_y=None,
            height=dp(38),
            background_color=(0.13, 0.13, 0.19, 1.0),
            foreground_color=(0.95, 0.95, 0.98, 1.0)
        )
        self.txt_search.bind(text=self.on_search_changed)
        root.add_widget(self.txt_search)

        # 4. Category Filter Chips (Horizontal ScrollView)
        chip_scroll = ScrollView(do_scroll_x=True, do_scroll_y=False, size_hint_y=None, height=dp(32))
        chips_box = BoxLayout(orientation='horizontal', spacing=dp(6), size_hint_x=None)
        chips_box.bind(minimum_width=chips_box.setter('width'))
        categories = ["ALL", "TOOLS", "FIELD", "AGENTS", "EXPERIMENTS", "INSTALLED"]
        for cat in categories:
            btn_cat = Button(
                text=cat,
                size_hint_x=None,
                width=dp(70 if cat != "EXPERIMENTS" else 96),
                background_normal="",
                background_color=ColorSystem.PRIMARY if cat == "ALL" else (0.16, 0.16, 0.22, 1.0),
                color=ColorSystem.BG_DARK if cat == "ALL" else (0.8, 0.8, 0.9, 1.0),
                font_size="11sp",
                bold=True,
                always_release=True
            )
            btn_cat.bind(on_release=lambda inst, c=cat: self.set_category(c))
            self.category_buttons[cat] = btn_cat
            chips_box.add_widget(btn_cat)
        chip_scroll.add_widget(chips_box)
        root.add_widget(chip_scroll)

        # 5. Scroll View with Sub-App Cards
        self.scroll = ScrollView(do_scroll_x=False, do_scroll_y=True)
        self.cat_grid = GridLayout(cols=1, spacing=dp(10), size_hint_y=None)
        self.cat_grid.bind(minimum_height=self.cat_grid.setter('height'))
        self.scroll.add_widget(self.cat_grid)
        root.add_widget(self.scroll)

        # 6. Status and Close Footer
        self.lbl_status = Label(text="Loading sub-apps...", font_size="12sp", color=(0.7, 0.7, 0.8, 1.0), size_hint_y=None, height=dp(22))
        root.add_widget(self.lbl_status)

        btn_close = Button(
            text="CLOSE STORE",
            background_normal="",
            background_color=(0.18, 0.18, 0.26, 1.0),
            color=(0.85, 0.85, 0.95, 1.0),
            bold=True,
            font_size="13sp",
            size_hint_y=None,
            height=dp(40),
            always_release=True
        )
        btn_close.bind(on_release=lambda x: self.dismiss())
        root.add_widget(btn_close)

        self.add_widget(root)
        Clock.schedule_once(lambda dt: self.load_catalog(), 0.1)

    def _update_bg(self, inst, val):
        self.bg_rect.pos = inst.pos
        self.bg_rect.size = inst.size
        self.border_rect.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(18))

    def quick_toggle_source(self, *args):
        curr = self.app_manager.updater.get_catalog_source()
        new_src = "server" if curr == "github" else "github"
        self.app_manager.updater.save_settings(catalog_source=new_src)
        self.btn_src_toggle.text = "🌐 GITHUB" if new_src == "github" else "📡 LAN"
        self.btn_src_toggle.background_color = (0.14, 0.28, 0.44, 1.0) if new_src == "github" else (0.35, 0.20, 0.50, 1.0)
        self.load_catalog()

    def set_category(self, cat):
        self.active_category = cat
        for c, btn in self.category_buttons.items():
            if c == cat:
                btn.background_color = ColorSystem.PRIMARY
                btn.color = ColorSystem.BG_DARK
            else:
                btn.background_color = (0.16, 0.16, 0.22, 1.0)
                btn.color = (0.8, 0.8, 0.9, 1.0)
        self.render_cards()

    def on_search_changed(self, inst, val):
        self.search_query = val.strip().lower()
        self.render_cards()

    def load_catalog(self):
        curr = self.app_manager.updater.get_catalog_source()
        if curr == "github":
            repo = self.app_manager.updater.get_github_repo()
            branch = self.app_manager.updater.get_github_branch()
            token = self.app_manager.updater.get_github_token()
            token_status = "🔑 Token Active (5k req/hr + Private)" if token else "🔓 Public (60 req/hr)"
            self.lbl_source_info.text = f"🌐 GitHub: {repo} ({branch}) • {token_status}"
            self.lbl_status.text = f"Fetching sub-apps from GitHub ({repo})..."
        else:
            host = self.app_manager.updater.server_host
            self.lbl_source_info.text = f"📡 Local Workstation LAN: http://{host}"
            self.lbl_status.text = f"Fetching sub-apps from LAN server ({host})..."

        self.cat_grid.clear_widgets()
        self.app_manager.module_mgr.fetch_catalog(self.app_manager.updater, self.on_catalog_loaded)

    def on_catalog_loaded(self, success, catalog, error):
        if not success:
            self.lbl_status.text = f"❌ Error: {error or 'Could not connect to sub-app repository'}"
            return
        self.raw_catalog = catalog or []
        self.lbl_status.text = f"Found {len(self.raw_catalog)} sub-apps available."
        self.render_cards()

    def get_local_info(self, item):
        """Returns (is_installed, local_version, descriptor)."""
        mod_id = item.get("id", "")
        dir_name = item.get("dir_name", mod_id)

        # Check in launcher_screen all_descriptors
        if hasattr(self.app_manager, 'launcher_screen') and self.app_manager.launcher_screen:
            desc = self.app_manager.launcher_screen.get_descriptor(mod_id) or self.app_manager.launcher_screen.get_descriptor(dir_name)
            if desc:
                return True, getattr(desc, 'version', '1.0.0'), desc

        # Check directly on disk
        target_dir = os.path.join(self.app_manager.module_mgr.modules_dir, dir_name)
        if os.path.isdir(target_dir):
            m_path = os.path.join(target_dir, "manifest.json")
            if os.path.exists(m_path):
                try:
                    with open(m_path, "r", encoding="utf-8") as f:
                        d = json.load(f)
                        return True, d.get("version", "1.0.0"), None
                except Exception:
                    pass
            return True, "1.0.0", None

        return False, None, None

    def render_cards(self):
        self.cat_grid.clear_widgets()
        filtered = []

        for item in self.raw_catalog:
            mod_id = item.get("id", "")
            name = item.get("name", mod_id)
            desc_text = item.get("description", "")
            cat = item.get("category", "Tools")
            author = item.get("author", "community")

            is_inst, local_ver, desc_obj = self.get_local_info(item)

            # Category filter
            if self.active_category == "INSTALLED":
                if not is_inst:
                    continue
            elif self.active_category != "ALL" and cat.upper() != self.active_category:
                continue

            # Search filter
            if self.search_query:
                combined = f"{mod_id} {name} {desc_text} {cat} {author}".lower()
                if self.search_query not in combined:
                    continue

            filtered.append((item, is_inst, local_ver, desc_obj))

        if not filtered:
            lbl_empty = Label(
                text="No sub-apps match your search or filter.",
                font_size="13sp",
                color=(0.5, 0.5, 0.6, 1.0),
                size_hint_y=None,
                height=dp(60)
            )
            self.cat_grid.add_widget(lbl_empty)
            return

        for item, is_inst, local_ver, desc_obj in filtered:
            mod_id = item.get("id", "")
            name = item.get("name", mod_id)
            desc_text = item.get("description", "OpenHub sub-app")
            author = item.get("author", "community")
            cat = item.get("category", "Tools")
            remote_ver = item.get("version", "1.0.0")

            # Determine install/update state
            has_update = False
            if is_inst and local_ver:
                if str(remote_ver).strip() != str(local_ver).strip():
                    has_update = True

            card = BoxLayout(orientation='vertical', size_hint_y=None, height=dp(112), padding=dp(10), spacing=dp(5))
            with card.canvas.before:
                Color(0.12, 0.12, 0.18, 1.0)
                bg = RoundedRectangle(size=card.size, pos=card.pos, radius=[dp(10)])
                bdr_color = (0.02, 0.71, 0.83, 0.6) if is_inst else (0.2, 0.2, 0.28, 0.6)
                Color(*bdr_color)
                bdr = Line(rounded_rectangle=(card.x, card.y, card.width, card.height, dp(10)), width=1.0)
            card.bind(size=lambda inst, val, b=bg, d=bdr: setattr(b, 'pos', inst.pos) or setattr(b, 'size', inst.size) or setattr(d, 'rounded_rectangle', (inst.x, inst.y, inst.width, inst.height, dp(10))))

            # Header row
            h_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(22), spacing=dp(6))
            h_row.add_widget(Label(text=f"📦 {name}", font_size="14sp", bold=True, color=(0.95, 0.95, 0.97, 1.0), halign='left'))
            
            tag_text = f"v{remote_ver} • [{cat}]"
            h_row.add_widget(Label(text=tag_text, font_size="11sp", color=(0.02, 0.71, 0.83, 1.0), size_hint_x=None, width=dp(110), halign='right'))
            card.add_widget(h_row)

            # Author and short description
            lbl_desc = Label(
                text=f"by {author} — {desc_text}",
                font_size="11sp",
                color=(0.65, 0.65, 0.75, 1.0),
                size_hint_y=None,
                height=dp(18),
                halign='left',
                shorten=True,
                shorten_from='right'
            )
            lbl_desc.bind(size=lbl_desc.setter('text_size'))
            card.add_widget(lbl_desc)

            # Action Buttons Row
            act_row = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(34), spacing=dp(8))
            
            if not is_inst:
                btn_install = Button(
                    text="⬇️ INSTALL SUB-APP",
                    background_normal="",
                    background_color=(0.15, 0.68, 0.38, 1.0),
                    color=(1, 1, 1, 1),
                    bold=True,
                    font_size="12sp",
                    always_release=True
                )
                btn_install.bind(on_release=lambda inst, it=item: self.install_tool(it))
                act_row.add_widget(btn_install)
            elif has_update:
                btn_update = Button(
                    text=f"🔄 UPDATE (v{local_ver} ➔ v{remote_ver})",
                    background_normal="",
                    background_color=(0.85, 0.55, 0.10, 1.0),
                    color=(1, 1, 1, 1),
                    bold=True,
                    font_size="12sp",
                    always_release=True
                )
                btn_update.bind(on_release=lambda inst, it=item: self.install_tool(it))
                act_row.add_widget(btn_update)

                btn_uninstall = Button(
                    text="🗑 REMOVE",
                    size_hint_x=None,
                    width=dp(85),
                    background_normal="",
                    background_color=(0.45, 0.15, 0.15, 1.0),
                    color=(0.95, 0.8, 0.8, 1.0),
                    bold=True,
                    font_size="11sp",
                    always_release=True
                )
                btn_uninstall.bind(on_release=lambda inst, it=item: self.uninstall_tool(it))
                act_row.add_widget(btn_uninstall)
            else:
                btn_launch = Button(
                    text="▶ LAUNCH",
                    background_normal="",
                    background_color=(0.02, 0.71, 0.83, 1.0),
                    color=(0.05, 0.05, 0.08, 1.0),
                    bold=True,
                    font_size="12sp",
                    always_release=True
                )
                btn_launch.bind(on_release=lambda inst, it=item, d=desc_obj: self.launch_tool(it, d))
                act_row.add_widget(btn_launch)

                btn_uninstall = Button(
                    text="🗑 REMOVE",
                    size_hint_x=None,
                    width=dp(85),
                    background_normal="",
                    background_color=(0.40, 0.15, 0.18, 1.0),
                    color=(0.95, 0.8, 0.8, 1.0),
                    bold=True,
                    font_size="11sp",
                    always_release=True
                )
                btn_uninstall.bind(on_release=lambda inst, it=item: self.uninstall_tool(it))
                act_row.add_widget(btn_uninstall)

            card.add_widget(act_row)
            self.cat_grid.add_widget(card)

    def install_tool(self, item):
        name = item.get("name", item.get("id"))
        src = self.app_manager.updater.get_catalog_source()
        src_label = "GitHub" if src == "github" else "LAN Server"
        self.lbl_status.text = f"⏳ Downloading '{name}' from {src_label}..."
        self.app_manager.module_mgr.install_module(
            item,
            self.app_manager.updater,
            lambda s, mid, err: self.on_installed(s, name, err)
        )

    def on_installed(self, success, name, error):
        if success:
            self.lbl_status.text = f"✅ Installed '{name}'! Added to Toolbox."
            self.app_manager.refresh_modules()
            if hasattr(self.app_manager, 'hardware') and self.app_manager.hardware:
                self.app_manager.hardware.vibrate(40)
            self.render_cards()
        else:
            self.lbl_status.text = f"❌ Install error: {error}"

    def uninstall_tool(self, item):
        name = item.get("name", item.get("id"))
        dir_name = item.get("dir_name") or item.get("id")
        success = self.app_manager.module_mgr.uninstall_module(dir_name)
        if success:
            self.lbl_status.text = f"🗑 Uninstalled '{name}'."
            self.app_manager.refresh_modules()
            if hasattr(self.app_manager, 'hardware') and self.app_manager.hardware:
                self.app_manager.hardware.vibrate(25)
            self.render_cards()
        else:
            self.lbl_status.text = f"❌ Could not remove '{name}'."

    def launch_tool(self, item, desc=None):
        self.dismiss()
        if not desc and hasattr(self.app_manager, 'launcher_screen') and self.app_manager.launcher_screen:
            desc = self.app_manager.launcher_screen.get_descriptor(item.get("id")) or self.app_manager.launcher_screen.get_descriptor(item.get("dir_name"))
        if desc:
            self.app_manager.launch_module(desc)


class AppContextModal(ModalView):
    """
    Android-style long-press context options for an app icon.
    """
    def __init__(self, descriptor, is_pinned, launcher_screen, **kwargs):
        super().__init__(size_hint=(0.88, None), auto_dismiss=True, **kwargs)
        self.descriptor = descriptor
        self.is_pinned = is_pinned
        self.launcher_screen = launcher_screen

        meta = ColorSystem.get_icon_meta(descriptor.id, descriptor.category, descriptor.is_scratch)
        
        num_buttons = 6 + (1 if descriptor.is_scratch else 0)
        self.height = dp(80 + num_buttons * 48)

        root = BoxLayout(orientation='vertical', padding=dp(16), spacing=dp(8))
        with root.canvas.before:
            Color(0.10, 0.10, 0.15, 1.0)
            self.bg_rect = RoundedRectangle(size=root.size, pos=root.pos, radius=[dp(18)])
            Color(*meta["border"])
            self.border_rect = Line(rounded_rectangle=(root.x, root.y, root.width, root.height, dp(18)), width=1.5)
        root.bind(size=self._update_bg, pos=self._update_bg)

        # Header with Badge & Name
        head = BoxLayout(orientation='horizontal', size_hint_y=None, height=dp(46), spacing=dp(10))
        
        badge_box = Widget(size_hint=(None, None), size=(dp(42), dp(42)))
        with badge_box.canvas:
            Color(*meta["bg"])
            RoundedRectangle(pos=badge_box.pos, size=badge_box.size, radius=[dp(12)])
            Color(*meta["border"])
            Line(rounded_rectangle=(badge_box.x, badge_box.y, badge_box.width, badge_box.height, dp(12)), width=1.2)
        badge_box.bind(pos=lambda inst, v: badge_box.canvas.ask_update())
        
        lbl_badge = Label(text=meta["badge"], font_size="14sp", bold=True, color=meta["accent"], center_x=badge_box.center_x, center_y=badge_box.center_y)
        badge_box.add_widget(lbl_badge)
        head.add_widget(badge_box)

        v_head = BoxLayout(orientation='vertical')
        lbl_name = Label(text=descriptor.name, font_size="16sp", bold=True, color=ColorSystem.TEXT_PRIMARY, halign='left')
        lbl_name.bind(size=lbl_name.setter('text_size'))
        v_head.add_widget(lbl_name)

        lbl_cat = Label(text=f"{descriptor.category.upper()} • {'Draft' if descriptor.is_scratch else 'Permanent'}", font_size="11sp", color=ColorSystem.TEXT_MUTED, halign='left')
        lbl_cat.bind(size=lbl_cat.setter('text_size'))
        v_head.add_widget(lbl_cat)
        head.add_widget(v_head)
        root.add_widget(head)

        # Action: Launch
        btn_run = Button(
            text="> Launch Tool",
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=ColorSystem.SUCCESS,
            color=(1, 1, 1, 1),
            bold=True,
            font_size="14sp",
            always_release=True
        )
        btn_run.bind(on_release=self._action_run)
        root.add_widget(btn_run)

        # Action: Expand as Flippable Widget Card
        btn_expand = Button(
            text="<> Expand Widget Card (Flip/Nodes)",
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=(0.16, 0.22, 0.36, 1.0),
            color=ColorSystem.PRIMARY,
            bold=True,
            font_size="13sp",
            always_release=True,
        )
        btn_expand.bind(on_release=self._action_expand_card)
        root.add_widget(btn_expand)

        # Action: Pin / Unpin from Home
        pin_text = "[-] Remove from Home Screen" if is_pinned else "[+] Pin to Home Screen"
        pin_color = (0.35, 0.15, 0.15, 1.0) if is_pinned else ColorSystem.PRIMARY
        btn_pin = Button(
            text=pin_text,
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=pin_color,
            color=(1, 1, 1, 1) if is_pinned else ColorSystem.BG_DARK,
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_pin.bind(on_release=self._action_toggle_pin)
        root.add_widget(btn_pin)

        # Action: Edit Code in Forge
        btn_edit = Button(
            text="[E] Edit Code in Forge",
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_edit.bind(on_release=self._action_edit)
        root.add_widget(btn_edit)

        # Action: Fork
        btn_fork = Button(
            text="[+] Fork to Scratchpad",
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=ColorSystem.SURFACE_HOVER,
            color=ColorSystem.TEXT_PRIMARY,
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_fork.bind(on_release=self._action_fork)
        root.add_widget(btn_fork)

        # Action: Fork into Visual Drag-Drop Builder
        btn_builder_fork = Button(
            text="[#] Fork in Drag-Drop Builder",
            size_hint_y=None,
            height=dp(40),
            background_normal="",
            background_color=(0.14, 0.20, 0.32, 1.0),
            color=ColorSystem.PRIMARY,
            bold=True,
            font_size="13sp",
            always_release=True
        )
        btn_builder_fork.bind(on_release=self._action_fork_to_builder)
        root.add_widget(btn_builder_fork)

        # Action: Promote (if scratch)
        if descriptor.is_scratch:
            btn_promote = Button(
                text="[*] Save to Toolbox",
                size_hint_y=None,
                height=dp(40),
                background_normal="",
                background_color=ColorSystem.SECONDARY,
                color=(1, 1, 1, 1),
                bold=True,
                font_size="13sp",
                always_release=True
            )
            btn_promote.bind(on_release=self._action_promote)
            root.add_widget(btn_promote)

        self.add_widget(root)

    def _update_bg(self, inst, val):
        self.bg_rect.pos = inst.pos
        self.bg_rect.size = inst.size
        self.border_rect.rounded_rectangle = (inst.x, inst.y, inst.width, inst.height, dp(18))

    def _action_run(self, *a):
        self.dismiss()
        self.launcher_screen.app_manager.launch_module(self.descriptor)

    def _action_expand_card(self, *a):
        self.dismiss()
        self.launcher_screen.expand_widget_card(self.descriptor)

    def _action_toggle_pin(self, *a):
        self.dismiss()
        if self.is_pinned:
            self.launcher_screen.layout_mgr.unpin_app(self.descriptor.id)
            self.launcher_screen.show_toast(f"Removed '{self.descriptor.name}' from Home")
        else:
            self.launcher_screen.layout_mgr.pin_app(self.descriptor.id)
            self.launcher_screen.show_toast(f"Pinned '{self.descriptor.name}' to Home")
        self.launcher_screen.rebuild_home_grid()

    def _action_edit(self, *a):
        self.dismiss()
        self.launcher_screen.edit_module(self.descriptor)

    def _action_fork(self, *a):
        self.dismiss()
        self.launcher_screen.fork_module(self.descriptor)

    def _action_fork_to_builder(self, *a):
        self.dismiss()
        self.launcher_screen.fork_to_builder(self.descriptor)

    def _action_promote(self, *a):
        self.dismiss()
        self.launcher_screen.prompt_save_scratch(self.descriptor)


