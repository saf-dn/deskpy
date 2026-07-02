"""
main.py — AI Desktop Agent (Full Pipeline)
GUI: Floating Bar + Settings + Toast + Safety Popup
Pipeline: Hotkey → Context → Backend API → Executor
"""

import os
import sys
import json
import time
import httpx
import threading
import tkinter as tk
import customtkinter as ctk
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# Pastikan root project ada di sys.path
sys.path.insert(0, str(Path(__file__).parent))

from core.executor import execute_code, requires_confirmation, validate_code
from core.context_collector import build_context_payload

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

# ── Konfigurasi ───────────────────────────────────────────────
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000")
SESSION_FILE = Path.home() / ".desk_agent" / "session.json"
SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)

# Coba import keyboard (global hotkey)
try:
    import keyboard as kb
    KEYBOARD_AVAILABLE = True
except ImportError:
    KEYBOARD_AVAILABLE = False

# Coba import voice recorder
try:
    from core.voice_recorder import VoiceRecorder, transcribe_audio
    VOICE_AVAILABLE = True
except ImportError:
    VOICE_AVAILABLE = False

try:
    import speech_recognition as sr
    import pyttsx3
    WAKE_WORD_AVAILABLE = True
except ImportError:
    WAKE_WORD_AVAILABLE = False
    
import threading
import sounddevice as sd
from scipy.io.wavfile import write
import io
import numpy as np
import queue

# --- TTS Worker untuk Output Suara (Async) ---
speak_queue = queue.Queue()

def tts_worker():
    if not WAKE_WORD_AVAILABLE:
        return
    try:
        engine = pyttsx3.init()
        engine.setProperty('rate', 160)
    except Exception:
        return
    while True:
        text = speak_queue.get()
        if text is None:
            break
        try:
            engine.say(text)
            engine.runAndWait()
        except Exception:
            pass

threading.Thread(target=tts_worker, daemon=True).start()

def speak_async(text: str):
    """Membacakan teks secara asynchronous tanpa memblokir aplikasi."""
    if text and text.strip():
        speak_queue.put(text.strip())


def speak_english(text: str):
    """
    Terjemahkan teks ke bahasa Inggris lalu baca via TTS.
    Untuk output dinamis dari AI yang mungkin berbahasa Indonesia.
    """
    def _translate_and_speak():
        try:
            r = httpx.post(
                f"{BACKEND_URL}/api/translate",
                json={"text": text},
                timeout=5,
            )
            if r.status_code == 200:
                speak_async(r.json().get("text", text))
            else:
                speak_async(text)
        except Exception:
            speak_async(text)
    threading.Thread(target=_translate_and_speak, daemon=True).start()


class WakeWordDetector:
    def __init__(self, callback_on_wake):
        self.callback = callback_on_wake
        self.is_running = False
        self.thread = None
        if WAKE_WORD_AVAILABLE:
            self.recognizer = sr.Recognizer()

    def listen_loop(self):
        fs = 16000
        duration = 2.5 # Dengarkan tiap 2.5 detik
        
        while self.is_running:
            try:
                # Rekam menggunakan sounddevice (sudah terinstall & aman)
                myrecording = sd.rec(int(duration * fs), samplerate=fs, channels=1, dtype='int16')
                sd.wait()
                
                if not self.is_running:
                    break
                    
                # Ubah ke format WAV di memori
                wav_io = io.BytesIO()
                write(wav_io, fs, myrecording)
                wav_io.seek(0)
                
                # Masukkan ke SpeechRecognition
                with sr.AudioFile(wav_io) as source:
                    audio_data = self.recognizer.record(source)
                    
                text = self.recognizer.recognize_google(audio_data, language="id-ID").lower()
                
                WAKE_WORDS = ["test", "tes", "teks", "tas", "cek", "halo", "jarvis",
                              "turn on", "turbo", "ton"]
                if any(w in text for w in WAKE_WORDS):
                    self.is_running = False
                    sd.stop()
                    # Panggil callback (mulai rekaman) langsung
                    self.callback()
                    # Minta AI buat sapaan dinamis lalu ucapkan (di thread terpisah)
                    def _dynamic_greet(phrase=text):
                        try:
                            import httpx
                            r = httpx.post(
                                f"{BACKEND_URL}/api/greet",
                                json={"phrase": phrase},
                                timeout=5,
                            )
                            if r.status_code == 200:
                                greeting = r.json().get("greeting", "Yes sir!")
                                speak_async(greeting)
                            else:
                                speak_async("Yes sir, siap melayani.")
                        except Exception:
                            speak_async("Yes sir!")
                    threading.Thread(target=_dynamic_greet, daemon=True).start()
                    break
            except sr.UnknownValueError:
                continue
            except Exception as e:
                # Abaikan error minor jaringan/suara kosong
                pass

    def start(self):
        if not self.is_running and WAKE_WORD_AVAILABLE:
            self.is_running = True
            self.thread = threading.Thread(target=self.listen_loop, daemon=True)
            self.thread.start()
            
    def stop(self):
        self.is_running = False

# ─────────────────────────────────────────────────────────────
# GLOBAL STATE (ACTIVITY LOGS)
# ─────────────────────────────────────────────────────────────
activity_history = []
from datetime import datetime

def log_activity(msg: str):
    """Mencatat aktivitas untuk ditampilkan di tab Aktivitas"""
    timestamp = datetime.now().strftime("%H:%M:%S")
    activity_history.append(f"[{timestamp}] {msg}")
    if len(activity_history) > 100:
        activity_history.pop(0)


