"""Whisper transcription — sends audio to OpenAI Whisper API and returns text."""

from __future__ import annotations

import json
import urllib.request
import urllib.error
from pathlib import Path

from .config import OPENAI_API_KEY

WHISPER_URL = "https://api.openai.com/v1/audio/transcriptions"

# Known Whisper hallucinations on near-silent recordings
HALLUCINATION_FRAGMENTS = [
    "请不吝点赞", "订阅", "转发", "打赏支持", "明镜与点点", "字幕",
    "subtitles by", "transcribed by", "amara.org", "ご視聴", "チャンネル登録",
    "thank you for watching", "thanks for watching", "thank you so much for watching",
    "thanks for listening", "thank you for listening",
    "please subscribe", "like and subscribe", "don't forget to subscribe",
    "如果你喜欢这个视频", "视频字幕", "翻译字幕",
    "please like", "please comment", "i'll see you", "see you next time",
    "bye bye", "the end", "thanks for tuning in",
]


def is_hallucination(text: str) -> bool:
    lower = text.lower()
    return any(frag.lower() in lower for frag in HALLUCINATION_FRAGMENTS)


def transcribe(audio_bytes: bytes, filename: str = "recording.m4a",
               language: str | None = None) -> str:
    """Transcribe audio bytes via OpenAI Whisper API. Returns text or raises."""
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not set on server.")

    boundary = "Butler-boundary-transcribe"
    body = bytearray()

    def add_field(name: str, value: str):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(f"{value}\r\n".encode())

    def add_file(name: str, fname: str, mime: str, data: bytes):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"; filename="{fname}"\r\n'.encode())
        body.extend(f"Content-Type: {mime}\r\n\r\n".encode())
        body.extend(data)
        body.extend(b"\r\n")

    # Determine MIME type from filename
    ext = Path(filename).suffix.lower()
    mime_map = {".m4a": "audio/m4a", ".mp4": "audio/mp4", ".wav": "audio/wav",
                ".mp3": "audio/mpeg", ".webm": "audio/webm", ".ogg": "audio/ogg"}
    mime = mime_map.get(ext, "audio/m4a")

    add_file("file", filename, mime, audio_bytes)
    add_field("model", "whisper-1")
    if language:
        add_field("language", language)
    body.extend(f"--{boundary}--\r\n".encode())

    req = urllib.request.Request(WHISPER_URL, data=bytes(body), headers={
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
    })

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode())
            text = data.get("text", "").strip()
    except urllib.error.HTTPError as e:
        error_body = e.read().decode(errors="replace")
        raise RuntimeError(f"Whisper API {e.code}: {error_body}") from e

    if not text or is_hallucination(text):
        raise ValueError("Recording too short or unclear — no speech detected.")

    return text
