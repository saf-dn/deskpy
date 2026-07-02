"""
core/voice_recorder.py
========================================
Modul Voice Activity Detection (VAD) untuk JARVIS Mode.
Merekam audio secara otomatis dan berhenti saat pengguna diam.
"""

import io
import time
import logging
import threading
import numpy as np

logger = logging.getLogger("voice_recorder")

try:
    import sounddevice as sd
    import scipy.io.wavfile as wavfile
    AUDIO_AVAILABLE = True
except ImportError:
    AUDIO_AVAILABLE = False
    logger.warning("[VOICE] sounddevice/scipy tidak tersedia. Voice command dinonaktifkan.")

SAMPLE_RATE = 16000      # 16kHz — optimal untuk Whisper STT
CHANNELS = 1             # Mono
MAX_RECORD_SECONDS = 60  # Batas rekam maksimal (fallback)
VAD_THRESHOLD = 800      # Batas RMS untuk deteksi suara manusia
VAD_SILENCE_SECONDS = 6  # Durasi diam sebelum rekaman otomatis berhenti


class VoiceRecorder:
    """
    Merekam audio dengan Voice Activity Detection (VAD).
    Berhenti otomatis setelah pengguna diam selama VAD_SILENCE_SECONDS.
    Thread-safe, tidak memblokir UI.
    """

    def __init__(self, on_recording_start=None, on_recording_stop=None):
        self.on_recording_start = on_recording_start
        self.on_recording_stop = on_recording_stop
        self._is_recording = False
        self._stopped_by_user = False
        self._frames = []
        self._record_thread = None

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def is_available(self) -> bool:
        if not AUDIO_AVAILABLE:
            return False
        try:
            return any(d['max_input_channels'] > 0 for d in sd.query_devices())
        except Exception:
            return False

    def start_recording(self):
        """Mulai merekam audio di background thread."""
        if self._is_recording or not AUDIO_AVAILABLE:
            return

        self._is_recording = True
        self._stopped_by_user = False
        self._frames = []

        if self.on_recording_start:
            self.on_recording_start()

        self._record_thread = threading.Thread(target=self._record_worker, daemon=True)
        self._record_thread.start()
        logger.info("[VOICE] Mulai merekam...")

    def stop_recording(self) -> bytes:
        """Hentikan rekaman dan kembalikan audio sebagai bytes WAV."""
        if not self._is_recording:
            return b""

        self._is_recording = False
        self._stopped_by_user = True

        if self._record_thread:
            self._record_thread.join(timeout=2.0)

        if not self._frames:
            return b""

        wav_bytes = self._frames_to_wav(self._frames)
        logger.info(f"[VOICE] Rekaman selesai: {len(wav_bytes) / 1024:.1f} KB")

        if self.on_recording_stop:
            self.on_recording_stop(wav_bytes)

        return wav_bytes

    def _record_worker(self):
        """Worker thread: rekam audio dan deteksi suara secara VAD."""
        try:
            start_time = time.time()
            has_spoken = False
            silence_duration = 0.0

            with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16") as stream:
                while self._is_recording:
                    chunk, _ = stream.read(int(SAMPLE_RATE * 0.1))
                    self._frames.append(chunk.copy())

                    rms = np.sqrt(np.mean(chunk.astype(np.float32) ** 2))

                    if rms > VAD_THRESHOLD:
                        has_spoken = True
                        silence_duration = 0.0
                    else:
                        silence_duration += 0.1

                    # Berhenti jika diam selama VAD_SILENCE_SECONDS berturut-turut
                    if silence_duration >= VAD_SILENCE_SECONDS:
                        if has_spoken:
                            logger.info("[VOICE] Jeda diam terdeteksi. Mengirim perintah...")
                        else:
                            logger.info("[VOICE] Tidak ada suara. Rekaman dibatalkan.")
                            self._frames = []
                        self._is_recording = False
                        break

                    # Fallback keamanan
                    if time.time() - start_time > MAX_RECORD_SECONDS:
                        logger.warning("[VOICE] Batas waktu maksimal. Berhenti.")
                        self._is_recording = False
                        break

        except Exception as e:
            logger.error(f"[VOICE] Error saat merekam: {e}")
            self._is_recording = False
        finally:
            # Selalu panggil callback agar UI (tombol mic) reset
            if not self._stopped_by_user:
                wav_bytes = self._frames_to_wav(self._frames) if self._frames else b""
                if wav_bytes:
                    logger.info(f"[VOICE] Auto-stop. Kirim audio {len(wav_bytes)/1024:.1f} KB")
                if self.on_recording_stop:
                    self.on_recording_stop(wav_bytes)

    def _frames_to_wav(self, frames: list) -> bytes:
        """Konversi list numpy array ke bytes WAV."""
        try:
            audio_data = np.concatenate(frames, axis=0)
            buf = io.BytesIO()
            wavfile.write(buf, SAMPLE_RATE, audio_data)
            return buf.getvalue()
        except Exception as e:
            logger.error(f"[VOICE] Gagal konversi WAV: {e}")
            return b""


# ─────────────────────────────────────────────────────────────
# Transkripsi via Groq Whisper API
# ─────────────────────────────────────────────────────────────
def transcribe_audio(wav_bytes: bytes, groq_api_key: str = None) -> tuple[bool, str]:
    """Kirim audio WAV ke Groq Whisper untuk transkripsi."""
    import os
    import httpx

    api_key = groq_api_key or os.getenv("GROQ_API_KEY")
    if not api_key:
        return False, "GROQ_API_KEY tidak ditemukan."
    if not wav_bytes:
        return False, "Audio kosong."

    try:
        files = {
            "file": ("audio.wav", wav_bytes, "audio/wav"),
            "model": (None, "whisper-large-v3"),
            "language": (None, "id"),
            "response_format": (None, "json"),
        }
        headers = {"Authorization": f"Bearer {api_key}"}

        with httpx.Client(timeout=30.0) as client:
            response = client.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=headers,
                files=files,
            )

        if response.status_code == 200:
            text = response.json().get("text", "").strip()

            # Filter halusinasi umum model Whisper
            hallucinations = {"terima kasih telah menonton", "thanks for watching", "terimakasih", "terima kasih"}
            if text.lower().strip(".!?, ") in hallucinations:
                logger.warning(f"[VOICE] Halusinasi Whisper diabaikan: '{text}'")
                return False, "Suara tidak terdengar jelas."

            logger.info(f"[VOICE] Transkripsi: '{text}'")
            return True, text
        else:
            logger.error(f"[VOICE] Groq error {response.status_code}: {response.text}")
            return False, "Transkripsi gagal. Coba lagi."

    except httpx.TimeoutException:
        return False, "Waktu habis menghubungi server. Coba lagi."
    except Exception as e:
        logger.error(f"[VOICE] Transkripsi error: {e}")
        return False, "Terjadi kesalahan saat memproses suara."
