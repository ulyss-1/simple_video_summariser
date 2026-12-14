"""Runtime configuration (architecture.md 10).

This is the only module that reads environment variables; ruff's TID251 rule
bans ``os.environ`` and ``os.getenv`` everywhere else. Services call
``get_settings()`` once at startup, so a bad value fails fast with a message
naming the variable.

Importing the module validates nothing: tests, Alembic and tooling can import
it with an empty environment. Only ``get_settings()`` builds and checks the
object.

Values come from the process environment only, except for the explicit
``ANTHROPIC_API_KEY_FILE`` path. There is deliberately no ``.env`` or
secrets-directory source, so a stray file in the working directory cannot
change behaviour. Secrets (``DATABASE_URL``, ``ANTHROPIC_API_KEY``) are
``SecretStr`` and never appear in ``repr``, ``str`` or validation errors.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import (
    Field,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _ollama_host_problem(value: str) -> str | None:
    """Why ``value`` is not a usable Ollama base URL, or ``None`` if it is."""
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        _ = parts.port  # raises ValueError for a malformed port
    except ValueError:
        return "not a valid URL"
    if parts.scheme not in ("http", "https"):
        return "missing http:// or https:// scheme"
    if not hostname:
        return "no host"
    if parts.query:
        return "has a query string"
    return None


# The analyze job cap when ANALYZE_MAX_RUNTIME_SEC is unset (#190).
ANALYZE_DEFAULT_RUNTIME_SEC = 7200


class Settings(BaseSettings):
    """Every backend setting, named exactly as its environment variable."""

    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=None,
        secrets_dir=None,
        extra="ignore",
        frozen=True,
        # Validation errors are logged at startup; never echo raw inputs,
        # which would include the API key and the database password.
        hide_input_in_errors=True,
    )

    DATABASE_URL: SecretStr

    # Summarizer. The API key is optional here: api and planner share
    # SUMMARIZER but never receive the key (11.4); the Anthropic adapter
    # checks for it.
    SUMMARIZER: Literal["ollama", "anthropic", "free"] = "ollama"
    OLLAMA_MODEL: str = "qwen3.5:4b"
    OLLAMA_HOST: str = "http://host.docker.internal:11434"
    OLLAMA_NUM_CTX: PositiveInt = 8192
    # Tokens of OLLAMA_NUM_CTX kept free for the reply (#85); the prompt may
    # use OLLAMA_NUM_CTX - OLLAMA_OUTPUT_RESERVE_TOKENS.
    OLLAMA_OUTPUT_RESERVE_TOKENS: PositiveInt = 2048
    # CPU inference on a 4B model is slow (architecture.md 16.7).
    OLLAMA_TIMEOUT_SEC: PositiveInt = 900
    # SUMMARIZER=free (#364): an ordered list of free-tier providers, read from
    # this TOML file (default: the one shipped in adapters/summarize/). Each
    # provider names one of the key settings below; the analyzer alone gets them.
    FREE_LLM_PROVIDERS_FILE: Path | None = None
    FREE_LLM_TIMEOUT_SEC: PositiveInt = 120
    # How long a provider that rate-limited or failed is skipped.
    FREE_LLM_COOLDOWN_SEC: PositiveInt = 120
    # Keep the providers file's protocol = "ollama" table (the local last resort,
    # #392); off, the file is validated and the table dropped.
    FREE_LLM_LOCAL_FALLBACK: bool = False
    GROQ_API_KEY: SecretStr | None = None
    GEMINI_API_KEY: SecretStr | None = None
    OPENROUTER_API_KEY: SecretStr | None = None
    CEREBRAS_API_KEY: SecretStr | None = None
    PUTER_AUTH_TOKEN: SecretStr | None = None
    ANTHROPIC_API_KEY: SecretStr | None = None
    ANTHROPIC_API_KEY_FILE: Path | None = None
    ANTHROPIC_MODEL: str = "claude-haiku-4-5"
    ANTHROPIC_BATCH: bool = True
    ANTHROPIC_MAX_TOKENS: PositiveInt = 4096
    ANTHROPIC_BATCH_POLL_SEC: PositiveInt = 30
    # A batch usually ends within minutes; give up (and cancel) after an hour.
    ANTHROPIC_BATCH_MAX_WAIT_SEC: PositiveInt = 3600

    # Becomes a directory name under prompts/, so it must be a plain slug.
    PROMPT_VERSION: str = Field(default="v1", pattern=r"^[a-z0-9_-]+$")
    # Cumulative per-PROMPT_VERSION cap on re-analysis sweep jobs while
    # SUMMARIZER=anthropic (#99); 0 enqueues nothing. Ignored for ollama.
    SWEEP_MAX_JOBS_ANTHROPIC: NonNegativeInt = 100
    # Cumulative per-PROMPT_VERSION USD budget of the same sweep (#153); whichever
    # of the two caps binds first stops it. 0 enqueues nothing; ignored unless
    # SUMMARIZER=anthropic. Finite and non-negative, like AUDIO_MAX_GB (#197).
    SWEEP_MAX_USD_ANTHROPIC: float = Field(default=2.50, ge=0, allow_inf_nan=False)

    CHUNK_SEC: PositiveInt = 900
    OVERLAP_SEC: NonNegativeInt = 60

    WHISPER_MODEL: str = "large-v3"
    WHISPER_COMPUTE: str = "int8"
    WHISPER_THREADS: NonNegativeInt = 0  # 0 = auto
    # Engine for videos positively known to be English (#442). Any other or
    # unknown language, and every failure of this engine, uses Whisper.
    STT_ENGINE_EN: Literal["whisper", "cohere-nano", "cohere-2b"] = "whisper"
    # Explicit override, not for production (#416): when on, YouTube captions are
    # ignored and every video goes to Whisper. Ingest logs one startup WARNING.
    PREFER_WHISPER: bool = False
    # Auto-generated English captions are allowed when no manual track exists (#416).
    AUTO_CAPTION_FALLBACK: bool = True
    # Hard wall-clock cap, in seconds, on the caption download step of ingest (#416). A
    # 429, an error or no answer within it sends the video to Whisper at once. The yt-dlp
    # child is killed at the cap. Read by the transcriber only.
    CAPTIONS_CHECK_TIMEOUT_SEC: int = Field(default=30, ge=5, le=120)
    # Skip YouTube Shorts found by RSS polling or channel backfill (#80). Off:
    # Shorts are processed like any video. A video a human submits (`adhoc`)
    # is never skipped. Read by the planner (poll) and the transcriber (ingest).
    SKIP_SHORTS: bool = False

    AUDIO_DIR: Path = Path("/data/audio")
    AUDIO_KEEP: bool = True
    AUDIO_TTL_DAYS: PositiveInt = 30
    AUDIO_MAX_GB: float = Field(default=20, gt=0, allow_inf_nan=False)
    AUDIO_MIN_FREE_GB: float = Field(default=2, ge=0, allow_inf_nan=False)
    AUDIO_MIN_FREE_PCT: float = Field(default=5, ge=0, lt=100)
    YTDLP_COOKIE_FILE: Path | None = None

    POLL_INTERVAL_SEC: PositiveInt = 3600
    # How often the planner checks each active channel's newest uploads against
    # the ~15-entry RSS feed for videos it dropped between polls (#93); 6 h.
    RECONCILE_INTERVAL_SEC: PositiveInt = 21600
    # How often the planner takes one slice of a pending backfill request (#115).
    BACKFILL_INTERVAL_SEC: PositiveInt = 60
    # The planner's `catalog_enrichment` task looks up the description and date of
    # up to CATALOG_ENRICH_BATCH_SIZE channel catalog rows (one yt-dlp call each)
    # every CATALOG_ENRICH_INTERVAL_SEC seconds (#242).
    CATALOG_ENRICH_INTERVAL_SEC: PositiveInt = 30
    CATALOG_ENRICH_BATCH_SIZE: PositiveInt = 10
    # How often the planner's `channel_info` task fills and refreshes channel logos,
    # YouTube video counts and YouTube titles (#456); each channel is retried at most
    # once a day (#446).
    CHANNEL_INFO_INTERVAL_SEC: PositiveInt = 300
    # How long ingest keeps rescheduling a premiere or live stream that never
    # becomes available, counted from discovery (#65); then it dead-letters.
    UPCOMING_MAX_WAIT_DAYS: PositiveInt = 14
    # The planner's reaper task deletes the CANCELLED job rows #303 keeps for a
    # deleted video once they are this many days old (#327).
    CANCELLED_JOB_RETENTION_DAYS: PositiveInt = 7
    HEARTBEAT_SEC: PositiveInt = 60
    # How often a worker reads (never writes) its running job's cancel flag, so
    # a user cancel is noticed in seconds, not at the next heartbeat (#395).
    CANCEL_POLL_SEC: PositiveInt = 5
    REAP_AFTER_SEC: PositiveInt = 300
    # How often the planner looks for stale jobs (#38); much shorter than
    # POLL_INTERVAL_SEC so a crashed worker's job is not stranded for an hour.
    REAP_INTERVAL_SEC: PositiveInt = 60
    MAX_ATTEMPTS_TRANSCRIBE: PositiveInt = 2
    WORKER_SHUTDOWN_GRACE_SEC: PositiveInt = 20
    # Per-kind maximum job runtime (#66). A handler past it is treated as
    # hung and the worker exits. transcribe is audio duration x the RTF
    # ceiling (real-time factor: processing time / audio time).
    INGEST_MAX_RUNTIME_SEC: PositiveInt = 600
    # Unset or empty: ANALYZE_DEFAULT_RUNTIME_SEC, raised in Anthropic batch
    # mode to cover its sequential batch waits (#190). Always an int once built.
    ANALYZE_MAX_RUNTIME_SEC: PositiveInt = Field(default=None, validate_default=True)
    TRANSCRIBE_MAX_RTF: PositiveFloat = 3.0

    # Operator alerts for TOOL_FAILURE / RESOURCE dead-letters (#67). The URL
    # is a secret (it usually embeds a token); unset means no alert channel.
    ALERT_WEBHOOK_URL: SecretStr | None = None
    ALERT_WEBHOOK_FORMAT: Literal["json", "text"] = "json"
    # At most one alert per error class in this window; the rest are counted.
    ALERT_MIN_INTERVAL_SEC: PositiveInt = 3600

    # The API's Postgres connection pool (#95). The timeout is a float so a
    # test can use a fraction of a second; the 4 s ceiling keeps a pool wait
    # inside the 5 s compose healthcheck timeout (architecture.md 11.4).
    DB_POOL_MIN_SIZE: PositiveInt = 1
    DB_POOL_MAX_SIZE: PositiveInt = 5
    DB_POOL_TIMEOUT_SEC: PositiveFloat = Field(default=2, le=4)

    LOG_LEVEL: LogLevel = "INFO"
    LOG_FORMAT: Literal["json", "console"] = "json"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Constructor arguments and the process environment only.
        return (init_settings, env_settings)

    @field_validator("DATABASE_URL")
    @classmethod
    def _database_url_not_blank(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value

    @field_validator(
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_API_KEY_FILE",
        "YTDLP_COOKIE_FILE",
        "ALERT_WEBHOOK_URL",
        mode="before",
    )
    @classmethod
    def _empty_means_unset(cls, value: Any) -> Any:
        # Compose passes `${VAR:-}` through as an empty string.
        return None if value == "" else value

    @field_validator("ANTHROPIC_API_KEY_FILE")
    @classmethod
    def _anthropic_key_file(
        cls, value: Path | None, info: ValidationInfo
    ) -> Path | None:
        if value is None:
            return None
        if info.data.get("ANTHROPIC_API_KEY") is not None:
            raise ValueError(
                "ANTHROPIC_API_KEY_FILE and ANTHROPIC_API_KEY cannot both be non-empty"
            )
        try:
            if not value.is_file():
                raise OSError
            raw = value.read_bytes()
            key = raw.decode("utf-8").rstrip("\r\n")
        except (OSError, UnicodeError):
            raise ValueError(
                "ANTHROPIC_API_KEY_FILE must name a readable regular UTF-8 file"
            ) from None
        if not key:
            raise ValueError("ANTHROPIC_API_KEY_FILE must not be empty")
        info.data["ANTHROPIC_API_KEY"] = SecretStr(key)
        return value

    @field_validator("OLLAMA_HOST")
    @classmethod
    def _ollama_host_is_http_url(cls, value: str) -> str:
        # Ollama's own OLLAMA_HOST accepts "localhost:11434"; we need a scheme.
        problem = _ollama_host_problem(value)
        if problem:
            raise ValueError(
                f"OLLAMA_HOST must be an http:// or https:// URL with a host "
                f"and no query string ({problem})"
            )
        return value

    @field_validator("ALERT_WEBHOOK_URL")
    @classmethod
    def _alert_webhook_is_http_url(cls, value: SecretStr | None) -> SecretStr | None:
        # The message must never quote the value: it is a secret.
        if value is not None:
            try:
                raw = value.get_secret_value()
                parts = urlsplit(raw)
                parts.port  # noqa: B018 - raises ValueError for a non-numeric port
                usable = (
                    parts.scheme in ("http", "https")
                    and bool(parts.hostname)
                    and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw)
                )
            except ValueError:
                usable = False
            if not usable:
                raise ValueError("ALERT_WEBHOOK_URL must be an http:// or https:// URL with a host")
        return value

    @field_validator("LOG_LEVEL", mode="before")
    @classmethod
    def _upper_log_level(cls, value: Any) -> Any:
        return value.upper() if isinstance(value, str) else value

    # Cross-field rules are field validators, not model validators, so the
    # error carries the field's own ``loc`` and is reported next to any other
    # field error (an "after" model validator is skipped when a field fails).
    # CHUNK_SEC and HEARTBEAT_SEC are declared first, so ``info.data`` has
    # them unless they were themselves invalid, which is reported separately.
    @field_validator("OLLAMA_OUTPUT_RESERVE_TOKENS")
    @classmethod
    def _reserve_below_context_window(cls, value: int, info: ValidationInfo) -> int:
        ctx = info.data.get("OLLAMA_NUM_CTX")
        if ctx is not None and value >= ctx:
            raise ValueError(
                f"OLLAMA_OUTPUT_RESERVE_TOKENS ({value}) must be less than "
                f"OLLAMA_NUM_CTX ({ctx})"
            )
        return value

    @field_validator("ANALYZE_MAX_RUNTIME_SEC", mode="before")
    @classmethod
    def _analyze_runtime_default(cls, value: Any, info: ValidationInfo) -> Any:
        if value is not None and value != "":
            return value
        data = info.data
        if data.get("SUMMARIZER") == "anthropic" and data.get("ANTHROPIC_BATCH"):
            # One job waits on 3 batches in a row (roster, chunks, reduce), plus
            # 600 s for everything else.
            wait = data.get("ANTHROPIC_BATCH_MAX_WAIT_SEC", 0)
            return max(ANALYZE_DEFAULT_RUNTIME_SEC, 3 * wait + 600)
        return ANALYZE_DEFAULT_RUNTIME_SEC

    @field_validator("OVERLAP_SEC")
    @classmethod
    def _overlap_shorter_than_chunk(cls, value: int, info: ValidationInfo) -> int:
        chunk = info.data.get("CHUNK_SEC")
        if chunk is not None and value >= chunk:
            raise ValueError(
                f"OVERLAP_SEC ({value}) must be less than CHUNK_SEC ({chunk})"
            )
        return value

    @field_validator("DB_POOL_MAX_SIZE")
    @classmethod
    def _pool_max_not_below_min(cls, value: int, info: ValidationInfo) -> int:
        minimum = info.data.get("DB_POOL_MIN_SIZE")
        if minimum is not None and value < minimum:
            raise ValueError(
                f"DB_POOL_MAX_SIZE ({value}) must be at least DB_POOL_MIN_SIZE ({minimum})"
            )
        return value

    @property
    def CANCEL_OVERDUE_SEC(self) -> int:
        """Age of a stored cancel request after which it counts as overdue (#411).

        Derived, never read from the environment: three poll intervals (one
        missed poll on top of the normal path) plus 15 s for the kill and the
        client's refetch. The validators keep ``CANCEL_POLL_SEC <= HEARTBEAT_SEC
        <= REAP_AFTER_SEC / 2``, so it is always below ``REAP_AFTER_SEC``.
        """
        return 3 * self.CANCEL_POLL_SEC + 15

    @field_validator("CANCEL_POLL_SEC")
    @classmethod
    def _cancel_poll_not_slower_than_heartbeat(cls, value: int, info: ValidationInfo) -> int:
        heartbeat = info.data.get("HEARTBEAT_SEC")
        if heartbeat is not None and value > heartbeat:
            raise ValueError(
                f"CANCEL_POLL_SEC ({value}) must not exceed HEARTBEAT_SEC ({heartbeat})"
            )
        return value

    @field_validator("REAP_AFTER_SEC")
    @classmethod
    def _reap_after_covers_two_heartbeats(cls, value: int, info: ValidationInfo) -> int:
        # A healthy job that misses a single heartbeat must not be reaped.
        heartbeat = info.data.get("HEARTBEAT_SEC")
        if heartbeat is not None and value < 2 * heartbeat:
            raise ValueError(
                f"REAP_AFTER_SEC ({value}) must be at least 2 * HEARTBEAT_SEC ({2 * heartbeat})"
            )
        return value


ERROR_INPUT_PLACEHOLDER = "<redacted>"


def _sanitised(exc: ValidationError) -> ValidationError:
    """Copy of ``exc`` whose every ``input`` is a fixed placeholder.

    ``hide_input_in_errors`` only hides inputs in ``str``/``repr``; for
    missing-field errors ``errors()`` and ``json()`` still carry the whole
    dict of settings values, DSN and API key included.
    """
    line_errors: list[Any] = [
        {
            "type": e["type"],
            "loc": e["loc"],
            "input": ERROR_INPUT_PLACEHOLDER,
            **({"ctx": e["ctx"]} if "ctx" in e else {}),
        }
        for e in exc.errors(include_url=False)
    ]
    return ValidationError.from_exception_data(exc.title, line_errors, hide_input=True)


#: ``analyses.model`` of SUMMARIZER=free: the serving provider changes call to call,
#: so the recorded model is this fixed label and the provider is logged (#364).
FREE_TIER_MODEL = "free-tier"


def summarizer_model(settings: Settings) -> str:
    """The model the configured summarizer uses: ``OLLAMA_MODEL``, ``ANTHROPIC_MODEL`` or ``FREE_TIER_MODEL``.

    The display layer prefers the analysis made with this model and
    ``PROMPT_VERSION`` (#146), so eval or re-analysis runs with another model do
    not replace the production one.
    """
    if settings.SUMMARIZER == "free":
        return FREE_TIER_MODEL
    return settings.OLLAMA_MODEL if settings.SUMMARIZER == "ollama" else settings.ANTHROPIC_MODEL


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Build and validate settings from the environment, once per process.

    Raises ``pydantic.ValidationError`` naming each bad variable. Its inputs
    are replaced by a placeholder and it is raised outside the ``except``
    block, so neither it nor its chain can reach a secret. A failure is not
    cached.
    """
    try:
        return Settings()  # type: ignore[call-arg]  # DATABASE_URL comes from env
    except ValidationError as exc:
        sanitised = _sanitised(exc)
    raise sanitised
