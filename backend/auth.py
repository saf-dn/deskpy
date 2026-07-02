"""
backend/auth.py
========================================
Modul autentikasi & lisensi pengguna.
Menangani: JWT token, validasi akun, device locking.

Di production: ganti _MOCK_USERS dengan query Supabase.
"""

import os
import uuid
import re
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from dotenv import load_dotenv

from supabase import create_client, Client

load_dotenv()
logger = logging.getLogger("auth")

JWT_SECRET = os.getenv("JWT_SECRET", "CHANGE_THIS_IN_PRODUCTION_USE_RANDOM_256BIT")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = 24 * 7  # Token berlaku 7 hari

# ─────────────────────────────────────────────────────────────
# SUPABASE DATABASE CLIENT
# ─────────────────────────────────────────────────────────────
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise EnvironmentError("SUPABASE_URL dan SUPABASE_KEY harus di-set di file .env")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


# ─────────────────────────────────────────────────────────────
# FUNGSI: Registrasi User Baru
# ─────────────────────────────────────────────────────────────
def register_user(email: str, password: str) -> tuple[bool, str, dict]:
    """Daftarkan user baru ke Supabase database."""
    email = email.strip().lower()
    if not re.match(r'^[\w.+-]+@[\w-]+\.[\w.]+$', email):
        return False, "Format email tidak valid.", {}
    if len(password) < 6:
        return False, "Password minimal 6 karakter.", {}

    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    
    try:
        # Cek duplikat
        res = supabase.table("users").select("id").eq("email", email).execute()
        if len(res.data) > 0:
            return False, "Email sudah terdaftar. Silakan login.", {}
            
        new_user = {
            "email": email,
            "password_hash": pw_hash,
            "plan": "free",
            "max_devices": 2,
            "devices": []
        }
        res = supabase.table("users").insert(new_user).execute()
        if not res.data:
            return False, "Gagal membuat akun.", {}
            
        user_data = res.data[0]
        user_data["user_id"] = user_data["id"] # Alias untuk kompatibilitas
        logger.info(f"[AUTH] User baru terdaftar di Supabase: {email}")
        return True, "Registrasi berhasil! Silakan login.", user_data
    except Exception as e:
        logger.error(f"[AUTH] Error register Supabase: {e}")
        return False, f"Gagal mendaftar: {e}", {}


# ─────────────────────────────────────────────────────────────
# FUNGSI: Login & Token
# ─────────────────────────────────────────────────────────────
def authenticate_user(email: str, password: str) -> Optional[dict]:
    """Validasi login melalui Supabase database."""
    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    try:
        res = supabase.table("users").select("*").eq("email", email.strip().lower()).execute()
        if not res.data:
            return None
        user = res.data[0]
        if user["password_hash"] != pw_hash:
            return None
            
        user["user_id"] = user["id"]
        return user
    except Exception as e:
        logger.error(f"[AUTH] Error login Supabase: {e}")
        return None


def create_access_token(user_id: str, email: str, plan: str) -> str:
    """Buat JWT token untuk sesi pengguna."""
    payload = {
        "sub": user_id,
        "email": email,
        "plan": plan,
        "iat": datetime.now(timezone.utc),
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRE_HOURS),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    """Decode dan validasi JWT token. Returns payload atau None jika invalid/expired."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except jwt.ExpiredSignatureError:
        logger.warning("[AUTH] Token expired.")
        return None
    except jwt.InvalidTokenError as e:
        logger.warning(f"[AUTH] Token invalid: {e}")
        return None


# ─────────────────────────────────────────────────────────────
# FUNGSI: Device Locking
# ─────────────────────────────────────────────────────────────
def register_device(user_id: str, device_id: str) -> tuple[bool, str]:
    """Daftarkan device ke Supabase users table."""
    try:
        res = supabase.table("users").select("devices, max_devices").eq("id", user_id).execute()
        if not res.data:
            return False, "User tidak ditemukan."
            
        user = res.data[0]
        devices = user.get("devices") or []
        max_devices = user.get("max_devices", 2)
        
        if device_id in devices:
            return True, "Device sudah terdaftar."
            
        if len(devices) >= max_devices:
            return False, f"Batas perangkat tercapai ({max_devices} perangkat)."
            
        devices.append(device_id)
        supabase.table("users").update({"devices": devices}).eq("id", user_id).execute()
        logger.info(f"[AUTH] Device {device_id[:8]}... terdaftar untuk user {user_id}")
        return True, "Perangkat berhasil didaftarkan."
    except Exception as e:
        logger.error(f"[AUTH] Error register_device Supabase: {e}")
        return False, "Gagal mendaftarkan perangkat. Coba lagi."


def is_device_authorized(user_id: str, device_id: str) -> bool:
    """Periksa apakah device sudah terdaftar via Supabase."""
    try:
        res = supabase.table("users").select("devices, max_devices").eq("id", user_id).execute()
        if not res.data:
            return False
            
        user = res.data[0]
        devices = user.get("devices") or []
        
        if device_id in devices:
            return True
            
        # Jika belum terdaftar tapi slot masih ada, auto-register
        if len(devices) < user.get("max_devices", 2):
            ok, _ = register_device(user_id, device_id)
            return ok
            
        return False
    except Exception as e:
        logger.error(f"[AUTH] Error is_device_authorized Supabase: {e}")
        # Jika database offline sementara, tapi JWT sudah terverifikasi di layer sebelumnya,
        # fail-open agar desktop agent tidak mogok.
        return True
