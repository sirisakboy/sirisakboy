# -*- coding: utf-8 -*-
"""Working optional media tools; network services require explicit opt-in."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Any

import config as C
import public_ai
import public_image
import text_to_audio

WHISPER_BIN_ENV = "AI_AGAIN_WHISPER_BIN"
WHISPER_MODEL_ENV = "AI_AGAIN_WHISPER_MODEL"
MAX_AUDIO_BYTES = 50 * 1024 * 1024
MAX_TRANSCRIPT_CHARS = 20_000
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm"}


def draw_image(prompt: str, style: str = "realistic") -> dict:
    """Generate one SFW image on AI Horde only after explicit image opt-in."""
    return public_image.generate(prompt, style=style)


def _title_ideas(topic: str) -> list[str]:
    short = C.one_line(topic, 28)
    return [f"คิดถึง{short}", f"{short}ในใจ", f"ฮักแท้ที่{short}", f"บ่ลืม{short}"]


def _local_song(topic: str) -> str:
    """Compose a complete, deterministic lyric draft offline; no model or network required."""
    short = C.one_line(topic, 34)
    return "\n".join([
        "[Verse 1]",
        f"ไฟหน้าร้านยังส่องทางในคืนที่ยาวนาน",
        f"เรื่อง{short}ยังอยู่ในใจ บ่เคยจางหาย",
        "เสียงเครื่องยนต์ค่อย ๆ เบาลงเมื่อฟ้าสาง",
        "แต่ความหวังยังเดินเคียงข้างคนสู้ไกล",
        "",
        "[Chorus]",
        f"{short}เอ๋ย ขอให้ฟังเสียงหัวใจ",
        "แม้ทางจะไกล พี่ก็ยังบ่ถอยหนี",
        "เหนื่อยก็พัก แล้วค่อยเริ่มใหม่อีกที",
        "มีฝันเป็นไฟนำทางให้เฮาก้าวไป",
        "",
        "[Verse 2]",
        "สองมือเปื้อนงาน แต่ใจยังมีความหมาย",
        "เก็บทุกบทเรียนไว้เป็นแรงในวันใหม่",
        "ถ้าล้มก็ลุก ปัดฝุ่นแล้วลองอีกครั้ง",
        "คนธรรมดาก็สร้างทางของตัวเองได้",
        "",
        "[Bridge]",
        "หากคืนนี้มืดมน อย่าลืมว่าเช้าจะมา",
        "เสียงแคนไกล ๆ ยังปลอบใจคนเดินทาง",
        "",
        "[Chorus]",
        f"{short}เอ๋ย ขอให้ฟังเสียงหัวใจ",
        "แม้ทางจะไกล พี่ก็ยังบ่ถอยหนี",
        "เหนื่อยก็พัก แล้วค่อยเริ่มใหม่อีกที",
        "มีฝันเป็นไฟนำทางให้เฮาก้าวไป",
        "",
        "[Outro]",
        "ไฟหน้าร้านยังส่องทาง… เฮายังไปต่อ",
    ])


def make_music(prompt: str, genre: str = "ลูกทุ่งอีสาน", mood: str = "ให้กำลังใจ") -> dict:
    """Return a complete lyric draft, locally by default or via opted-in public AI.

    This creates text lyrics and arrangement guidance, not a sung recording or audio file.
    """
    topic = C.one_line(str(prompt or "").strip(), 34)
    if not topic:
        return {"ok": False, "status": "empty", "message": "ยังไม่ได้บอกว่าจะแต่งเพลงเรื่องอะไรครับพี่"}

    if public_ai.is_enabled():
        request = (
            f"เขียนเนื้อเพลงไทยต้นฉบับเต็มเพลง เรื่อง {topic} แนวลูกทุ่งอีสาน "
            "แบ่ง Verse, Hook, Verse 2, Bridge, Outro และห้ามยืมเนื้อเพลงเดิม"
        )
        generated = public_ai.ask(request)
        if generated.get("status") == "found":
            return {
                "ok": True,
                "status": "generated",
                "message": "ได้เนื้อเพลงจาก AI Horde แล้ว (เป็นงานสร้างสรรค์; ตรวจแก้ก่อนเผยแพร่)",
                "lyrics": generated["answer"],
                "model": generated.get("model", ""),
                "title_ideas": _title_ideas(topic),
                "genre": genre,
                "mood": mood,
                "saved": False,
            }

    return {
        "ok": True,
        "status": "local_draft",
        "message": "ได้ร่างเนื้อเพลงเต็มจากตัวสร้างในเครื่อง (ไม่ใช้เน็ต; ยังไม่ได้สร้างเสียงเพลง)",
        "lyrics": _local_song(topic),
        "title_ideas": _title_ideas(topic),
        "genre": genre,
        "mood": mood,
        "saved": False,
    }


def facebook_readiness() -> dict:
    """Customer-message ingestion remains deliberately disabled for privacy."""
    return {
        "ok": True,
        "status": "disabled_by_privacy_policy",
        "message": "ปิดการรับ/เก็บข้อความลูกค้า — RCMB เก็บเฉพาะความรู้ของเจ้าของ",
    }


def _whisper_executable() -> str:
    configured = os.environ.get(WHISPER_BIN_ENV, "").strip()
    candidate = configured or "whisper-cli"
    if os.path.sep in candidate:
        full = os.path.abspath(os.path.expanduser(candidate))
        return full if os.path.isfile(full) and os.access(full, os.X_OK) else ""
    return shutil.which(candidate) or ""


def voice_readiness() -> dict:
    """Check whisper.cpp/model and report partial readiness when ffmpeg is missing."""
    executable = _whisper_executable()
    model = os.path.abspath(os.path.expanduser(os.environ.get(WHISPER_MODEL_ENV, "").strip())) if os.environ.get(WHISPER_MODEL_ENV, "").strip() else ""
    if not executable:
        return {
            "ok": True,
            "status": "not_configured",
            "message": f"ติดตั้ง whisper.cpp แล้วตั้ง {WHISPER_BIN_ENV} (หรือใช้ whisper-cli)",
        }
    if not model or not os.path.isfile(model):
        return {
            "ok": True,
            "status": "not_configured",
            "message": f"ตั้ง {WHISPER_MODEL_ENV} ให้ชี้ไปที่ไฟล์โมเดล ggml ที่ดาวน์โหลดไว้ในเครื่อง",
        }
    ffmpeg_available = bool(shutil.which("ffmpeg"))
    status = "ready" if ffmpeg_available else "partial"
    message = (
        "พร้อมถอดเสียงในเครื่องแบบ offline (มี ffmpeg สำหรับไฟล์บีบอัด)"
        if ffmpeg_available
        else "พร้อมถอด WAV ในเครื่อง; ติดตั้ง ffmpeg เพิ่มสำหรับ MP3/M4A/ไฟล์อื่น"
    )
    return {
        "ok": True,
        "status": status,
        "message": message,
        "binary": executable,
        "model": model,
        "ffmpeg": ffmpeg_available,
    }


def transcribe_audio(audio_path: str) -> dict:
    """Transcribe a local audio file with whisper.cpp; audio never leaves the device."""
    path = os.path.abspath(os.path.expanduser(str(audio_path or "").strip()))
    if not path or not os.path.isfile(path):
        return {"ok": False, "status": "not_found", "message": "ไม่พบไฟล์เสียงในเครื่องครับ"}
    extension = os.path.splitext(path)[1].casefold()
    if extension not in AUDIO_EXTENSIONS:
        return {"ok": False, "status": "unsupported", "message": "รองรับ WAV, MP3, M4A, AAC, FLAC, OGG, OPUS และ WEBM ครับ"}
    try:
        size = os.path.getsize(path)
    except OSError:
        return {"ok": False, "status": "unreadable", "message": "อ่านขนาดไฟล์เสียงไม่ได้ครับ"}
    if size <= 0:
        return {"ok": False, "status": "empty", "message": "ไฟล์เสียงว่างครับ"}
    if size > MAX_AUDIO_BYTES:
        return {"ok": False, "status": "too_large", "message": f"ไฟล์ใหญ่เกิน {MAX_AUDIO_BYTES // (1024 * 1024)} MB ครับ"}

    readiness = voice_readiness()
    if readiness["status"] not in {"ready", "partial"}:
        return {"ok": False, "status": "not_configured", "message": readiness["message"]}

    executable = readiness["binary"]
    model_path = readiness["model"]
    ffmpeg = shutil.which("ffmpeg")
    if extension != ".wav" and not ffmpeg:
        return {"ok": False, "status": "missing_ffmpeg", "message": "ติดตั้ง ffmpeg ในเครื่องเพื่อแปลงไฟล์เสียงก่อนถอดครับ"}

    try:
        with tempfile.TemporaryDirectory(prefix="rcmb_voice_") as workdir:
            input_path = path
            if extension != ".wav":
                wav_path = os.path.join(workdir, "input.wav")
                converted = subprocess.run(
                    [ffmpeg, "-nostdin", "-v", "error", "-y", "-i", path, "-t", "1800", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path],
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                if converted.returncode != 0 or not os.path.isfile(wav_path):
                    return {"ok": False, "status": "conversion_failed", "message": "แปลงเสียงเป็น WAV ไม่สำเร็จครับ"}
                input_path = wav_path

            output_prefix = os.path.join(workdir, "transcript")
            completed = subprocess.run(
                [executable, "-m", model_path, "-f", input_path, "-l", "auto", "-nt", "-otxt", "-of", output_prefix],
                capture_output=True,
                text=True,
                timeout=1200,
                check=False,
            )
            if completed.returncode != 0:
                return {"ok": False, "status": "transcription_failed", "message": "whisper.cpp ถอดเสียงไม่สำเร็จ; ตรวจ model/ไฟล์ แล้วลองใหม่ครับ"}
            text_path = output_prefix + ".txt"
            if os.path.isfile(text_path):
                with open(text_path, "r", encoding="utf-8", errors="replace") as fh:
                    transcript = fh.read(MAX_TRANSCRIPT_CHARS + 1).strip()
            else:
                transcript = (completed.stdout or "").strip()
            transcript = transcript[:MAX_TRANSCRIPT_CHARS].strip()
            if not transcript:
                return {"ok": False, "status": "empty_transcript", "message": "ไม่พบคำพูดที่ถอดได้จากไฟล์นี้ครับ"}
            return {
                "ok": True,
                "status": "transcribed",
                "transcript": transcript,
                "file": os.path.basename(path),
                "local_only": True,
            }
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": "timeout", "message": "ถอดเสียงนานเกินเวลาที่กำหนดครับ"}
    except (OSError, UnicodeError):
        return {"ok": False, "status": "unreadable", "message": "เปิดไฟล์เสียงหรือผลถอดเสียงไม่ได้ครับ"}


def channel_status() -> list[dict[str, Any]]:
    """Show actual readiness and opt-in state for each user-facing channel."""
    image_enabled = public_image.is_enabled()
    voice = voice_readiness()
    tts = text_to_audio.config_status()
    if tts["status"] == "ready":
        tts_detail = "พร้อม; ส่งเฉพาะข้อความที่สั่ง /พูด ไป Google Cloud; เก็บ MP3 ในเครื่อง"
    elif tts["status"] == "not_configured":
        tts_detail = "เปิดแล้วแต่ยังไม่มี GOOGLE_TTS_API_KEY; ตั้ง key แบบซ่อนก่อนสร้างเสียง"
    else:
        tts_detail = "ปิดเป็นค่าเริ่มต้น; เปิด /ตั้งค่า เปิด google-tts หลังอ่าน privacy/billing notice"
    return [
        {"channel": "แชทเทอร์มินัล (Termux)", "status": "ready", "ready": True},
        {"channel": "ไฟล์ .txt / .md", "status": "ready", "ready": True},
        {
            "channel": "เพจ Facebook",
            "status": "disabled_by_privacy_policy",
            "ready": False,
            "detail": "ปิดไว้ — ไม่รับ/เก็บข้อความลูกค้า",
        },
        {
            "channel": "ข้อความเสียง (local whisper.cpp)",
            "status": voice["status"],
            "ready": voice["status"] in {"ready", "partial"},
            "detail": voice.get("message", ""),
        },
        {
            "channel": "สร้างเสียงพูด (Google Cloud TTS)",
            "status": tts["status"],
            "ready": tts["ready"],
            "detail": tts_detail,
        },
        {
            "channel": "วาดรูป (AI Horde)",
            "status": "opted_in" if image_enabled else "opt_in_required",
            "ready": image_enabled,
            "detail": (
                "ส่ง prompt ไปบริการ/worker สาธารณะเมื่อสั่งวาด"
                if image_enabled
                else "ปิดเป็นค่าเริ่มต้น; ตั้ง AI_AGAIN_PUBLIC_IMAGE=1 หลังอ่าน privacy notice"
            ),
        },
        {
            "channel": "เขียนเนื้อเพลง",
            "status": "ready",
            "ready": True,
            "detail": "ร่างข้อความ offline; public AI เป็นตัวเลือกและไม่สร้างเสียงเพลง",
        },
    ]
