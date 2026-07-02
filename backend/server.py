"""
backend/server.py
========================================
FastAPI REST Server — AI Brain Gateway

Endpoint tersedia:
  POST /api/auth/login         → Login, dapat JWT token
  GET  /api/auth/me            → Info user dari token
  POST /api/action             → Kirim perintah, dapat kode Python
  GET  /api/quota              → Sisa kuota user
  POST /api/voice/transcribe   → Transkripsi audio WAV via Groq Whisper

CARA MENJALANKAN (dari folder root proyek):
  uvicorn backend.server:app --host 0.0.0.0 --port 8000 --reload
"""

import logging
from typing import Optional

from fastapi import FastAPI, HTTPException, Depends, UploadFile, File, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr

from backend.auth import (
    authenticate_user, create_access_token,
    decode_token, is_device_authorized, register_device,
    register_user,
)
from backend.ai_gateway import generate_action_code, _get_remaining_quota, generate_greeting, translate_to_english

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("server")

# ─────────────────────────────────────────────────────────────
# APP INIT
# ─────────────────────────────────────────────────────────────
app = FastAPI(
    title="AI Desktop Agent — Backend API",
    description="Cloud Gatekeeper untuk AI Desktop Automation Agent SaaS",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # Batasi ke domain spesifik di production
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────────────────────────────────────────
# SCHEMAS (Pydantic Models)
# ─────────────────────────────────────────────────────────────
class LoginRequest(BaseModel):
    email: str
    password: str
    device_id: str


class RegisterRequest(BaseModel):
    email: str
    password: str
    confirm_password: str
    device_id: str


class ActionRequest(BaseModel):
    command: str
    context_payload: dict
    device_id: str


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    plan: str
    quota_remaining: int


class ActionResponse(BaseModel):
    success: bool
    code: str = ""
    error: str = ""
    quota_remaining: int = 0
    requires_confirmation: bool = False


# ─────────────────────────────────────────────────────────────
# DEPENDENCY: Ekstrak & Validasi Token dari Header
# ─────────────────────────────────────────────────────────────
async def get_current_user(authorization: str = Header(...)):
    """Dependency untuk endpoint yang butuh autentikasi."""
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Format token tidak valid. Gunakan: Bearer <token>")

    token = authorization.replace("Bearer ", "")
    payload = decode_token(token)

    if not payload:
        raise HTTPException(status_code=401, detail="Token tidak valid atau sudah kedaluwarsa. Silakan login ulang.")

    return payload


# ─────────────────────────────────────────────────────────────
# ENDPOINT: Auth
# ─────────────────────────────────────────────────────────────
@app.post("/api/auth/register", response_model=LoginResponse, tags=["Auth"])
async def register(body: RegisterRequest):
    """Daftarkan akun baru. Otomatis login setelah berhasil daftar (plan: free)."""
    # Validasi password match
    if body.password != body.confirm_password:
        raise HTTPException(status_code=400, detail="Password dan konfirmasi password tidak cocok.")

    # Daftarkan user
    ok, msg, user = register_user(body.email, body.password)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)

    # Auto-login: daftarkan device dan buat token langsung
    register_device(user["user_id"], body.device_id)
    token = create_access_token(
        user_id=user["user_id"],
        email=body.email,
        plan="free",
    )
    logger.info(f"[AUTH] Registrasi + auto-login: {body.email}")
    return LoginResponse(access_token=token, plan="free", quota_remaining=5)


@app.post("/api/auth/login", response_model=LoginResponse, tags=["Auth"])
async def login(body: LoginRequest):
    """Login pengguna, validasi kredensial, daftarkan device, kembalikan JWT token."""
    user = authenticate_user(body.email, body.password)
    if not user:
        raise HTTPException(status_code=401, detail="Email atau password salah.")

    # Device locking
    allowed, msg = register_device(user["user_id"], body.device_id)
    if not allowed:
        raise HTTPException(status_code=403, detail=msg)

    token = create_access_token(
        user_id=user["user_id"],
        email=body.email,
        plan=user["plan"],
    )

    is_premium = user["plan"] == "premium"
    remaining = _get_remaining_quota(user["user_id"], is_premium)

    logger.info(f"[AUTH] Login berhasil: {body.email} ({user['plan']})")
    return LoginResponse(
        access_token=token,
        plan=user["plan"],
        quota_remaining=remaining,
    )


@app.get("/api/auth/me", tags=["Auth"])
async def get_me(current_user: dict = Depends(get_current_user)):
    """Kembalikan info user dari JWT token."""
    return {
        "user_id": current_user["sub"],
        "email": current_user["email"],
        "plan": current_user["plan"],
    }


