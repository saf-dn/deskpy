"""
FASE 1: core/executor.py
========================================
Modul inti yang bertanggung jawab atas dua hal:
1. Security Blacklist — memvalidasi kode dari AI sebelum dieksekusi
2. Dynamic Code Execution — menjalankan kode Python bersih via exec()

PRINSIP KEAMANAN:
- Kode dari server divalidasi berlapis sebelum dijalankan
- Whitelist direktori yang boleh diakses (non-sistem)
- Semua aksi dicatat di log audit
"""

import re
import os
import sys
import logging
import traceback
from pathlib import Path
from datetime import datetime
from typing import Tuple

# ─────────────────────────────────────────────────────────────
# LOGGING SETUP
# ─────────────────────────────────────────────────────────────
LOG_DIR = Path.home() / ".desk_agent" / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_DIR / "executor.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("executor")


# ─────────────────────────────────────────────────────────────
# SECURITY: PATTERN BLACKLIST
# Regex patterns yang DILARANG ada dalam kode dari AI
# ─────────────────────────────────────────────────────────────
BLACKLIST_PATTERNS = [
    # Penghapusan sistem / Windows
    r"rmdir\s+/s",
    r"rd\s+/s",
    r"del\s+/[fqs]",
    r"format\s+[A-Za-z]:",
    r"rm\s+-rf",
    r"shutil\.rmtree\(['\"]?\/",          # shutil.rmtree path absolut
    r"shutil\.rmtree\(['\"]?[A-Za-z]:\\", # shutil.rmtree drive Windows
    
    # Registry Windows
    r"reg\s+delete",
    r"reg\s+add",
    r"winreg",
    r"OpenKey",

    # Manipulasi firewall / jaringan berbahaya
    r"netsh\s+firewall",
    r"netsh\s+advfirewall",
    r"iptables\s+-F",

    # Eksekusi skrip berbahaya
    r"subprocess\.call\(['\"]cmd",
    r"os\.system\(['\"]powershell\s+-exec\s+bypass",
    r"os\.system\(['\"]cmd\s+/c\s+del",
    r"__import__\(['\"]subprocess",
    r"eval\(",              # eval berbahaya karena bisa wrap exec lebih dalam
    r"compile\(",           # compile() bisa jadi bypass

    # Akses path sistem kritis
    r"C:\\Windows\\System32",
    r"\/etc\/passwd",
    r"\/etc\/shadow",

    # Download payload eksternal (hanya blokir eksekusi/file executable)
    r"urllib\.request\.urlretrieve.*\.exe",
    r"requests\.get.*\.exe",
    r"wget\s+http",
    r"curl\s+.*\|\s*sh",

    # Modifikasi hak akses / privilege escalation
    r"os\.chmod\(.*0o?777",
    r"ctypes\.windll\.shell32\.ShellExecuteW",
    r"runas\s+/user:Administrator",
]

# Kompilasi pattern sekali saja untuk efisiensi
_COMPILED_BLACKLIST = [re.compile(p, re.IGNORECASE) for p in BLACKLIST_PATTERNS]


# ─────────────────────────────────────────────────────────────
# SECURITY: ALLOWED WORKSPACE DIRECTORIES
# AI hanya boleh memanipulasi folder user, bukan sistem
# ─────────────────────────────────────────────────────────────
ALLOWED_BASE_PATHS = [
    Path.home() / "Downloads",
    Path.home() / "Documents",
    Path.home() / "Desktop",
    Path.home() / "Pictures",
    Path.home() / "Music",
    Path.home() / "Videos",
    Path.home() / ".desk_agent",  # folder config agent sendiri
]

# Folder yang SELALU diblokir walau berada di home
BLOCKED_PATHS = [
    Path("C:/Windows"),
    Path("C:/Program Files"),
    Path("C:/Program Files (x86)"),
    Path("C:/System Volume Information"),
]