# ══════════════════════════════════════════════════════════════
# SESSION MANAGER
# ══════════════════════════════════════════════════════════════
class SessionManager:
    def __init__(self):
        self.token: str = ""
        self.email: str = ""
        self.plan: str = "free"
        self.quota: int = 0
        self.device_id: str = self._get_device_id()
        self._load()

    def _get_device_id(self) -> str:
        try:
            from core.context_collector import get_hardware_fingerprint
            return get_hardware_fingerprint()
        except Exception:
            return "unknown_device"

    def _load(self):
        if SESSION_FILE.exists():
            try:
                data = json.loads(SESSION_FILE.read_text())
                self.token = data.get("token", "")
                self.email = data.get("email", "")
                self.plan  = data.get("plan", "free")
                self.quota = data.get("quota", 0)
            except Exception:
                pass

    def save(self):
        SESSION_FILE.write_text(json.dumps({
            "token": self.token, "email": self.email,
            "plan": self.plan, "quota": self.quota,
        }))

    def logout(self):
        self.token = self.email = ""
        self.plan = "free"
        self.quota = 0
        SESSION_FILE.unlink(missing_ok=True)

    @property
    def is_logged_in(self) -> bool:
        return bool(self.token)

    @property
    def is_premium(self) -> bool:
        return self.plan == "premium"

    def auth_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}


session = SessionManager()


# ══════════════════════════════════════════════════════════════
# API CLIENT (komunikasi ke FastAPI backend)
# ══════════════════════════════════════════════════════════════
class AgentAPIClient:
    def __init__(self, base_url: str):
        self.base_url = base_url

    def login(self, email: str, password: str, device_id: str) -> tuple[bool, str]:
        try:
            r = httpx.post(
                f"{self.base_url}/api/auth/login",
                json={"email": email, "password": password, "device_id": device_id},
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                session.token = data["access_token"]
                session.email = email
                session.plan  = data["plan"]
                session.quota = data["quota_remaining"]
                session.save()
                return True, f"Login berhasil! Paket: {data['plan'].upper()}"
            return False, r.json().get("detail", "Login gagal.")
        except httpx.ConnectError:
            return False, "Tidak dapat terhubung ke server. Jalankan backend terlebih dahulu."
        except Exception as e:
            return False, f"Terjadi kesalahan: {e}"

    def register(self, email: str, password: str, confirm_password: str) -> tuple[bool, str]:
        """Daftarkan akun baru. Otomatis login jika berhasil."""
        try:
            r = httpx.post(
                f"{self.base_url}/api/auth/register",
                json={
                    "email": email,
                    "password": password,
                    "confirm_password": confirm_password,
                    "device_id": session.device_id,
                },
                timeout=10,
            )
            if r.status_code == 200:
                data = r.json()
                session.token = data["access_token"]
                session.email = email
                session.plan  = data["plan"]
                session.quota = data["quota_remaining"]
                session.save()
                return True, "Akun berhasil dibuat! Selamat datang 🎉"
            return False, r.json().get("detail", "Registrasi gagal.")
        except httpx.ConnectError:
            return False, "Tidak dapat terhubung ke server. Jalankan backend terlebih dahulu."
        except Exception as e:
            return False, f"Terjadi kesalahan: {e}"

    def send_action(self, command: str, context: dict) -> dict:
        """Kirim perintah ke backend, dapat kode Python balasan."""
        if not session.is_logged_in:
            return {"success": False, "error": "Anda belum login. Buka Settings untuk login.", "code": ""}
        try:
            context["source"] = "text"
            r = httpx.post(
                f"{self.base_url}/api/action",
                json={"command": command, "context_payload": context, "device_id": session.device_id},
                headers=session.auth_headers(),
                timeout=90,
            )
            if r.status_code == 200:
                data = r.json()
                session.quota = data.get("quota_remaining", session.quota)
                session.save()
                return data
            return {"success": False, "error": r.json().get("detail", "Server error."), "code": ""}
        except httpx.ConnectError:
            return {"success": False, "error": "Server tidak aktif. Jalankan: uvicorn backend.server:app", "code": ""}
        except Exception as e:
            return {"success": False, "error": f"Koneksi gagal: {e}", "code": ""}

    def send_voice(self, wav_bytes: bytes) -> tuple[bool, str]:
        """Kirim audio ke endpoint transkripsi backend."""
        if not session.is_premium:
            return False, "Voice Command hanya untuk pengguna Premium."
        try:
            r = httpx.post(
                f"{self.base_url}/api/voice/transcribe",
                headers=session.auth_headers(),
                files={"audio": ("audio.wav", wav_bytes, "audio/wav")},
                timeout=30,
            )
            if r.status_code == 200:
                return True, r.json().get("text", "")
            return False, r.json().get("detail", "Transkripsi gagal.")
        except Exception as e:
            return False, f"Gagal mengirim audio: {e}"

    def get_quota(self) -> dict:
        try:
            r = httpx.get(
                f"{self.base_url}/api/quota",
                headers=session.auth_headers(), timeout=5,
            )
            return r.json() if r.status_code == 200 else {}
        except Exception:
            return {}


api = AgentAPIClient(BACKEND_URL)


# ══════════════════════════════════════════════════════════════
# UI: SAFETY POP-UP
# ══════════════════════════════════════════════════════════════
class SafetyPopup(ctk.CTkToplevel):
    def __init__(self, parent, message: str, callback):
        super().__init__(parent)
        self.title("⚠️ Konfirmasi Keamanan")
        self.geometry("460x280")
        self.attributes("-topmost", True)
        self.resizable(False, False)
        self.callback = callback
        self.grab_set()

        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"460x280+{sw//2 - 230}+{sh//2 - 140}")

        ctk.CTkLabel(self, text="🔐  Konfirmasi Diperlukan", font=("Inter", 15, "bold")).pack(pady=(18, 4))
        ctk.CTkLabel(self, text=message, wraplength=380, font=("Inter", 13),
                     text_color="#d4d4d8").pack(padx=20, pady=6)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(pady=14)
        ctk.CTkButton(btn_frame, text="✅  Ya, Izinkan", fg_color="#16a34a",
                      hover_color="#15803d", width=130, command=lambda: self._done(True)).pack(side="left", padx=8)
        ctk.CTkButton(btn_frame, text="✖  Batalkan", fg_color="#dc2626",
                      hover_color="#b91c1c", width=130, command=lambda: self._done(False)).pack(side="right", padx=8)

    def _done(self, result: bool):
        self.callback(result)
        self.destroy()



