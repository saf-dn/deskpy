import os
import sys
import json
import time
import httpx
import threading
import webview
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, str(Path(__file__).parent))

from core.executor import execute_code
from core.context_collector import build_context_payload

BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
SESSION_FILE = Path.home() / ".desk_agent" / "session.json"

# --- Session Manager ---
class SessionManager:
    def __init__(self):
        self.token = ""
        self.plan = "free"
        self.quota = 0
        self._load()

    def _load(self):
        if SESSION_FILE.exists():
            try:
                data = json.loads(SESSION_FILE.read_text())
                self.token = data.get("token", "")
                self.plan  = data.get("plan", "free")
                self.quota = data.get("quota", 0)
            except Exception:
                pass
session = SessionManager()

# --- API Bridge (Python to JS) ---
class Api:
    def __init__(self):
        self.window = None

    def set_window(self, window):
        self.window = window

    def on_expand_toggled(self, is_expanded):
        # Saat UI melebar, kita juga harus melebarkan ukuran bounding box OS Window
        # agar tidak terpotong.
        if is_expanded:
            self.window.resize(600, 150)
        else:
            # Saat mengecil, kembalikan ke ukuran pill
            # Beri jeda sedikit agar animasi CSS selesai sebelum window OS dipotong
            threading.Timer(0.5, lambda: self.window.resize(80, 80)).start()

    def submit_prompt(self, text):
        print(f"[Jarvis] Menerima perintah: {text}")
        threading.Thread(target=self._process_command, args=(text,), daemon=True).start()

    def _process_command(self, text):
        context = build_context_payload()
        context["source"] = "text"
        try:
            r = httpx.post(
                f"{BACKEND_URL}/api/action",
                json={"command": text, "context_payload": context, "device_id": "webview_device"},
                headers={"Authorization": f"Bearer {session.token}"} if session.token else {},
                timeout=60,
            )
            if r.status_code == 200:
                data = r.json()
                code = data.get("code", "")
                if code:
                    print("[Jarvis] Mengeksekusi kode...")
                    execute_code(code)
            else:
                print(f"[Jarvis] Error dari server: {r.text}")
        except Exception as e:
            print(f"[Jarvis] Gagal koneksi: {e}")

    def toggle_voice(self):
        print("[Jarvis] Fitur voice ditekan.")

    def toggle_log(self):
        print("[Jarvis] Buka Log ditekan.")

    def open_settings(self):
        print("[Jarvis] Buka Settings ditekan.")

    def hide_window(self):
        self.window.hide()

    def request_theme_update(self):
        # Minta UI update tema sesuai session
        is_premium = (session.plan == "premium")
        self.window.evaluate_js(f"setTheme({'true' if is_premium else 'false'}, {session.quota})")

def start_webview():
    api = Api()
    
    # Path ke file HTML
    html_path = os.path.join(os.path.dirname(__file__), 'ui', 'index.html')
    
    # Buat window transparan tanpa border
    window = webview.create_window(
        'Jarvis AI Web', 
        html_path, 
        js_api=api,
        width=80,      # Ukuran awal saat tertutup (Pill kecil)
        height=80, 
        transparent=True, # Aktifkan transparansi OS
        frameless=True,   # Hilangkan Title Bar OS
        easy_drag=False,  # Kita pakai app-region: drag di CSS
        on_top=True
    )
    api.set_window(window)

    # Injeksi tema saat window berhasil dimuat
    def on_loaded():
        api.request_theme_update()
    
    window.events.loaded += on_loaded
    
    print("[INFO] Memulai Jarvis UI Modern (HTML/CSS)...")
    webview.start(gui='cef' if sys.platform != 'win32' else 'edgechromium')

if __name__ == '__main__':
    start_webview()