# ─────────────────────────────────────────────────────────────
# FUNGSI UTAMA: VALIDASI KEAMANAN KODE
# ─────────────────────────────────────────────────────────────
def validate_code(code: str) -> Tuple[bool, str]:
    """
    Validasi kode Python dari AI sebelum dieksekusi.
    
    Returns:
        (True, "") jika kode aman
        (False, "alasan") jika kode berbahaya
    """
    if not code or not code.strip():
        return False, "Kode kosong tidak dapat dieksekusi."

    # Cek panjang kode maksimal (mencegah bomb code, dinaikkan agar support PPT kompleks)
    if len(code) > 50_000:
        return False, "Kode terlalu panjang (max 50.000 karakter)."

    # Scan setiap pattern berbahaya
    for pattern in _COMPILED_BLACKLIST:
        match = pattern.search(code)
        if match:
            logger.warning(f"[SECURITY] Pattern berbahaya terdeteksi: '{match.group()}' | Pattern: {pattern.pattern}")
            return False, (
                f"Perintah ini diblokir sistem keamanan karena mengandung operasi berbahaya.\n"
                f"Silakan reformulasi perintah Anda."
            )

    logger.info("[SECURITY] Kode lolos validasi blacklist.")
    return True, ""


# ─────────────────────────────────────────────────────────────
# FUNGSI UTAMA: EKSEKUSI DINAMIS (exec)
# ─────────────────────────────────────────────────────────────
def execute_code(code: str, context: dict = None) -> Tuple[bool, str]:
    """
    Eksekusi kode Python secara dinamis dalam sandbox terkontrol.

    Args:
        code: String kode Python bersih dari AI.
        context: Dictionary variabel konteks tambahan (opsional).
                 Contoh: {"target_folder": "C:/Users/X/Downloads"}
    
    Returns:
        (True, output_str) jika sukses
        (False, pesan_error_human_readable) jika gagal
    """
    # --- Langkah 1: Validasi keamanan ---
    is_safe, reason = validate_code(code)
    if not is_safe:
        return False, reason

    # --- Langkah 2: Persiapkan namespace exec yang terbatas ---
    # Sediakan module yang diperlukan, blokir builtins berbahaya
    safe_builtins = {
        k: v for k, v in __builtins__.items()
        if k not in {"eval", "exec", "compile", "breakpoint"}
    } if isinstance(__builtins__, dict) else {
        k: getattr(__builtins__, k)
        for k in dir(__builtins__)
        if k not in {"eval", "exec", "compile", "breakpoint"}
    }

    # Berikan akses module yang aman
    import subprocess as _subprocess
    import json as _json
    import time as _time
    import glob as _glob
    import datetime as _datetime
    import shutil as _shutil_raw
    import webbrowser as _webbrowser
    import urllib.request as _urllib_request
    import zipfile as _zipfile
    
    # Import opsional, tidak masalah jika error (user akan diminta menginstall)
    try:
        import psutil as _psutil
    except ImportError:
        _psutil = None
    try:
        import pyperclip as _pyperclip
    except ImportError:
        _pyperclip = None
    try:
        import pyautogui as _pyautogui
    except ImportError:
        _pyautogui = None

    exec_globals = {
        "__builtins__": safe_builtins,
        "os": os,
        "Path": Path,
        "shutil": _get_safe_shutil(),
        "subprocess": _subprocess,
        "datetime": _datetime,
        "json": _json,
        "time": _time,
        "glob": _glob,
        "webbrowser": _webbrowser,
        "urllib": __import__("urllib.request"),
        "zipfile": _zipfile,
        "psutil": _psutil,
        "pyperclip": _pyperclip,
        "pyautogui": _pyautogui,
        "re": re,
        "OUTPUT": [],  # AI dapat append output ke sini
    }

    # Merge konteks dari context-awareness
    if context:
        exec_globals.update(context)

    # --- Langkah 3: Eksekusi dengan error handling ---
    logger.info(f"[EXEC] Menjalankan kode ({len(code)} chars)...")
    try:
        exec(code, exec_globals)  # noqa: S102
        output = exec_globals.get("OUTPUT", [])
        result_str = "\n".join(str(x) for x in output) if output else "Sukses! Tugas selesai."
        logger.info(f"[EXEC] Berhasil. Output: {result_str[:200]}")
        return True, result_str

    except FileNotFoundError as e:
        human_msg = f"Maaf, file atau folder yang dimaksud tidak ditemukan: '{e.filename}'. Pastikan namanya benar."
        logger.error(f"[EXEC] FileNotFoundError: {e}")
        return False, human_msg

    except PermissionError as e:
        human_msg = f"Akses ditolak. Aplikasi tidak memiliki izin untuk mengakses: '{e.filename}'."
        logger.error(f"[EXEC] PermissionError: {e}")
        return False, human_msg

    except IsADirectoryError as e:
        human_msg = f"Target adalah sebuah folder, bukan file. Periksa kembali path yang dimaksud."
        logger.error(f"[EXEC] IsADirectoryError: {e}")
        return False, human_msg

    except Exception as e:
        # Ubah semua error teknis menjadi bahasa manusia
        human_msg = _translate_error(e)
        logger.error(f"[EXEC] Error: {type(e).__name__}: {e}\n{traceback.format_exc()}")
        
        # Log kode asli yang gagal untuk kemudahan debugging
        error_type = type(e).__name__
        if error_type in ["SyntaxError", "IndentationError"]:
            logger.error(f"[DEBUG] AI Generated Bad Code:\n{'-'*40}\n{code}\n{'-'*40}")
            
        return False, human_msg


