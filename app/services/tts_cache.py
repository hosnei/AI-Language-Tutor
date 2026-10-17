"""Content-addressed cache for synthesized speech.

The same sentence with the same voice and speed always produces the same file,
so opening lines are synthesized once for every learner. Writes are atomic
(temp file + rename) and concurrent requests for the same key are coalesced
into a single synthesis (no thundering herd on the TTS provider).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path

from app.providers.base import TextToSpeech

logger = logging.getLogger(__name__)


class TtsCache:
    def __init__(self, tts: TextToSpeech, cache_dir: Path) -> None:
        self.tts = tts
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, asyncio.Lock] = {}
        self._locks_guard = asyncio.Lock()

    @staticmethod
    def key(text: str, voice: str, rate: str) -> str:
        return hashlib.sha256(f"{voice}|{rate}|{text}".encode()).hexdigest()

    def path_for(self, key: str) -> Path:
        # Two-level fan-out keeps directories small when the cache grows.
        return self.cache_dir / key[:2] / f"{key}.mp3"

    async def get_or_create(self, text: str, *, voice: str, rate: str) -> Path:
        key = self.key(text, voice, rate)
        path = self.path_for(key)
        if path.exists():
            return path

        async with self._locks_guard:
            lock = self._locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                if path.exists():  # another request filled it while we waited
                    return path
                audio = await self.tts.synthesize(text, voice=voice, rate=rate)
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_bytes(audio)
                tmp.replace(path)
                logger.info("tts cached", extra={"fields": {"key": key[:12], "bytes": len(audio)}})
                return path
        finally:
            async with self._locks_guard:
                if not lock.locked():
                    self._locks.pop(key, None)
