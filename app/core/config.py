"""Typed application settings, loaded from environment variables and `.env`.

Every external dependency (STT, LLM, TTS, database) is configured here, so the
rest of the code never reads `os.environ` directly.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderName = Literal["auto", "openai_compat", "fake"]
TtsProviderName = Literal["edge", "browser", "fake"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    app_version: str = "dev"  # set by the Docker build (git tag or commit), shown by /readyz
    log_level: str = "INFO"
    log_json: bool = False

    database_url: str = "sqlite+aiosqlite:///./data/sprechstunde.db"
    data_dir: Path = Path("./data")

    # One key is enough for the default setup: Groq serves both Whisper and the LLM.
    groq_api_key: str | None = None

    # Speech to text (any OpenAI-compatible /audio/transcriptions endpoint)
    stt_provider: ProviderName = "auto"
    stt_base_url: str = "https://api.groq.com/openai/v1"
    stt_api_key: str | None = None
    stt_model: str = "whisper-large-v3-turbo"

    # LLM (any OpenAI-compatible /chat/completions endpoint: Groq, Ollama, OpenRouter, Gemini...)
    llm_provider: ProviderName = "auto"
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str | None = None
    llm_model: str = "qwen/qwen3.8-27b"
    llm_json_mode: bool = True
    llm_temperature: float = 0.4
    llm_max_tokens: int = 900

    # Text to speech
    tts_provider: TtsProviderName = "edge"
    tts_voice: str = "de-DE-KatjaNeural"

    # Behaviour and limits
    history_turns: int = Field(default=10, ge=2, le=50)
    max_audio_bytes: int = 5 * 1024 * 1024
    max_text_chars: int = 600
    request_timeout_s: float = 30.0
    provider_max_retries: int = 2
    rate_limit_per_minute: int = 20
    dictionary_rate_per_minute: int = 30
    auth_rate_per_minute: int = 10

    # Situations described by the learner: propose, revise and the first start each cost
    # one LLM call, so they get their own (small) budget.
    max_description_chars: int = 600
    scenario_rate_per_minute: int = 6

    # Corrections: about 150 words, so one correction fits the free tier's output tokens.
    correction_max_chars: int = 1000
    correction_max_tokens: int = 1500
    correction_rate_per_minute: int = 4

    # Accounts: the session cookie lives this long; it is marked Secure in prod (HTTPS).
    session_days: int = Field(default=30, ge=1, le=365)

    # Daily evaluation: answers are only saved during the day; one LLM call per learner
    # refreshes their context once `evaluation_interval_hours` have passed.
    evaluation_interval_hours: float = Field(default=24.0, ge=0)
    evaluation_check_minutes: float = Field(default=30.0, ge=0)  # 0 disables the loop
    evaluation_max_answers: int = Field(default=30, ge=5, le=200)  # sampled for the prompt
    evaluation_max_tokens: int = 2000

    @model_validator(mode="after")
    def _fill_keys(self) -> Settings:
        self.stt_api_key = self.stt_api_key or self.groq_api_key
        self.llm_api_key = self.llm_api_key or self.groq_api_key
        return self

    @property
    def tts_cache_dir(self) -> Path:
        return self.data_dir / "tts-cache"

    def resolved_stt_provider(self) -> str:
        if self.stt_provider == "auto":
            return "openai_compat" if self.stt_api_key else "fake"
        return self.stt_provider

    def resolved_llm_provider(self) -> str:
        if self.llm_provider == "auto":
            return "openai_compat" if self.llm_api_key else "fake"
        return self.llm_provider


@lru_cache
def get_settings() -> Settings:
    return Settings()