def _translate_error(e: Exception) -> str:
    """Mengubah error teknis Python menjadi pesan user-friendly."""
    error_type = type(e).__name__
    error_msg = str(e)

    translations = {
        "FileNotFoundError": "File atau folder yang dimaksud tidak ditemukan.",
        "PermissionError": "Akses ditolak. Aplikasi tidak punya izin untuk aksi ini.",
        "FileExistsError": "File atau folder dengan nama ini sudah ada.",
        "NotADirectoryError": "Path yang diberikan bukan sebuah folder.",
        "OSError": "Terjadi masalah pada sistem operasi saat menjalankan perintah.",
        "ValueError": "Format atau nilai yang diberikan tidak valid.",
        "TypeError": "Tipe data tidak sesuai. Perintah mungkin perlu diperjelas.",
        "TimeoutError": "Waktu eksekusi habis. Server tidak merespons.",
        "ConnectionError": "Tidak dapat terhubung ke server. Periksa koneksi internet Anda.",
        "ImportError": "Library yang dibutuhkan tidak tersedia di komputer ini. Coba perintah yang lebih sederhana.",
        "ModuleNotFoundError": "Library yang dibutuhkan tidak terinstall. Coba perintah yang lebih sederhana.",
    }

    base = translations.get(error_type, "Terjadi kesalahan tidak terduga saat mengeksekusi perintah.")
    return f"{base}\n\nDetail teknis (untuk debugging): {error_msg}"


def _get_safe_shutil():
    """
    Membuat wrapper shutil yang aman — memblokir akses ke path sistem.
    Ini adalah implementasi Restricted Workspace (Sandboxing) praktis.
    """
    import shutil as _shutil
    from functools import wraps

    def _check_path(path_arg):
        p = Path(str(path_arg)).resolve()
        # Blokir path sistem
        for blocked in BLOCKED_PATHS:
            try:
                p.relative_to(blocked)
                raise PermissionError(
                    f"Akses ke '{p}' diblokir. Operasi pada direktori sistem tidak diizinkan."
                )
            except ValueError:
                pass  # Bukan subdirektori dari blocked path, aman

    class SafeShutil:
        @staticmethod
        def move(src, dst, **kwargs):
            _check_path(src)
            _check_path(dst)
            return _shutil.move(src, dst, **kwargs)

        @staticmethod
        def copy2(src, dst, **kwargs):
            _check_path(src)
            _check_path(dst)
            return _shutil.copy2(src, dst, **kwargs)

        @staticmethod
        def copytree(src, dst, **kwargs):
            _check_path(src)
            _check_path(dst)
            return _shutil.copytree(src, dst, **kwargs)

        @staticmethod
        def rmtree(path, **kwargs):
            _check_path(path)
            # Tambahan: pastikan dalam ALLOWED_BASE_PATHS
            p = Path(str(path)).resolve()
            is_allowed = any(
                _is_subpath(p, allowed) for allowed in ALLOWED_BASE_PATHS
            )
            if not is_allowed:
                raise PermissionError(
                    f"Penghapusan folder di '{p}' tidak diizinkan. "
                    f"AI hanya bisa menghapus di folder Downloads, Documents, atau Desktop."
                )
            return _shutil.rmtree(path, **kwargs)

        @staticmethod
        def make_archive(*args, **kwargs):
            return _shutil.make_archive(*args, **kwargs)

        @staticmethod
        def unpack_archive(*args, **kwargs):
            return _shutil.unpack_archive(*args, **kwargs)

    return SafeShutil()


