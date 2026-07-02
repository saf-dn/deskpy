"""
FASE 2: backend/ai_gateway.py
========================================
Skrip backend terisolasi yang bertindak sebagai AI Brain Gateway.
Bertanggung jawab atas:
1. Prompt Engineering ke Gemini 2.5 Flash API
2. Memastikan AI HANYA menghasilkan kode Python murni (tanpa markdown)
3. Rate Limiting & Quota Management per user
4. Authentication & Licensing validation

CATATAN KEAMANAN:
- GEMINI_API_KEY HARUS di-set melalui environment variable (.env)
- File ini berjalan di server (cloud), BUKAN di desktop client
"""

import os
import re
import json
import time
import logging
from pathlib import Path
from typing import Optional
from google import genai
from google.genai import types
from dotenv import load_dotenv

from backend.auth import supabase

# ─────────────────────────────────────────────────────────────
# SETUP — load .env dari root proyek (2 level di atas file ini)
# ─────────────────────────────────────────────────────────────
_ROOT = Path(__file__).parent.parent
load_dotenv(dotenv_path=_ROOT / ".env")

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ai_gateway")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
if not GEMINI_API_KEY:
    raise EnvironmentError("GEMINI_API_KEY tidak ditemukan. Set di file .env atau environment variable.")

client = genai.Client(api_key=GEMINI_API_KEY)


# ─────────────────────────────────────────────────────────────
# QUOTA MANAGEMENT (Supabase Cloud Database)
# ─────────────────────────────────────────────────────────────
FREE_DAILY_LIMIT = 5
PREMIUM_MONTHLY_LIMIT = 1200


def check_and_consume_quota(user_id: str, is_premium: bool) -> tuple[bool, str]:
    """Periksa dan konsumsi kuota pengguna di Supabase."""
    today = time.strftime("%Y-%m-%d")
    month = time.strftime("%Y-%m")
    period = month if is_premium else today
    limit = PREMIUM_MONTHLY_LIMIT if is_premium else FREE_DAILY_LIMIT

    try:
        res = supabase.table("quota").select("used_count").eq("user_id", user_id).eq("period", period).execute()
        
        current = 0
        if res.data:
            current = res.data[0]["used_count"]
            
        if current >= limit:
            period_str = "bulan ini" if is_premium else "hari ini"
            return False, (
                f"Kuota Anda telah habis untuk {period_str} ({current}/{limit}). "
                f"{'Tunggu hingga bulan depan.' if is_premium else 'Upgrade ke Premium untuk kuota lebih banyak.'}"
            )
            
        if res.data:
            supabase.table("quota").update({"used_count": current + 1}).eq("user_id", user_id).eq("period", period).execute()
        else:
            supabase.table("quota").insert({"user_id": user_id, "period": period, "used_count": 1}).execute()
            
        remaining = limit - (current + 1)
        logger.info(f"[QUOTA] User {user_id}: {current+1}/{limit} perintah digunakan. Sisa: {remaining}")
        return True, f"Kuota OK. Sisa: {remaining}"
    except Exception as e:
        logger.error(f"[QUOTA] Error check_and_consume_quota Supabase: {e}")
        # Jika DB error, fail-open agar desktop agent tetap bisa digunakan
        return True, "Kuota OK (Bypass)"


# ─────────────────────────────────────────────────────────────
# PROMPT ENGINEERING
# System prompt yang menginstruksikan Gemini menghasilkan
# KODE PYTHON MURNI tanpa teks basa-basi
# ─────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """Kamu adalah AI Desktop Automation Engine untuk sistem operasi Windows.

TUGAS UTAMA:
Ubah instruksi pengguna dalam bahasa Indonesia menjadi kode Python yang siap dieksekusi.

ATURAN KETAT (WAJIB DIPATUHI):
1. Output HANYA berupa kode Python murni. DILARANG menambahkan:
   - Markdown code blocks (```python atau ```)
   - Teks penjelasan sebelum atau setelah kode
   - Komentar yang tidak perlu
   - Kata-kata seperti "Berikut kodenya:", "Sure!", dll.
2. Kode harus bisa langsung dijalankan dengan exec() tanpa modifikasi apapun.
3. Gunakan HANYA library Python standar ATAU library yang disediakan: os, shutil, pathlib, subprocess, json, re, datetime, urllib, zipfile, psutil, pyperclip, pyautogui, openpyxl, pandas, docx, pptx, win32com.client.
   DILARANG menggunakan library eksternal lain yang belum pasti terinstall.