# ══════════════════════════════════════════════════════════════
# UI: LOG WINDOW (Floating Activity Log)
# ══════════════════════════════════════════════════════════════
class LogWindow(ctk.CTkToplevel):
    def __init__(self, master):
        super().__init__(master)
        # Borderless window (menghilangkan title bar OS)
        self.overrideredirect(True)
        self.geometry("280x340+20+20")
        
        # Selalu di atas dan transparan ala terminal
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.75)
        
        # Background sangat gelap
        self.configure(fg_color="#050505")

        # Textbox ala terminal
        self.textbox = ctk.CTkTextbox(
            self, font=("Consolas", 11), wrap="word",
            fg_color="#050505", text_color="#4ade80", # Terminal green
            border_width=1, border_color="#1f2937", corner_radius=6
        )
        self.textbox.pack(padx=2, pady=2, fill="both", expand=True)
        
        # Tambahkan fungsi drag agar tetap bisa digeser walau tanpa border
        self.bind("<ButtonPress-1>", self._start_move)
        self.bind("<B1-Motion>", self._do_move)
        self.textbox.bind("<ButtonPress-1>", self._start_move)
        self.textbox.bind("<B1-Motion>", self._do_move)
        
        # Klik dua kali untuk menyembunyikan log
        self.bind("<Double-Button-1>", lambda e: self.hide())
        self.textbox.bind("<Double-Button-1>", lambda e: self.hide())
        
        # Mulai loop untuk auto-update
        self._update_log()
        
    def _start_move(self, event):
        self._x = event.x
        self._y = event.y

    def _do_move(self, event):
        deltax = event.x - self._x
        deltay = event.y - self._y
        x = self.winfo_x() + deltax
        y = self.winfo_y() + deltay
        self.geometry(f"+{x}+{y}")

    def _update_log(self):
        if self.winfo_exists():
            self.textbox.configure(state="normal")
            self.textbox.delete("0.0", "end")
            text = "\n".join(activity_history) if activity_history else "Sistem siap. Menunggu perintah..."
            self.textbox.insert("end", text)
            self.textbox.see("end")
            self.textbox.configure(state="disabled")
            
            # Loop setiap 1 detik
            self.after(1000, self._update_log)
            
    def hide(self):
        self.withdraw()
        
    def show(self):
        self.deiconify()
        self.lift()