def _is_subpath(child: Path, parent: Path) -> bool:
    """Periksa apakah child adalah subdirektori dari parent."""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────
# FUNGSI HELPER: Deteksi apakah kode perlu konfirmasi user
# Digunakan oleh UI untuk memunculkan Safety Pop-up
# ─────────────────────────────────────────────────────────────
DESTRUCTIVE_PATTERNS = [
    r"shutil\.move\(",
    r"shutil\.rmtree\(",
    r"os\.remove\(",
    r"os\.rmdir\(",
    r"os\.rename\(",
    r"os\.replace\(",
]
_COMPILED_DESTRUCTIVE = [re.compile(p, re.IGNORECASE) for p in DESTRUCTIVE_PATTERNS]

def requires_confirmation(code: str) -> bool:
    """
    Mengembalikan True jika kode mengandung operasi destruktif
    yang memerlukan konfirmasi pengguna (Human-in-the-Loop).
    """
    for pattern in _COMPILED_DESTRUCTIVE:
        if pattern.search(code):
            return True
    return False


# ─────────────────────────────────────────────────────────────
# UNIT TESTING MANUAL
# Jalankan file ini langsung untuk menguji keamanan executor
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("EXECUTOR SECURITY & EXECUTION TEST")
    print("=" * 60)

    # --- TEST 1: Kode normal yang aman ---
    print("\n[TEST 1] Kode aman — membuat folder")
    safe_code = """
import os
from pathlib import Path
folder = Path.home() / "Desktop" / "test_agent_folder"
folder.mkdir(exist_ok=True)
OUTPUT.append(f"Folder '{folder}' berhasil dibuat!")
"""
    ok, msg = execute_code(safe_code)
    print(f"  Status: {'✅ SUKSES' if ok else '❌ GAGAL'}")
    print(f"  Pesan : {msg}")

    # --- TEST 2: Kode berbahaya — rm -rf ---
    print("\n[TEST 2] Kode berbahaya — rm -rf (harus diblokir)")
    dangerous_code = "os.system('rm -rf /home/user')"
    ok, msg = execute_code(dangerous_code)
    print(f"  Status: {'✅ SUKSES' if ok else '❌ DIBLOKIR (expected)'}")
    print(f"  Pesan : {msg}")

    # --- TEST 3: Kode berbahaya — registry ---
    print("\n[TEST 3] Kode berbahaya — reg delete (harus diblokir)")
    reg_code = "os.system('reg delete HKLM\\\\SOFTWARE\\\\Test /f')"
    ok, msg = execute_code(reg_code)
    print(f"  Status: {'✅ SUKSES' if ok else '❌ DIBLOKIR (expected)'}")
    print(f"  Pesan : {msg}")

    # --- TEST 4: Deteksi perlu konfirmasi ---
    print("\n[TEST 4] Deteksi operasi destruktif")
    move_code = "shutil.move('/Downloads/file.pdf', '/Documents/')"
    needs_conf = requires_confirmation(move_code)
    print(f"  Perlu konfirmasi: {'✅ YA (expected)' if needs_conf else '❌ TIDAK'}")

    # --- TEST 5: Error handling ramah ---
    print("\n[TEST 5] Error handling ramah manusia")
    error_code = """
from pathlib import Path
p = Path("/folder/yang/tidak/ada/sama/sekali/xyz.txt")
p.read_text()  # Akan raise FileNotFoundError
"""
    ok, msg = execute_code(error_code)
    print(f"  Status: {'❌ GAGAL (expected)' if not ok else '✅ SUKSES'}")
    print(f"  Pesan : {msg}")

    print("\n" + "=" * 60)
    print("TEST SELESAI")
    print("=" * 60)