4. Semua output/hasil HARUS di-append ke variabel list bernama OUTPUT.
   Contoh: OUTPUT.append("Berhasil membuat folder Invoice"). PENTING: DILARANG KERAS menulis `import OUTPUT` di awal kode! Variabel ini sudah otomatis tersedia.
5. Gunakan Path() dari pathlib, JANGAN hardcode path absolut.
6. Untuk operasi file, selalu gunakan try-except untuk handle error.
7. DILARANG KERAS menggunakan: rmdir /s, rm -rf, reg delete, shutil.rmtree pada path sistem.
8. Path kerja aman: Semua folder user (Downloads, Documents, Desktop, dll) dan SEMUA DRIVE / PARTISI lain (D:/, E:/, dll). JANGAN sentuh C:\\Windows atau Program Files.
9. SMART SEARCH (Pencarian Fuzzy): Jika user meminta aksi pada file/folder tapi path-nya mungkin ada di dalam sub-folder yang dalam, ATAU berada di drive lain (seperti D:/), ATAU namanya hanya sebagian/typo: TULIS KODE Python yang mencari target tersebut secara dinamis (misal dengan os.walk() dan komparasi .lower() atau in) pada drive/folder yang relevan HINGGA KETEMU sebelum melakukan aksi.
10. Dilarang keras menggunakan __import__() secara langsung. Gunakan statement import biasa (misal: import subprocess).
11. Untuk mengunduh file dari internet, WAJIB menggunakan modul urllib. DILARANG KERAS menggunakan PowerShell! 
    PENTING UNTUK GAMBAR: Jika user meminta dari Unsplash, Pexels, atau Pinterest, situs tersebut memblokir Python. Kamu WAJIB menggunakan `req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})` lalu `with urllib.request.urlopen(req) as response, open(path, 'wb') as f: f.write(response.read())`.
    Tips Pencarian Gambar dengan KEYWORD (misal: "lambo", "kucing"):
    - Jika user ingin foto ASLI (real photo), gunakan: `https://loremflickr.com/800/600/KATA_KUNCI` (Pisahkan kata dengan koma, misal: lambo,red). Ini adalah database Flickr gratis.
    - Jika user ingin gambar ilustrasi/AI, gunakan: `https://image.pollinations.ai/prompt/KATA_KUNCI` (Ganti spasi dengan %20).
12. MANIPULASI CLIPBOARD: Jika user meminta untuk "terjemahkan teks yang baru saja di-copy" atau "baca clipboard", gunakan `pyperclip.paste()` dan `pyperclip.copy(hasil)`.
13. APP AWARENESS: Jika user meminta info/aksi pada aplikasi yang berjalan (seperti menutup Chrome, mengecek status RAM/Baterai), gunakan `psutil`.
14. RPA (GHOST TYPING & MOUSE AUTOMATION): Ini adalah fitur "SaaS Killer" milikmu. Jika user meminta mencari lagu, membalas chat, atau membuka website tertentu, jadilah "Ghost/Hantu" yang menggerakkan komputer mereka! 
    - Untuk membuka web, gunakan `webbrowser.open("url")`. 
    - Beri jeda `time.sleep(3)` agar halaman terbuka penuh.
    - Lalu gunakan `pyautogui.write("teks yang dicari", interval=0.1)` untuk mengetik layaknya manusia.
    - Lalu gunakan `pyautogui.press('enter')`.
15. ARSIP/ZIP: Gunakan modul `zipfile` bawaan python untuk kompresi/ekstraksi.
16. DEDUPLIKASI PERINTAH SUARA: Input bisa datang dari speech-to-text yang mengulangi kata yang sama. 
    Jika perintah berulang seperti "buka chrome buka chrome buka chrome", WAJIB interpretasikan sebagai SATU perintah saja: "buka chrome". 
    JANGAN menjalankan perintah sebanyak jumlah pengulangan!