# ══════════════════════════════════════════════════════════════
# UI: SETTINGS / LOGIN WINDOW
# ══════════════════════════════════════════════════════════════
class SettingsWindow(ctk.CTkToplevel):
    def __init__(self, parent, on_login_success=None):
        super().__init__(parent)
        self.title("Dashboard & Pengaturan")
        self.geometry("480x420")
        self.attributes("-topmost", True)
        self.resizable(False, False)
        self.on_login_success = on_login_success

        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        self.geometry(f"480x420+{sw//2 - 240}+{sh//2 - 210}")

        self.tabview = ctk.CTkTabview(self, width=440, height=360)
        self.tabview.pack(padx=16, pady=16, fill="both", expand=True)

        tab_account = self.tabview.add("Akun")
        tab_prefs = self.tabview.add("Preferensi")
        tab_activity = self.tabview.add("Aktivitas")

        self._build_account_tab(tab_account)
        self._build_prefs_tab(tab_prefs)
        self._build_activity_tab(tab_activity)

    # ── Tab Aktivitas ─────────────────────────────────────────
    def _build_activity_tab(self, tab):
        ctk.CTkLabel(tab, text="Riwayat Proses AI", font=("Inter", 15, "bold")).pack(pady=(12, 8))
        
        self.textbox = ctk.CTkTextbox(tab, width=400, height=240, font=("Inter", 12))
        self.textbox.pack(padx=12, pady=4, fill="both", expand=True)
        
        self.textbox.insert("0.0", "\n".join(activity_history) if activity_history else "Belum ada aktivitas hari ini.")
        self.textbox.configure(state="disabled")
        
        ctk.CTkButton(tab, text="🔄 Refresh", width=120, height=28, fg_color="#3f3f46", hover_color="#52525b",
                      command=self._refresh_activity).pack(pady=8)

    def _refresh_activity(self):
        self.textbox.configure(state="normal")
        self.textbox.delete("0.0", "end")
        self.textbox.insert("0.0", "\n".join(activity_history) if activity_history else "Belum ada aktivitas hari ini.")
        self.textbox.see("end")
        self.textbox.configure(state="disabled")

    # ── Tab Akun ──────────────────────────────────────────────
    def _build_account_tab(self, tab):
        self._account_tab = tab
        if session.is_logged_in:
            self._build_logged_in(tab)
        else:
            self._show_login_form()

    def _clear_tab(self):
        """Hapus semua widget di account tab untuk re-render."""
        for w in self._account_tab.winfo_children():
            w.destroy()

    def _show_login_form(self):
        self._clear_tab()
        tab = self._account_tab
        self.geometry("480x420")

        ctk.CTkLabel(tab, text="Masuk ke Akun", font=("Inter", 17, "bold")).pack(pady=(18, 4))
        ctk.CTkLabel(tab, text="Belum punya akun?", font=("Inter", 12),
                     text_color="#71717a").pack()
        ctk.CTkButton(tab, text="Daftar Sekarang →", fg_color="transparent",
                      hover_color="#27272a", text_color="#818cf8", font=("Inter", 12),
                      height=24, command=self._show_register_form).pack(pady=(0, 8))

        self._email_entry = ctk.CTkEntry(tab, placeholder_text="Email", width=340, height=40)
        self._email_entry.pack(pady=4)
        self._pass_entry = ctk.CTkEntry(tab, placeholder_text="Password", show="•", width=340, height=40)
        self._pass_entry.pack(pady=4)
        self._pass_entry.bind("<Return>", lambda e: self._do_login())

        self._status_lbl = ctk.CTkLabel(tab, text="", font=("Inter", 12), text_color="#f87171", wraplength=340)
        self._status_lbl.pack(pady=4)

        ctk.CTkButton(tab, text="  Masuk", width=340, height=42,
                      fg_color="#4f46e5", hover_color="#4338ca",
                      font=("Inter", 14, "bold"), command=self._do_login).pack(pady=6)

    def _show_register_form(self):
        self._clear_tab()
        tab = self._account_tab
        self.geometry("480x480")

        ctk.CTkLabel(tab, text="Buat Akun Baru", font=("Inter", 17, "bold")).pack(pady=(14, 2))
        ctk.CTkLabel(tab, text="Sudah punya akun?", font=("Inter", 12),
                     text_color="#71717a").pack()
        ctk.CTkButton(tab, text="← Masuk di sini", fg_color="transparent",
                      hover_color="#27272a", text_color="#818cf8", font=("Inter", 12),
                      height=24, command=self._show_login_form).pack(pady=(0, 6))

        self._reg_email = ctk.CTkEntry(tab, placeholder_text="Email", width=340, height=40)
        self._reg_email.pack(pady=4)
        self._reg_pass = ctk.CTkEntry(tab, placeholder_text="Password (min. 6 karakter)",
                                       show="•", width=340, height=40)
        self._reg_pass.pack(pady=4)
        self._reg_confirm = ctk.CTkEntry(tab, placeholder_text="Konfirmasi Password",
                                          show="•", width=340, height=40)
        self._reg_confirm.pack(pady=4)
        self._reg_confirm.bind("<Return>", lambda e: self._do_register())

        # Info paket gratis
        info_frame = ctk.CTkFrame(tab, fg_color="#1e1b4b", corner_radius=8)
        info_frame.pack(pady=8, padx=20, fill="x")
        ctk.CTkLabel(info_frame, text="🆓  Akun baru otomatis mendapat Paket Free\n"
                     "    (5 perintah/hari · Upgrade kapan saja)",
                     font=("Inter", 11), text_color="#a5b4fc", justify="left").pack(pady=8, padx=12)

        self._status_lbl = ctk.CTkLabel(tab, text="", font=("Inter", 12),
                                         text_color="#f87171", wraplength=340)
        self._status_lbl.pack(pady=2)

        ctk.CTkButton(tab, text="  Buat Akun", width=340, height=42,
                      fg_color="#059669", hover_color="#047857",
                      font=("Inter", 14, "bold"), command=self._do_register).pack(pady=6)

    def _build_logged_in(self, tab):
        plan_color = "#a78bfa" if session.is_premium else "#6b7280"
        plan_text  = "⭐ PREMIUM" if session.is_premium else "🆓 FREE"

        ctk.CTkLabel(tab, text="✅  Anda sudah login", font=("Inter", 15, "bold")).pack(pady=(20, 10))
        ctk.CTkLabel(tab, text=f"Email : {session.email}", font=("Inter", 13), text_color="#a1a1aa").pack(pady=2)
        ctk.CTkLabel(tab, text=f"Paket : {plan_text}", font=("Inter", 13, "bold"), text_color=plan_color).pack(pady=2)
        ctk.CTkLabel(tab, text=f"Kuota : {session.quota} sisa", font=("Inter", 13), text_color="#a1a1aa").pack(pady=2)

        if not session.is_premium:
            ctk.CTkButton(tab, text="⬆️  Upgrade ke Premium", fg_color="#7c3aed",
                          hover_color="#6d28d9", width=240, height=38,
                          command=lambda: __import__("webbrowser").open("https://example.com/upgrade")
                          ).pack(pady=16)
        ctk.CTkButton(tab, text="Logout", fg_color="#3f3f46", hover_color="#52525b",
                      width=120, height=34, command=self._do_logout).pack(pady=6)

    def _do_register(self):
        email   = self._reg_email.get().strip()
        pw      = self._reg_pass.get().strip()
        confirm = self._reg_confirm.get().strip()

        if not email or not pw or not confirm:
            self._status_lbl.configure(text="Semua field wajib diisi.", text_color="#f87171")
            return
        if pw != confirm:
            self._status_lbl.configure(text="Password tidak cocok.", text_color="#f87171")
            return
        if len(pw) < 6:
            self._status_lbl.configure(text="Password minimal 6 karakter.", text_color="#f87171")
            return

        self._status_lbl.configure(text="Membuat akun...", text_color="#facc15")
        self.update()

        def task():
            ok, msg = api.register(email, pw, confirm)
            def update():
                color = "#4ade80" if ok else "#f87171"
                self._status_lbl.configure(text=msg, text_color=color)
                if ok:
                    self.after(1200, self._refresh_to_logged_in)
            self.after(0, update)
        threading.Thread(target=task, daemon=True).start()

    def _refresh_to_logged_in(self):
        self._clear_tab()
        self._build_logged_in(self._account_tab)
        if self.on_login_success:
            self.on_login_success()

    def _do_login(self):
        email = self._email_entry.get().strip()
        pw    = self._pass_entry.get().strip()
        if not email or not pw:
            self._status_lbl.configure(text="Email dan password wajib diisi.", text_color="#f87171")
            return
        self._status_lbl.configure(text="Menghubungi server...", text_color="#facc15")
        self.update()

        def task():
            ok, msg = api.login(email, pw, session.device_id)
            def update():
                color = "#4ade80" if ok else "#f87171"
                self._status_lbl.configure(text=msg, text_color=color)
                if ok:
                    self.after(800, self._refresh_to_logged_in)
            self.after(0, update)
        threading.Thread(target=task, daemon=True).start()

    def _do_logout(self):
        session.logout()
        self.destroy()

    # ── Tab Preferensi ─────────────────────────────────────────
    def _build_prefs_tab(self, tab):
        ctk.CTkLabel(tab, text="Konfigurasi Aplikasi", font=("Inter", 15, "bold")).pack(pady=(16, 12))

        for label in ["Hotkey Panggil App : Alt + Space", "Hotkey Mikrofon PTT : F9 (tahan)"]:
            ctk.CTkLabel(tab, text=label, font=("Inter", 13), text_color="#a1a1aa").pack(anchor="w", padx=24, pady=3)

        ctk.CTkLabel(tab, text="Backend URL :", font=("Inter", 13), text_color="#a1a1aa").pack(anchor="w", padx=24, pady=(12, 2))
        self._url_entry = ctk.CTkEntry(tab, width=360, height=36)
        self._url_entry.insert(0, BACKEND_URL)
        self._url_entry.pack(padx=24)

        self._startup_sw = ctk.CTkSwitch(tab, text="Jalankan saat Startup", font=("Inter", 13))
        self._startup_sw.pack(anchor="w", padx=24, pady=14)
        ctk.CTkButton(tab, text="Simpan", width=160, height=36, command=self._save_prefs).pack(pady=6)

    def _save_prefs(self):
        # TODO: simpan ke config file
        pass


