"""Real voice input/output helpers.

Output: macOS `say` (or ElevenLabs when a key is configured) rendered to an
audio file that the browser plays. Input: the browser's Web Speech API is the
default; this module provides a Whisper/Gemini fallback for browsers without it.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import time

import httpx

from backend.db import DATA_DIR

TTS_DIR = os.path.join(DATA_DIR, "tts")
os.makedirs(TTS_DIR, exist_ok=True)


def _cleanup(max_age: int = 3600) -> None:
    now = time.time()
    for name in os.listdir(TTS_DIR):
        path = os.path.join(TTS_DIR, name)
        try:
            if now - os.path.getmtime(path) > max_age:
                os.remove(path)
        except OSError:
            pass


def list_voices() -> list[dict]:
    _cleanup()
    voices: list[dict] = []
    if not shutil.which("say"):
        return voices
    try:
        proc = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10)
        for line in proc.stdout.splitlines():
            match = re.match(r"^(.+?)\s{2,}([a-zA-Z_\-]+)\s{2,}#\s?(.*)$", line)
            if match:
                voices.append({
                    "name": match.group(1).strip(),
                    "locale": match.group(2).strip(),
                    "sample": match.group(3).strip(),
                })
    except Exception:  # noqa: BLE001
        pass
    return voices


def synthesize(text: str, voice: str = "", rate: int = 180, elevenlabs_key: str = "") -> dict:
    """Render speech to a local audio file. Returns {path, mime, engine}."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Nothing to speak")
    _cleanup()
    stamp = str(int(time.time() * 1000))

    if elevenlabs_key:
        try:
            voice_id = voice or "21m00Tcm4TlvDq8ikWAM"  # Rachel
            url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
            resp = httpx.post(
                url,
                headers={"xi-api-key": elevenlabs_key, "Accept": "audio/mpeg"},
                json={"text": text[:4500], "model_id": "eleven_multilingual_v2",
                      "voice_settings": {"stability": 0.45, "similarity_boost": 0.75}},
                timeout=60,
            )
            if resp.status_code == 200 and resp.content:
                path = os.path.join(TTS_DIR, f"gravity-{stamp}.mp3")
                with open(path, "wb") as fh:
                    fh.write(resp.content)
                return {"path": path, "mime": "audio/mpeg", "engine": "elevenlabs"}
        except Exception:  # noqa: BLE001
            pass

    if not shutil.which("say"):
        raise RuntimeError("No speech engine is available on this machine.")

    aiff = os.path.join(TTS_DIR, f"gravity-{stamp}.aiff")
    cmd = ["say", "-r", str(max(90, min(320, int(rate or 180)))), "-o", aiff]
    if voice:
        cmd += ["-v", voice]
    cmd.append(text[:5000])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not os.path.exists(aiff):
        raise RuntimeError((proc.stderr or "say failed").strip())

    if shutil.which("afconvert"):
        m4a = os.path.join(TTS_DIR, f"gravity-{stamp}.m4a")
        conv = subprocess.run(
            ["afconvert", "-f", "m4af", "-d", "aac", "-b", "96000", aiff, m4a],
            capture_output=True, text=True, timeout=60,
        )
        if conv.returncode == 0 and os.path.exists(m4a):
            os.remove(aiff)
            return {"path": m4a, "mime": "audio/mp4", "engine": "macos-say"}
    return {"path": aiff, "mime": "audio/aiff", "engine": "macos-say"}


async def transcribe(audio: bytes, filename: str, content_type: str, provider: str,
                     api_key: str, base_url: str = "", model: str = "", project: str = "") -> dict:
    """Transcribe an audio clip using the user's configured speech provider."""
    if not audio:
        raise ValueError("Empty audio upload")

    if provider in {"gemini", "gemini_oauth"} and api_key:
        mime = content_type or "audio/mp4"
        payload = {
            "contents": [{
                "parts": [
                    {"text": "Transcribe this audio exactly as spoken. Return only the transcript, no commentary."},
                    {"inline_data": {"mime_type": mime, "data": base64.b64encode(audio).decode("ascii")}},
                ]
            }],
            "generationConfig": {"temperature": 0.0},
        }
        headers = {}
        params = {}
        if provider == "gemini_oauth":
            headers["Authorization"] = f"Bearer {api_key}"
            if project:
                headers["x-goog-user-project"] = project
        else:
            params["key"] = api_key
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model or 'gemini-2.0-flash'}:generateContent",
                params=params, headers=headers, json=payload,
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini transcription failed: {resp.text[:300]}")
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0].get("text", "")
        return {"text": text.strip(), "engine": "gemini"}

    if api_key:
        base = (base_url or "https://api.openai.com/v1").rstrip("/")
        if base.endswith("/chat/completions"):
            base = base[: -len("/chat/completions")]
        async with httpx.AsyncClient(timeout=120) as client:
            resp = await client.post(
                f"{base}/audio/transcriptions",
                headers={"Authorization": f"Bearer {api_key}"},
                data={"model": model or "whisper-1", "response_format": "json"},
                files={"file": (filename or "speech.m4a", audio, content_type or "audio/mp4")},
            )
        if resp.status_code != 200:
            raise RuntimeError(f"Transcription failed: {resp.text[:300]}")
        return {"text": (resp.json().get("text") or "").strip(), "engine": model or "whisper-1"}

    raise RuntimeError(
        "Server-side transcription needs a Gemini account connection, an OpenAI-compatible key, "
        "or a Gemini key. Use the native app or a browser with Web Speech support."
    )