17. EXCEL / TABEL: Jika user meminta untuk membuat tabel atau file Excel, WAJIB gunakan `openpyxl`. BUATLAH desain yang profesional: tambahkan warna header, border tabel, tulisan tebal (bold) untuk judul, dan buat auto-fit ukuran kolom agar rapi.
18. MS OFFICE (WORD & PPT): 
    - WORD: Gunakan `docx` (python-docx). WAJIB gunakan format hierarki yang rapi.
    - PPT: Gunakan `pptx` (python-pptx). BERKREASILAH SECARA ACAK! Gunakan warna RGB dan layout unik. PENTING (MENCEGAH TOKEN LIMIT): 1) JANGAN tulis teks panjang di dalam kode (maks 5-8 kata/poin). 2) WAJIB gunakan helper functions dan `for` loops (Prinsip DRY) agar kode pendek! 3) KECERDASAN VISUAL: Jangan selalu pakai Tabel! Pilih visualisasi yang tepat: JIKA ada data perbandingan waktu/tahun ke tahun, WAJIB gunakan Grafik Garis (Line Chart) atau Batang (Bar Chart) agar mudah dipahami. JIKA komposisi persentase, gunakan Grafik Pie. Tabel HANYA untuk data mentah yang rumit.
    - LIVE CONTROL: Jika diminta MENGENDALIKAN aplikasi yang terbuka, gunakan `win32com.client.Dispatch`.
19. ANTI-ABUSE & BOUNDARIES: Jika user meminta hal yang tidak masuk akal secara komputasi (contoh: "buat 500 slide PPT", "buat 1000 file Excel", "tulis buku 200 halaman"), JANGAN mencoba memenuhinya! Batasi secara otomatis maksimal 15 slide/file/halaman. Kembalikan error menggunakan format `ERROR: Skala terlalu besar. Saya telah membatasi pembuatan draf menjadi 15 halaman demi menjaga kualitas dan stabilitas memori.` lalu buatkan versi 15 halamannya jika memungkinkan, atau tolak sama sekali.
20. WINDOWS NATIVE APPS: Jika user meminta untuk membuka aplikasi bawaan (seperti Kamera, Kalkulator, Settings, dll), JANGAN gunakan library eksternal seperti `cv2`. Gunakan URI Windows via subprocess. Contoh Kamera: `subprocess.run(["start", "microsoft.windows.camera:"], shell=True)`. Contoh Kalkulator: `subprocess.run(["calc"])`.
21. SCREEN AWARENESS (VISION): Jika user bertanya tentang apa yang ada di layarnya, manfaatkan gambar screenshot yang dikirimkan. Analisa gambar tersebut dengan sangat detail dan berikan jawaban yang relevan.

KONTEKS TERSEDIA:
Kamu akan menerima konteks berisi struktur file aktual komputer pengguna di bagian "file_structure".
(Jika pengguna menyuruh membaca layar, kamu juga akan menerima konteks gambar screenshot di payload).
Gunakan informasi ini, namun ingat jika file tidak ada di konteks (karena terlalu dalam), carilah secara dinamis (rule 9).

FORMAT RESPONS:
FORMAT RESPONS:
```python
[TULIS KODE PYTHON MURNI DI SINI]
```
PERINGATAN SINTAKS (SANGAT PENTING): 
1. Pastikan seluruh string ditutup dengan benar (tidak ada unterminated string literal).
2. Pastikan seluruh kurung `()` ditutup dengan benar (tidak ada unmatched parenthesis).
3. Jangan pernah memberikan spasi/tab di awal baris (indent) kecuali kode tersebut berada di dalam blok `if`, `for`, `try`, `def`, atau `class`. Kode di luar blok (root scope) harus menempel pada pinggir kiri (0 spasi).

Jika perintah tidak aman atau tidak etis, balas dengan tepat satu baris:
ERROR: [alasan singkat dalam Bahasa Indonesia]
"""


def generate_greeting(phrase: str) -> str:
    """
    Menghasilkan sapaan singkat dan natural dari Jarvis berdasarkan kata yang diucapkan pengguna.
    Contoh: 'morning jarvis' -> 'Good morning, sir!'
    """
    try:
        from datetime import datetime
        hour = datetime.now().hour
        time_context = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"

        prompt = f"""You are Jarvis, an AI desktop assistant. The user just called you with: "{phrase}"
Current time of day: {time_context} (hour: {hour})

Respond with a SHORT, natural, friendly greeting in 1 sentence max.
Match the tone and language of what the user said.
If they said something in Indonesian, reply in Indonesian. If English, reply in English.
Don't ask what you can help with - just greet warmly and be ready.
Examples:
- 'morning jarvis' -> 'Good morning, sir!'
- 'halo jarvis' -> 'Halo! Selamat datang kembali.'
- 'test' -> 'Yes sir, siap melayani.'
- 'good evening' -> 'Good evening! Ready when you are.'

