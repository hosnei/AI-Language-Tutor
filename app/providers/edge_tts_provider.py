"""Text to speech with Microsoft Edge's neural voices via the `edge-tts` package.

Free and keyless, good German voices (de-DE-KatjaNeural, de-DE-ConradNeural...).
It relies on an unofficial endpoint, so for a commercial product replace it with
Azure Speech, Piper or another adapter implementing `TextToSpeech`.
"""

from __future__ import annotations

import edge_tts

from app.core.errors import ProviderError


class EdgeTTS:
    name = "edge"
    media_type = "audio/mpeg"

    async def synthesize(self, text: str, *, voice: str, rate: str) -> bytes:
        try:
            communicate = edge_tts.Communicate(text, voice=voice, rate=rate)
            chunks: list[bytes] = []
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    chunks.append(chunk["data"])
        except Exception as exc:  # the library raises several unrelated types
            raise ProviderError(f"Text-to-speech failed: {exc}") from exc
        if not chunks:
            raise ProviderError("Text-to-speech returned no audio.")
        return b"".join(chunks)
