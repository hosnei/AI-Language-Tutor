"""Uploaded recordings: accepted types and size checks, shared by answers and the dictionary."""

from __future__ import annotations

from dataclasses import dataclass

from app.core.errors import AppError, EmptyTranscriptError, UnsupportedMediaError

ALLOWED_AUDIO_TYPES = {
    "audio/webm",
    "audio/ogg",
    "audio/mp4",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/m4a",
    "audio/x-m4a",
    "video/webm",  # some browsers label audio-only MediaRecorder output this way
}


@dataclass
class AudioInput:
    data: bytes
    filename: str
    content_type: str


def validate_audio(audio: AudioInput, *, max_bytes: int) -> None:
    base_type = audio.content_type.split(";")[0].strip().lower()
    if base_type not in ALLOWED_AUDIO_TYPES:
        raise UnsupportedMediaError(f"Unsupported audio type '{audio.content_type}'.")
    if len(audio.data) > max_bytes:
        raise AppError("Recording too long. Keep answers under about one minute.")
    if len(audio.data) < 1000:
        raise EmptyTranscriptError("Recording too short. Speak a full sentence.")