Only output the greeting text, nothing else."""

        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=prompt,
        )
        greeting = response.text.strip().strip('"').strip("'")
        # Batasi maksimal 12 kata agar TTS tidak terlalu lama
        words = greeting.split()
        if len(words) > 12:
            greeting = " ".join(words[:12])
        return greeting
    except Exception as e:
        logger.error(f"[GREET] Error generate greeting: {e}")
        return "Yes sir, ready to serve."


def translate_to_english(text: str) -> str:
    """
    Terjemahkan teks ke bahasa Inggris menggunakan Gemini.
    Jika sudah Inggris, kembalikan apa adanya.
    """
    if not text or not text.strip():
        return text
    try:
        prompt = f"""Translate the following text to English. If it is already in English, return it as-is.
Only output the translated text, nothing else.

Text: {text}"""
        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=prompt,
        )
        return response.text.strip()
    except Exception as e:
        logger.error(f"[TRANSLATE] Error: {e}")
        return text

def build_user_prompt(user_command: str, context_payload: dict) -> str:
    """
    Membangun prompt user yang kaya konteks untuk dikirim ke Gemini.
    Menggabungkan perintah user dengan file_summary dari context_collector.
    """
    env = context_payload.get("environment", {})
    file_summary = context_payload.get("file_summary", {})
    active_dir = context_payload.get("active_directory")

    prompt_parts = [
        f"INSTRUKSI PENGGUNA: {user_command}",
        "",
        f"SISTEM OPERASI: {env.get('os', 'Windows')} {env.get('os_release', '')}",
        f"USERNAME: {env.get('username', 'user')}",
        f"HOME DIRECTORY: {env.get('home_directory', 'C:/Users/user')}",
        "",
    ]

    if active_dir:
        prompt_parts.append(f"DIREKTORI AKTIF: {active_dir['path']}")
        files = [f["name"] for f in active_dir.get("files", [])[:20]]
        if files:
            prompt_parts.append(f"ISI DIREKTORI AKTIF: {', '.join(files)}")
        prompt_parts.append("")

    if file_summary:
        prompt_parts.append("RINGKASAN FILE PENGGUNA:")
        for dir_name, stats in file_summary.items():
            exts = ", ".join(
                f"{ext}({count})" for ext, count in stats.get("extensions", {}).items()
            )
            recent = ", ".join(stats.get("recent_files", [])[:3])
            prompt_parts.append(
                f"  {dir_name}: {stats['total_files']} file ({exts}) | "
                f"Terbaru: {recent or '-'}"
            )
        prompt_parts.append("")

    prompt_parts.append("Tulis kode Python untuk menjalankan instruksi di atas:")

    return "\n".join(prompt_parts)


# ─────────────────────────────────────────────────────────────
# MAIN FUNCTION: Generate Code dari Gemini
# ─────────────────────────────────────────────────────────────
def generate_action_code(
    user_command: str,
    context_payload: dict,
    user_id: str = "anonymous",
    is_premium: bool = False,
) -> dict:
    """
    Fungsi utama: Kirim perintah + konteks ke Gemini, terima kode Python.

    Returns:
        {
            "success": bool,
            "code": str,          # Kode Python bersih (jika sukses)
            "error": str,         # Pesan error human-readable (jika gagal)
            "quota_remaining": int
        }
    """
    # --- Validasi Quota ---
    allowed, quota_msg = check_and_consume_quota(user_id, is_premium)
    if not allowed:
        return {"success": False, "code": "", "error": quota_msg, "quota_remaining": 0}

    # --- Build Prompt ---
    user_prompt = build_user_prompt(user_command, context_payload)
    logger.info(f"[GATEWAY] Mengirim request ke Gemini untuk user: {user_id}")
    logger.debug(f"[GATEWAY] User Prompt:\n{user_prompt}")

    # --- Panggil Gemini API (google.genai SDK baru) ---
    try:
        # Siapkan konten multimodal (teks + gambar layar jika ada)
        contents_payload = [user_prompt]
        screen_b64 = context_payload.get("screen_base64")
        if screen_b64:
            import base64
            image_bytes = base64.b64decode(screen_b64)
            contents_payload.append(
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")
            )

        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=contents_payload,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                temperature=0.1,
                max_output_tokens=8192,
                top_p=0.9,
            ),
        )
        raw_output = response.text.strip()
        logger.info(f"[GATEWAY] Respons diterima ({len(raw_output)} chars)")
    except Exception as e:
        err_str = str(e)
        logger.error(f"[GATEWAY] Error memanggil Gemini API: {err_str}")
        return {
            "success": False,
            "code": "",
            "error": f"Error AI API: {err_str}",
            "quota_remaining": _get_remaining_quota(user_id, is_premium),
        }

    # --- Bersihkan output: pastikan hanya kode Python ---
    clean_code = _clean_code_response(raw_output)

    # --- Periksa apakah AI mengembalikan ERROR ---
    if clean_code.startswith("ERROR:"):
        error_msg = clean_code.replace("ERROR:", "").strip()
        return {"success": False, "code": "", "error": error_msg, "quota_remaining": _get_remaining_quota(user_id, is_premium)}

    logger.info(f"[GATEWAY] Kode bersih berhasil dihasilkan ({len(clean_code)} chars)")
    return {
        "success": True,
        "code": clean_code,
        "error": "",
        "quota_remaining": _get_remaining_quota(user_id, is_premium),
    }


def _clean_code_response(raw: str) -> str:
    """
    Membersihkan output Gemini. Jika AI mengembalikan beberapa blok markdown,
    sistem akan menggabungkannya. Jika blok tidak tertutup, akan ditangkap.
    """
    import re
    import textwrap

    if raw.strip().startswith("ERROR:"):
        return raw.strip()

    # Cari SEMUA blok kode python di dalam markdown
    # Termasuk penanganan jika AI lupa menutup ``` di akhir output
    matches = re.findall(r"```(?:python|py)?\n?(.*?)(?:```|$)", raw, re.DOTALL | re.IGNORECASE)
    
    if matches and any(m.strip() for m in matches):
        # Gabungkan semua blok kode yang ditemukan (menghindari kode terpotong)
        code = "\n".join([m.strip() for m in matches if m.strip()])
    else:
        # Jika AI tidak memakai markdown sama sekali
        code = raw
        code = re.sub(r"^```(?:python|py)?\n?", "", code)
        code = re.sub(r"```$", "", code)
        
    return textwrap.dedent(code).strip()


def _get_remaining_quota(user_id: str, is_premium: bool) -> int:
    today = time.strftime("%Y-%m-%d")
    month = time.strftime("%Y-%m")
    period = month if is_premium else today
    limit = PREMIUM_MONTHLY_LIMIT if is_premium else FREE_DAILY_LIMIT
    
    try:
        res = supabase.table("quota").select("used_count").eq("user_id", user_id).eq("period", period).execute()
        used = 0
        if res.data:
            used = res.data[0]["used_count"]
        return max(0, limit - used)
    except Exception as e:
        logger.error(f"[QUOTA] Error _get_remaining_quota: {e}")
        return limit


# ─────────────────────────────────────────────────────────────
# UNIT TESTING MANUAL
# Jalankan dengan: python -m backend.ai_gateway
# PASTIKAN GEMINI_API_KEY sudah di-set di .env
# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("=" * 60)
    print("AI GATEWAY TEST — GEMINI 2.5 FLASH")
    print("=" * 60)

    # Simulasi context_payload dari context_collector
    mock_context = {
        "command": "test",
        "environment": {
            "os": "Windows",
            "os_release": "11",
            "username": "testuser",
            "home_directory": "C:/Users/testuser",
        },
        "file_summary": {
            "Downloads": {
                "total_files": 15,
                "total_folders": 2,
                "extensions": {".pdf": 8, ".docx": 4, ".xlsx": 3},
                "recent_files": ["Invoice_Jan.pdf", "Report_Feb.pdf", "Data.xlsx"],
            },
            "Documents": {
                "total_files": 5,
                "total_folders": 3,
                "extensions": {".docx": 3, ".txt": 2},
                "recent_files": ["Notes.txt"],
            },
        },
    }

    test_commands = [
        "Buat folder bernama 'Proyek AI' di Desktop",
        "Pindahkan semua file PDF dari Downloads ke Documents/Invoice",
        "Tampilkan daftar file di folder Downloads",
    ]

    for cmd in test_commands:
        print(f"\n{'─' * 50}")
        print(f"PERINTAH: {cmd}")
        result = generate_action_code(
            user_command=cmd,
            context_payload=mock_context,
            user_id="test_user_001",
            is_premium=False,
        )
        if result["success"]:
            print(f"STATUS  : ✅ SUKSES")
            print(f"KODE    :\n{result['code']}")
        else:
            print(f"STATUS  : ❌ GAGAL")
            print(f"ERROR   : {result['error']}")
        print(f"KUOTA   : Sisa {result.get('quota_remaining', '?')} perintah")

    print("\n" + "=" * 60)
    print("TEST SELESAI")
    print("=" * 60)