# ─────────────────────────────────────────────────────────────
# ENDPOINT: Action (Inti aplikasi)
# ─────────────────────────────────────────────────────────────
@app.post("/api/action", response_model=ActionResponse, tags=["Action"])
async def process_action(
    body: ActionRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Endpoint utama: Terima perintah + konteks, kembalikan kode Python dari Gemini.
    
    Flow:
    1. Validasi token & device
    2. Cek kuota
    3. Kirim ke Gemini via ai_gateway
    4. Kembalikan kode Python bersih
    """
    user_id = current_user["sub"]
    is_premium = current_user["plan"] == "premium"

    # Validasi device
    if not is_device_authorized(user_id, body.device_id):
        raise HTTPException(
            status_code=403,
            detail="Perangkat ini tidak terdaftar pada akun Anda."
        )

    # Cek premium untuk voice (jika command hasil transkripsi)
    if body.context_payload.get("source") == "voice" and not is_premium:
        raise HTTPException(
            status_code=403,
            detail="Voice Command hanya tersedia untuk pengguna Premium. Upgrade sekarang!"
        )

    logger.info(f"[ACTION] User {user_id} | CMD: '{body.command[:60]}...'")

    # Generate kode via Gemini
    result = generate_action_code(
        user_command=body.command,
        context_payload=body.context_payload,
        user_id=user_id,
        is_premium=is_premium,
    )

    # Deteksi apakah kode perlu konfirmasi (destructive ops)
    needs_confirm = False
    if result["success"] and result["code"]:
        from core.executor import requires_confirmation
        needs_confirm = requires_confirmation(result["code"])

    return ActionResponse(
        success=result["success"],
        code=result.get("code", ""),
        error=result.get("error", ""),
        quota_remaining=result.get("quota_remaining", 0),
        requires_confirmation=needs_confirm,
    )


# ─────────────────────────────────────────────────────────────
# ENDPOINT: Quota
# ─────────────────────────────────────────────────────────────
@app.get("/api/quota", tags=["Quota"])
async def get_quota(current_user: dict = Depends(get_current_user)):
    """Kembalikan sisa kuota perintah pengguna."""
    user_id = current_user["sub"]
    is_premium = current_user["plan"] == "premium"
    remaining = _get_remaining_quota(user_id, is_premium)
    limit = 2000 if is_premium else 5
    period = "bulan ini" if is_premium else "hari ini"

    return {
        "plan": current_user["plan"],
        "quota_remaining": remaining,
        "quota_limit": limit,
        "period": period,
        "display": f"{limit - remaining}/{limit} {period}",
    }


# ─────────────────────────────────────────────────────────────
# ENDPOINT: Voice Transcription (Premium Only)
# ─────────────────────────────────────────────────────────────
@app.post("/api/voice/transcribe", tags=["Voice"])
async def transcribe_voice(
    audio: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """
    Terima file audio WAV dari client, transkripsi via Groq Whisper.
    Hanya untuk pengguna Premium.
    """
    if current_user["plan"] != "premium":
        raise HTTPException(
            status_code=403,
            detail="Voice Command hanya tersedia untuk pengguna Premium. Upgrade sekarang!"
        )

    wav_bytes = await audio.read()
    if not wav_bytes:
        raise HTTPException(status_code=400, detail="File audio kosong.")

    from core.voice_recorder import transcribe_audio
    success, text = transcribe_audio(wav_bytes)

    if not success:
        raise HTTPException(status_code=500, detail=text)

    logger.info(f"[VOICE] Transkripsi untuk {current_user['email']}: '{text[:60]}'")
    return {"success": True, "text": text}

# ─────────────────────────────────────────────────────────────
# ENDPOINT: Dynamic Wake Greeting
# ─────────────────────────────────────────────────────────────
class GreetRequest(BaseModel):
    phrase: str

@app.post("/api/greet", tags=["Voice"])
async def greet_user(req: GreetRequest):
    """Generate dynamic greeting from Jarvis based on wake phrase."""
    greeting = generate_greeting(req.phrase)
    return {"greeting": greeting}


# ─────────────────────────────────────────────────────────────
# ENDPOINT: Translate to English (for TTS)
# ─────────────────────────────────────────────────────────────
class TranslateRequest(BaseModel):
    text: str

@app.post("/api/translate", tags=["Voice"])
async def translate_text(req: TranslateRequest):
    """Translate any text to English for TTS narration."""
    result = translate_to_english(req.text)
    return {"text": result}


# ─────────────────────────────────────────────────────────────
# HEALTH CHECK
# ─────────────────────────────────────────────────────────────
@app.get("/", tags=["Health"])
async def root():
    return {"status": "online", "service": "AI Desktop Agent Backend", "version": "1.0.0"}


@app.get("/health", tags=["Health"])
async def health():
    return {"status": "healthy"}