# ══════════════════════════════════════════════════════════════
# UI: MAIN WINDOW (Aplikasi Utama)
# ══════════════════════════════════════════════════════════════
class FloatingBar(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("AI Desktop Agent")
        self.configure(fg_color="#09090b")
        
        self.expanded_w, self.expanded_h = 520, 86
        self.collapsed_size = 48
        self.is_expanded = False
        self.is_typing_multiline = False
        
        self.x = self.winfo_screenwidth() // 2 - self.collapsed_size // 2
        self.y = int(self.winfo_screenheight() * 0.15)
        self.geometry(f"{self.collapsed_size}x{self.collapsed_size}+{self.x}+{self.y}")
        
        # Hilangkan border window OS agar terlihat seperti widget melayang sejati
        self.overrideredirect(True)
        self.configure(fg_color="#000001")
        self.wm_attributes("-transparentcolor", "#000001")
        # Tambahkan fungsi drag agar widget tetap bisa digeser
        self.bind("<ButtonPress-1>", self._start_move)
        self.bind("<B1-Motion>", self._do_move)

        self.log_window = LogWindow(self)
        
        self._voice_recorder = VoiceRecorder(
            on_recording_start=self._on_voice_start,
            on_recording_stop=self._on_voice_stop,
        ) if VOICE_AVAILABLE else None
        self._is_recording = False
        self._dragging = False
        self._drag_x = self._drag_y = 0

        self._build_ui()
        self._register_hotkeys()
        self._update_status_label()
        
        # ── Inisialisasi Wake Word ──
        self.wake_detector = None
        if WAKE_WORD_AVAILABLE:
            self.wake_detector = WakeWordDetector(self._on_wake_word_detected)
            if session.is_premium:
                self.wake_detector.start()
        else:
            logger.warning("[WAKE] SpeechRecognition atau pyttsx3 tidak terinstall. Wake word dinonaktifkan.")

    def _on_wake_word_detected(self):
        """Trigger rekaman saat wake word terdeteksi."""
        self.after(0, self.show)
        self.after(2500, self._start_recording_from_wake)
        
    def _start_recording_from_wake(self):
        """Aktifkan voice recorder langsung (bypass cek premium)."""
        if self._is_recording:
            return
        if self.wake_detector:
            self.wake_detector.stop()
        if self._voice_recorder:
            self._voice_recorder.start_recording()

    def _start_move(self, event):
        self._x = event.x
        self._y = event.y

    def _do_move(self, event):
        deltax = event.x - self._x
        deltay = event.y - self._y
        x = self.winfo_x() + deltax
        y = self.winfo_y() + deltay
        self.geometry(f"+{x}+{y}")
        self.y = y  # Sinkronkan state vertikal agar animasi expand tidak melompat

    # ── Build UI ──────────────────────────────────────────────
    def _build_ui(self):
        # Desain pill-shaped (Material Design) dengan warna latar #202124
        # Kunci utama: bg_color="#000001" membuat corner_radius memotong tembus ke Desktop
        self.frame = ctk.CTkFrame(
            self, corner_radius=24, fg_color="#202124", bg_color="#000001",
            border_width=1, border_color="#3c4043"
        )
        self.frame.pack(fill="both", expand=True, padx=2, pady=2)
        self.frame.pack_propagate(False) # Kunci ukuran frame agar tidak glitch/melompat saat ekspansi

        # Google/Gemini Sparkle Icon (clickable)
        self.icon_lbl = ctk.CTkLabel(
            self.frame, text="✨", font=("Segoe UI Emoji", 18), text_color="#8ab4f8",
            width=44, height=44, cursor="hand2", fg_color="transparent"
        )
        self.icon_lbl.pack(side="left", padx=0)
        self.icon_lbl.bind("<Button-1>", self._toggle_expand)

        # Input entry (Menggunakan Textbox agar bisa multiline, tapi diset tinggi kecil awalnya)
        self.entry = ctk.CTkTextbox(
            self.frame, fg_color="transparent", border_width=0, font=("Inter", 14),
            text_color="#e8eaed", height=28, wrap="word"
        )
        self.entry.insert("1.0", "Ask Jarvis...")
        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._add_placeholder)
        self.entry.bind("<KeyRelease>", self._check_text_length)
        self.entry.bind("<Return>", self._on_enter_pressed)
        
        # Sembunyikan semua elemen kanan secara default (karena berawal dari kotak)
        self.right_elements = ctk.CTkFrame(self.frame, fg_color="transparent")

        # Base style untuk tombol
        btn_kwargs = {
            "width": 30, "height": 30, "corner_radius": 15,
            "fg_color": "transparent", "hover_color": "#3c4043",
            "font": ("Segoe UI Emoji", 14)
        }

        # Mic button
        self.mic_btn = ctk.CTkButton(self.right_elements, text="🎙️", command=self._toggle_voice, **btn_kwargs)
        self.mic_btn.pack(side="left", padx=2)

        # Log button (Toggle)
        self.log_btn = ctk.CTkButton(self.right_elements, text="📋", command=self._toggle_log_window, **btn_kwargs)
        self.log_btn.pack(side="left", padx=2)

        # Settings button
        self.set_btn = ctk.CTkButton(self.right_elements, text="⚙️", command=self._open_settings, **btn_kwargs)
        self.set_btn.pack(side="left", padx=2)

        # Close button
        self.close_btn = ctk.CTkButton(self.right_elements, text="✖", command=self.hide, width=24, height=24, corner_radius=12,
                      fg_color="transparent", hover_color="#5f6368", font=("Inter", 11))
        self.close_btn.pack(side="left", padx=(2, 6))

        # Divider dan Status Label telah dihapus (tidak memiliki fungsi)

        # ── Magic Workflows (SaaS Killer Features) ──
        self.magic_frame = ctk.CTkFrame(self, fg_color="transparent")
        # magic_frame tidak di-pack secara default (mulai dari logo kecil)

        chip_kwargs = {
            "height": 22, "corner_radius": 11,
            "fg_color": "#3c4043", "hover_color": "#4ade80",
            "font": ("Inter", 10, "bold"), "text_color": "#e8eaed"
        }

        btn_cleanup = ctk.CTkButton(self.magic_frame, text="🧹 Rapikan", **chip_kwargs, width=80,
            command=lambda: self._execute_magic(f"Rapikan file berantakan di Desktop, buatkan folder (Gambar, Dokumen, dsb) dengan format nama folder_{int(time.time())}, lalu pindahkan file-file."))
        btn_cleanup.pack(side="left", padx=(0,4))

        btn_invoice = ctk.CTkButton(self.magic_frame, text="🧾 Invoice", **chip_kwargs, width=70,
            command=lambda: self._execute_magic(f"Buatkan template Invoice Excel profesional untuk PT ABC (total 5 Juta) di Desktop. WAJIB simpan dengan nama Invoice_{int(time.time())}.xlsx"))
        btn_invoice.pack(side="left", padx=4)

        btn_pdf = ctk.CTkButton(self.magic_frame, text="📄 Ringkas PDF", **chip_kwargs, width=90,
            command=lambda: self._execute_magic(f"Cari PDF terbaru di Downloads dan buat ringkasannya di file Word. WAJIB simpan dengan nama Ringkasan_{int(time.time())}.docx di Desktop."))
        btn_pdf.pack(side="left", padx=4)
        
        import random
        topics = ["Strategi Marketing", "Laporan Bisnis", "Proyek AI", "Inovasi Produk"]
        btn_ppt = ctk.CTkButton(self.magic_frame, text="📊 Buat Slide", **chip_kwargs, width=85,
            command=lambda: self._execute_magic(f"Buatkan slide Presentasi PPT tentang {random.choice(topics)} (5 Halaman). WAJIB simpan dengan nama file Presentasi_{int(time.time())}.pptx di Desktop."))
        btn_ppt.pack(side="left", padx=4)

        rpa_kwargs = chip_kwargs.copy()
        rpa_kwargs["fg_color"] = "#ea580c"
        rpa_kwargs["hover_color"] = "#c2410c"
        btn_rpa = ctk.CTkButton(self.magic_frame, text="🤖 Putar Musik", **rpa_kwargs, width=95,
            command=lambda: self._execute_magic("Buka browser Chrome, cari YouTube, lalu putar lagu 'Lo-Fi Chill Music' secara otomatis menggunakan PyAutoGUI."))
        btn_rpa.pack(side="left", padx=4)

    def _execute_magic(self, prompt: str):
        if not session.is_logged_in:
            self._show_toast("⚠️ Login diperlukan untuk fitur ini.", "#f87171")
            return
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", prompt)
        self._on_submit()

    # ── UI State Transitions (Animations) ─────────────────────
    def _toggle_expand(self, event=None):
        if self.is_expanded:
            self.magic_frame.pack_forget()
            self.right_elements.pack_forget()
            self.entry.pack_forget()
            self._animate_size(self.collapsed_size, self.collapsed_size, steps=30, duration=240)
            self.is_expanded = False
        else:
            self.is_expanded = True
            self._animate_size(self.expanded_w, self.expanded_h, steps=30, duration=240)
            
            self.entry.configure(height=24) # Tinggi yg pas untuk 1 baris
            self.entry.pack(side="left", fill="x", expand=True, padx=4, pady=0)
            self.right_elements.pack(side="left", padx=4)
            self.magic_frame.pack(fill="x", expand=False, padx=16, pady=(0, 4))
            self.entry.focus()

    def _animate_size(self, target_w, target_h, steps=12, duration=120):
        current_w = self.winfo_width()
        current_h = self.winfo_height()
        step_w = (target_w - current_w) / steps
        step_h = (target_h - current_h) / steps
        delay = int(duration / steps)

        def step(i):
            if i < steps:
                new_w = int(current_w + step_w * i)
                new_h = int(current_h + step_h * i)
                new_x = self.winfo_screenwidth() // 2 - new_w // 2
                self.geometry(f"{new_w}x{new_h}+{new_x}+{self.y}")
                self.after(delay, lambda: step(i+1))
            else:
                new_x = self.winfo_screenwidth() // 2 - target_w // 2
                self.geometry(f"{target_w}x{target_h}+{new_x}+{self.y}")
        
        step(1)

    # ── Textbox Behaviours ────────────────────────────────────
    def _clear_placeholder(self, event):
        if self.entry.get("1.0", "end-1c") == "Ask Jarvis...":
            self.entry.delete("1.0", "end")
            self.entry.configure(text_color="#e8eaed")

    def _add_placeholder(self, event):
        if not self.entry.get("1.0", "end-1c").strip():
            self.entry.insert("1.0", "Ask Jarvis...")
            self.entry.configure(text_color="#9aa0a6")

    def _check_text_length(self, event):
        text = self.entry.get("1.0", "end-1c")
        if text == "Ask Jarvis...":
            return
            
        # Jika panjang karakter lebih dari 40 atau ada newline, panjangkan box ke bawah
        if len(text) > 40 or "\n" in text:
            if not self.is_typing_multiline:
                self.is_typing_multiline = True
                self._animate_size(620, 90)
                self.entry.configure(height=56)
                # Mengecilkan UI lainnya
                self.magic_frame.pack_forget()
                self.div_lbl.pack_forget()
                self.status_lbl.pack_forget()
                
                # Kecilkan tombol
                for btn in [self.mic_btn, self.log_btn, self.set_btn, self.close_btn]:
                    btn.configure(width=22, height=22, corner_radius=11, font=("Segoe UI Emoji", 11))
        else:
            if self.is_typing_multiline:
                self.is_typing_multiline = True
                # Kembali ke normal
                self._animate_size(self.expanded_w, self.expanded_h)
                self.entry.configure(height=24)
                self.magic_frame.pack(fill="x", expand=False, padx=16, pady=(0, 4))
                self.div_lbl.pack(side="left", padx=2)
                self.status_lbl.pack(side="left", padx=(4, 16))
                
                # Normalkan tombol
                for btn in [self.mic_btn, self.log_btn, self.set_btn]:
                    btn.configure(width=30, height=30, corner_radius=15, font=("Segoe UI Emoji", 14))
                self.close_btn.configure(width=24, height=24, corner_radius=12, font=("Inter", 11))
                self.is_typing_multiline = False

    def _on_enter_pressed(self, event):
        # Shift+Enter untuk baris baru, Enter untuk submit
        if event.state & 0x0001:  # Shift is pressed
            return None
        self._on_submit()
        return "break"

    # ── Hotkeys ───────────────────────────────────────────────
    def _register_hotkeys(self):
        if not KEYBOARD_AVAILABLE:
            return
        try:
            kb.add_hotkey("alt+space", lambda: self.after(0, self._toggle_visibility))
            kb.add_hotkey("f9", self._ptt_press, suppress=False)
            kb.on_release_key("f9", self._ptt_release)
        except Exception:
            pass

    def _ptt_press(self, *_):
        if not self._is_recording:
            self.after(0, self._toggle_voice)

    def _ptt_release(self, *_):
        if self._is_recording:
            self.after(0, self._toggle_voice)

    def _toggle_visibility(self):
        if self.state() == "withdrawn":
            self.show()
        else:
            self.hide()

    def _toggle_log_window(self):
        if self.log_window.winfo_viewable():
            self.log_window.hide()
        else:
            self.log_window.show()

    # ── Visibility ────────────────────────────────────────────
    def show(self):
        self.deiconify()
        self.lift()
        self.entry.focus()

    def hide(self):
        self.withdraw()

    # ── Status Label & Theme ─────────────────────────────────────────
    def _update_status_label(self):
        if session.is_logged_in:
            if session.is_premium:
                # Terapkan Tema Premium (Glow Kuning/Emas)
                self.frame.configure(fg_color="#17172b", border_color="#facc15", border_width=3)
                self.entry.configure(font=("Inter", 14), text_color="#fef3c7")
                self.icon_lbl.configure(text="🌟", text_color="#facc15")
            else:
                # Terapkan Tema Standar (Glow Biru Es/Cyan)
                self.frame.configure(fg_color="#18181b", border_color="#0ea5e9", border_width=2)
                self.entry.configure(font=("Inter", 14), text_color="#e0f2fe")
                self.icon_lbl.configure(text="✨", text_color="#38bdf8")

    # ── Voice ─────────────────────────────────────────────────
    def _toggle_voice(self):
        if not VOICE_AVAILABLE:
            self._show_toast("⚠️ sounddevice tidak tersedia. Install: pip install sounddevice scipy", "#f59e0b")
            return
        if not session.is_premium:
            self._show_toast("🔒 Voice Command hanya untuk Premium.", "#f59e0b")
            return
        if self._is_recording:
            self._voice_recorder.stop_recording()
        else:
            if self.wake_detector:
                self.wake_detector.stop()
            self._voice_recorder.start_recording()

    def _on_voice_start(self):
        def _update_ui():
            self._is_recording = True
            self.mic_btn.configure(fg_color="#f28b82", text="🔴")
            self._show_toast("🎤 Listening... Speak now!")
        self.after(0, _update_ui)

    def _on_voice_stop(self, wav_bytes: bytes):
        def _update_ui():
            self._is_recording = False
            self.mic_btn.configure(fg_color="transparent", text="🎙️")
            self._update_status_label()
            if not wav_bytes:
                return
            self._show_toast("🔄 Transcribing voice...")

            def task():
                ok, text = api.send_voice(wav_bytes)
                if ok and text:
                    self.after(0, lambda: self.entry.delete("1.0", "end"))
                    self.after(0, lambda: self.entry.insert("1.0", text))
                    self.after(0, self._on_submit)
                else:
                    self.after(0, lambda: self._show_toast(f"❌ {text}", "#f87171"))
                    def _restart_on_fail():
                        if getattr(self, "wake_detector", None) and session.is_premium:
                            self.wake_detector.start()
                    self.after(1000, _restart_on_fail)
            threading.Thread(target=task, daemon=True).start()
        self.after(0, _update_ui)

    # ── Submit Perintah ───────────────────────────────────────
    def _on_submit(self):
        cmd = self.entry.get("1.0", "end-1c").strip()
        if not cmd or cmd == "Ask Jarvis...":
            if getattr(self, "wake_detector", None) and session.is_premium:
                self.wake_detector.start()
            return
        self.entry.delete("1.0", "end")
        
        self.status_lbl.configure(text="⏳ Memproses...", text_color="#facc15")
        self._show_toast(f"🧠 Memproses: {cmd[:40]}...")
        log_activity(f"Perintah: {cmd}")
        log_activity("Sedang memproses, harap tunggu...")
        speak_async("Processing your command.")
        # Wake detector di-restart di akhir eksekusi, bukan di sini

        def task():
            cmd_payload = cmd
            max_attempts = 3
            
            for attempt in range(max_attempts):
                # 1. Kumpulkan konteks
                try:
                    ctx = build_context_payload(cmd_payload, include_file_structure=True)
                except Exception:
                    ctx = {"command": cmd_payload}

                # 2. Kirim ke backend
                result = api.send_action(cmd_payload, ctx)

                if not result["success"]:
                    err_msg = result.get("error", "")
                    if ("429" in err_msg or "503" in err_msg or "UNAVAILABLE" in err_msg) and attempt < max_attempts - 1:
                        wait_t = 30 if "429" in err_msg else (5 ** attempt)
                        msg = f"⚠️ Server AI Google sibuk. Otomatis mencoba lagi dalam {wait_t} detik (Percobaan {attempt+2}/{max_attempts})..."
                        self.after(0, lambda m=msg: self._show_toast(m, "#f59e0b"))
                        self.after(0, lambda m=msg: log_activity(m))
                        time.sleep(wait_t)
                        continue
                        
                    self.after(0, lambda m=err_msg: self._show_toast(f"❌ {m}", "#f87171"))
                    self.after(0, self._update_status_label)
                    if getattr(self, "wake_detector", None) and session.is_premium:
                        self.after(1000, self.wake_detector.start)
                    return
                break # Sukses, keluar dari loop

            code = result.get("code", "")
            needs_confirm = result.get("requires_confirmation", False)

            # 3. Konfirmasi jika destruktif
            if needs_confirm:
                self.after(0, lambda: self._ask_confirmation(cmd, code))
            else:
                self.after(0, lambda: self._run_code(code))
        threading.Thread(target=task, daemon=True).start()

    def _ask_confirmation(self, cmd: str, code: str):
        msg = f"AI akan menjalankan:\n\n\"{cmd}\"\n\nOperasi ini memengaruhi file. Izinkan?"
        def on_response(allow: bool):
            if allow:
                self._run_code(code)
            else:
                self._show_toast("🚫 Aksi dibatalkan.", "#6b7280")
                self._update_status_label()
                if getattr(self, "wake_detector", None) and session.is_premium:
                    self.wake_detector.start()
        SafetyPopup(self, msg, on_response)

    def _run_code(self, code: str):
        self._show_toast("⚙️  Menjalankan kode...")

        def task():
            ok, msg = execute_code(code)
            color = "#4ade80" if ok else "#f87171"
            icon  = "✅" if ok else "❌"
            
            # Log secara utuh tanpa terpotong
            def _log_all():
                final_text_to_speak = ""
                for line in msg.split('\n'):
                    if line.strip():
                        log_activity(f"AI Output: {line.strip()}")
                        # Buang teks teknis jika terlalu panjang, pilih pesan pertama saja
                        if not final_text_to_speak:
                            final_text_to_speak = line.strip()

                status_akhir = 'Berhasil' if ok else 'Gagal'
                log_activity(f"Status Akhir: {status_akhir}.")
                
                # Ucapkan hasil eksekusi dalam bahasa Inggris
                if not ok:
                    speak_english(f"An error occurred. {final_text_to_speak}")
                else:
                    if "import" in final_text_to_speak or "def " in final_text_to_speak:
                        speak_async("Command executed successfully.")
                    else:
                        speak_english(final_text_to_speak)

                # Restart wake detector setelah TTS selesai (~3 detik)
                def _restart_wake():
                    if getattr(self, "wake_detector", None) and session.is_premium:
                        self.wake_detector.start()
                self.after(3000, _restart_wake)

            self.after(0, _log_all)
            self.after(0, self._update_status_label)
        threading.Thread(target=task, daemon=True).start()

    # ── Sistem Notifikasi Dialihkan ke Log ────────────────────
    def _show_toast(self, text: str, color: str = "#e4e4e7"):
        # Notifikasi dipindahkan seluruhnya ke LogWindow agar layar tetap bersih
        log_activity(f"Sistem: {text}")

    # ── Settings ─────────────────────────────────────────────
    def _open_settings(self):
        SettingsWindow(self, on_login_success=self._update_status_label)


# ══════════════════════════════════════════════════════════════
# ENTRY POINT
# ══════════════════════════════════════════════════════════════
if __name__ == "__main__":
    app = FloatingBar()
    app.mainloop()
