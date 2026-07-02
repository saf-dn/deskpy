"""
FASE 3: core/context_collector.py
========================================
Mengumpulkan konteks lingkungan lokal pengguna untuk dikirim ke
backend agar AI memiliki "awareness" sebelum menulis kode otomatisasi.
"""

import os
import sys
import json
import base64
import io
import platform
import hashlib
import logging
import pyautogui
from PIL import Image
from pathlib import Path
from datetime import datetime
from typing import Optional

logger = logging.getLogger("context_collector")

CONTEXT_DIRECTORIES = {
    "Desktop":   Path.home() / "Desktop",
    "Downloads": Path.home() / "Downloads",
    "Documents": Path.home() / "Documents",
    "Pictures":  Path.home() / "Pictures",
}

RELEVANT_EXTENSIONS = {
    ".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv",
    ".txt", ".py", ".json", ".xml", ".zip", ".rar",
    ".jpg", ".jpeg", ".png", ".mp4", ".mp3",
}

MAX_FILES_PER_DIR = 100


def collect_directory_structure(max_depth: int = 2) -> dict:
    """Membaca struktur direktori standar pengguna secara rekursif."""
    structure = {}
    for dir_name, dir_path in CONTEXT_DIRECTORIES.items():
        if not dir_path.exists():
            structure[dir_name] = []
            continue
        entries = []
        _walk_directory(dir_path, entries, current_depth=0, max_depth=max_depth)
        structure[dir_name] = entries[:MAX_FILES_PER_DIR]
        logger.info(f"[CONTEXT] Dikumpulkan {len(entries)} entri dari '{dir_name}'")
    return structure


def _walk_directory(path: Path, entries: list, current_depth: int, max_depth: int):
    """Rekursif kumpulkan entri dari folder."""
    if current_depth > max_depth:
        return
    try:
        for item in sorted(path.iterdir()):
            if item.name.startswith("."):
                continue
            entry = {
                "name": item.name,
                "path": str(item),
                "type": "folder" if item.is_dir() else "file",
            }
            if item.is_file():
                ext = item.suffix.lower()
                entry["ext"] = ext
                try:
                    entry["size_kb"] = round(item.stat().st_size / 1024, 2)
                    entry["modified"] = datetime.fromtimestamp(
                        item.stat().st_mtime
                    ).strftime("%Y-%m-%d")
                except OSError:
                    entry["size_kb"] = 0
                    entry["modified"] = "unknown"
                if ext in RELEVANT_EXTENSIONS:
                    entries.append(entry)
            elif item.is_dir():
                entry["children_count"] = sum(
                    1 for _ in item.iterdir() if not _.name.startswith(".")
                )
                entries.append(entry)
                _walk_directory(item, entries, current_depth + 1, max_depth)
    except PermissionError:
        logger.warning(f"[CONTEXT] Akses ditolak ke: {path}")


def get_hardware_fingerprint() -> str:
    """
    Menghasilkan ID unik perangkat (SHA-256).
    Digunakan backend untuk Device Locking (1 akun = max 2 perangkat).
    """
    components = [
        platform.node(),
        platform.processor(),
        platform.machine(),
        str(os.cpu_count()),
        platform.system(),
    ]
    if platform.system() == "Windows":
        try:
            import subprocess
            result = subprocess.run(
                ["wmic", "diskdrive", "get", "SerialNumber"],
                capture_output=True, text=True, timeout=3
            )
            serial = result.stdout.strip().split("\n")[-1].strip()
            if serial:
                components.append(serial)
        except Exception:
            pass
    fingerprint_hash = hashlib.sha256("|".join(components).encode()).hexdigest()
    logger.info(f"[FINGERPRINT] Hardware ID: {fingerprint_hash[:16]}...")
    return fingerprint_hash


def build_context_payload(
    user_command: str,
    active_directory: Optional[str] = None,
    include_file_structure: bool = True,
) -> dict:
    """
    Membangun payload konteks lengkap untuk dikirim ke backend.
    Berisi perintah user, info OS, device ID, dan struktur file.
    """
    payload = {
        "command": user_command,
        "timestamp": datetime.now().isoformat(),
        "environment": {
            "os": platform.system(),
            "os_version": platform.version(),
            "os_release": platform.release(),
            "machine": platform.machine(),
            "python_version": sys.version.split(" ")[0],
            "home_directory": str(Path.home()),
            "username": os.getenv("USERNAME") or os.getenv("USER", "unknown"),
        },
        "device_id": get_hardware_fingerprint(),
    }

    # VISION (SCREEN AWARENESS)
    # Jika ada indikasi user ingin AI melihat layar
    keywords = ["layar", "screen", "lihat", "baca ini", "apa ini", "screenshot"]
    if any(k in user_command.lower() for k in keywords):
        try:
            logger.info("[VISION] Menangkap screenshot untuk analisa AI...")
            screenshot = pyautogui.screenshot()
            # Perkecil agar tidak memberatkan payload
            screenshot.thumbnail((1280, 720))
            buffered = io.BytesIO()
            screenshot.save(buffered, format="JPEG", quality=70)
            img_str = base64.b64encode(buffered.getvalue()).decode("utf-8")
            payload["screen_base64"] = img_str
        except Exception as e:
            logger.error(f"[VISION] Gagal menangkap layar: {e}")

    if active_directory:
        active_path = Path(active_directory)
        if active_path.exists() and active_path.is_dir():
            payload["active_directory"] = {
                "path": str(active_path),
                "files": [
                    {"name": f.name, "ext": f.suffix,
                     "size_kb": round(f.stat().st_size / 1024, 2)}
                    for f in active_path.iterdir()
                    if f.is_file() and not f.name.startswith(".")
                ][:50],
            }

    if include_file_structure:
        payload["file_structure"] = collect_directory_structure(max_depth=1)
        payload["file_summary"] = _build_file_summary(payload["file_structure"])

    return payload


def _build_file_summary(structure: dict) -> dict:
    """Ringkasan statistik file untuk dimasukkan ke system prompt AI."""
    summary = {}
    for dir_name, entries in structure.items():
        files = [e for e in entries if e.get("type") == "file"]
        folders = [e for e in entries if e.get("type") == "folder"]
        ext_count: dict = {}
        for f in files:
            ext = f.get("ext", "unknown")
            ext_count[ext] = ext_count.get(ext, 0) + 1
        summary[dir_name] = {
            "total_files": len(files),
            "total_folders": len(folders),
            "extensions": ext_count,
            "recent_files": [
                f["name"] for f in sorted(
                    files, key=lambda x: x.get("modified", ""), reverse=True
                )[:5]
            ],
        }
    return summary


if __name__ == "__main__":
    print("=" * 60)
    print("CONTEXT COLLECTOR TEST")
    print("=" * 60)
    fp = get_hardware_fingerprint()
    print(f"\nDevice ID: {fp[:32]}...")

    payload = build_context_payload(
        user_command="Pindahkan semua file PDF dari Downloads ke Documents/Invoice",
    )
    print(f"OS        : {payload['environment']['os']} {payload['environment']['os_release']}")
    print(f"Username  : {payload['environment']['username']}")
    print("\nFile Summary:")
    for dir_name, stats in payload.get("file_summary", {}).items():
        print(f"  {dir_name}: {stats['total_files']} file, {stats['total_folders']} folder")

    with open("context_sample.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print("\nPayload disimpan ke: context_sample.json")
