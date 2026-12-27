"""
Configuration management for PoE2 Build Optimizer
"""

import logging
import secrets as _secrets
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from pydantic import (
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

try:
    from .settings_file import env_encoding
    from .writable_paths import can_write, writable_dir
except ImportError:
    from src.settings_file import env_encoding
    from src.writable_paths import can_write, writable_dir

logger = logging.getLogger(__name__)


# Define paths first - use absolute paths based on script location
BASE_DIR = Path(__file__).parent.parent.resolve()
DATA_DIR = BASE_DIR / "data"
# In a write-protected install these are in the user's own folder. If nothing can be
# written at all, the default path stays and each writer reports its own error.
CACHE_DIR = writable_dir("cache") or BASE_DIR / "cache"
LOGS_DIR = writable_dir("logs") or BASE_DIR / "logs"


# {setting: what is wrong with its value}; health_check shows it.
SETTING_PROBLEMS: Dict[str, str] = {}


def _has_async_driver(url: str) -> bool:
    """True for e.g. postgresql+asyncpg://; False for postgres:// or text that is no address."""
    try:
        return bool(make_url(url).get_dialect().is_async)
    except (SQLAlchemyError, ImportError, ValueError):
        return False


class Settings(BaseSettings):
    """Application settings loaded from environment and config file"""

    # Server
    HOST: str = Field(default="127.0.0.1")
    PORT: int = Field(default=8080, gt=0)
    DEBUG: bool = Field(default=True)
    ENV: str = Field(default="development")

    # Database
    DATABASE_URL: str = Field(default=f"sqlite:///{(DATA_DIR / 'poe2_optimizer.db').as_posix()}")
    DB_POOL_SIZE: int = Field(default=10)
    DB_ECHO: bool = Field(default=False)

    @field_validator("DATABASE_URL")
    @classmethod
    def _anchor_relative_sqlite_url(cls, v: str) -> str:
        """Anchor relative sqlite paths to the repo (#157).

        MCP clients launch the server with arbitrary working directories
        (Claude Desktop: C:\\WINDOWS\\system32). A .env override like
        ``sqlite:///data/poe2_optimizer.db`` then resolves into system32 —
        PermissionError creating ./data, then 'unable to open database
        file'. Rewrite relative sqlite URLs against BASE_DIR and normalize
        to forward slashes so SQLAlchemy gets a clean absolute URL.

        A database inside a write-protected install moves to the user's own
        folder, or into memory if nothing can be written.
        """
        if not v.startswith("sqlite://") and not _has_async_driver(v):
            raise ValueError("not a sqlite:/// address or one with an async driver")
        for scheme in ("sqlite+aiosqlite:///", "sqlite:///"):
            if v.startswith(scheme):
                raw = v[len(scheme) :]
                if raw in ("", ":memory:"):
                    return v
                path = Path(raw)
                if not path.is_absolute():
                    path = BASE_DIR / raw
                path = path.resolve()
                if not can_write(path.parent):
                    if BASE_DIR not in path.parents:
                        raise ValueError(f"cannot write to {path.parent}")
                    folder = writable_dir("data")
                    if folder is None:
                        return f"{scheme}:memory:"
                    path = folder / path.name
                return f"{scheme}{path.as_posix()}"
        return v

    # Redis
    REDIS_URL: str = Field(default="redis://localhost:6379/0")
    REDIS_ENABLED: bool = Field(default=False)

    # API Configuration
    # REQUIRED: Trade API authentication (run: python scripts/setup_trade_auth.py)
    POESESSID: Optional[str] = Field(default=None)

    # OPTIONAL: OAuth credentials (not yet implemented - for future use)
    # Apply at: https://www.pathofexile.com/developer/docs
    POE_CLIENT_ID: Optional[str] = Field(default=None)
    POE_CLIENT_SECRET: Optional[str] = Field(default=None)

    # Third-party APIs
    POE_NINJA_API: str = Field(default="https://poe.ninja/api")
    POE_NINJA_PROFILE_URL: str = Field(default="https://poe.ninja")
    POE_OFFICIAL_API: str = Field(default="https://www.pathofexile.com")
    TRADE_API_URL: str = Field(default="https://www.pathofexile.com/trade2/search/poe2")
    REQUEST_TIMEOUT: int = Field(default=30, gt=0)

    # Rate Limiting
    POE_API_RATE_LIMIT: int = Field(default=10, gt=0)
    ENABLE_CACHING: bool = Field(default=False)
    CACHE_TTL: int = Field(default=3600, ge=0)

    # Feature Flags
    ENABLE_TRADE_INTEGRATION: bool = Field(default=True)
    ENABLE_POB_EXPORT: bool = Field(default=True)
    ENABLE_BUILD_SHARING: bool = Field(default=True)
    ENABLE_AI_INSIGHTS: bool = Field(
        default=False
    )  # AI-powered insights (requires additional setup)
    ANTHROPIC_API_KEY: Optional[str] = Field(default=None)

    # Web Interface
    WEB_PORT: int = Field(default=3000)
    CORS_ORIGINS: str = Field(default="http://localhost:3000,http://127.0.0.1:3000")
    MAX_SAVED_BUILDS_PER_USER: int = Field(default=50)

    def get_cors_origins_list(self) -> List[str]:
        """Parse CORS_ORIGINS string into list"""
        if isinstance(self.CORS_ORIGINS, str):
            return [origin.strip() for origin in self.CORS_ORIGINS.split(",")]
        return self.CORS_ORIGINS

    # Logging
    LOG_LEVEL: str = Field(default="INFO")
    LOG_FILE: str = Field(default="logs/poe2_optimizer.log")
    LOG_ROTATION: str = Field(default="100 MB")
    LOG_RETENTION: str = Field(default="7 days")

    # Security
    # Set via environment variables (.env file) for persistence:
    # Generate with: python -c "import secrets; print(secrets.token_hex(32))"
    # Never commit actual secrets to version control.
    # When unset, an ephemeral cryptographically-random key is generated per
    # process (see _ensure_secret_keys) so a fresh install starts instead of
    # dying in a Pydantic ValidationError at import time (#157). Ephemeral
    # keys mean anything they encrypt/sign does not survive a restart.
    SECRET_KEY: Optional[str] = Field(
        default=None, description="Cryptographically secure random key for session management"
    )
    ENCRYPTION_KEY: Optional[str] = Field(
        default=None, description="Cryptographically secure random key for data encryption"
    )
    SESSION_TIMEOUT: int = Field(default=86400)

    # After the other field validators: the last one is the outermost and sees their errors.
    @field_validator("*", mode="wrap")
    @classmethod
    def _default_for_a_bad_value(
        cls, value: Any, handler: ValidatorFunctionWrapHandler, info: ValidationInfo
    ) -> Any:
        """Use the default when a value makes no sense, instead of not starting at all.

        A typo in .env, or a variable another program set for itself (DEBUG=*, PORT=tcp://...,
        DATABASE_URL=postgres://...), must not cost the user every tool. The value is left
        out of the message: it can hold a password.
        """
        name = info.field_name or ""
        try:
            result = handler(value)
        except ValidationError as e:
            problem = e.errors()[0]["msg"].removeprefix("Value error, ")
            SETTING_PROBLEMS[name] = problem
            default = cls.model_fields[name].get_default()
            logger.warning(f"Setting {name} is ignored, using the default: {problem}")
            return handler(default)
        SETTING_PROBLEMS.pop(name, None)
        return result

    @model_validator(mode="after")
    def _ensure_secret_keys(self):
        """Generate ephemeral keys when none are configured (#157)."""
        for field_name in ("SECRET_KEY", "ENCRYPTION_KEY"):
            if not getattr(self, field_name):
                setattr(self, field_name, _secrets.token_hex(32))
                logger.warning(
                    f"{field_name} is not set — generated an ephemeral random "
                    f"key for this process only. Sessions/encrypted data will "
                    f"not survive a restart. For persistence, add it to .env: "
                    f'python -c "import secrets; print(secrets.token_hex(32))"'
                )
        return self

    # Performance
    MAX_WORKERS: int = Field(default=4)
    CALCULATION_TIMEOUT: int = Field(default=10)

    # Monitoring
    SENTRY_DSN: Optional[str] = Field(default=None)
    PROMETHEUS_ENABLED: bool = Field(default=False)
    PROMETHEUS_PORT: int = Field(default=9090)

    model_config = ConfigDict(
        env_file=str(BASE_DIR / ".env"),  # Use absolute path
        env_file_encoding=env_encoding(BASE_DIR / ".env"),
        env_ignore_empty=True,  # "PORT=" means: not set
        case_sensitive=True,
        # Forward-compat: launcher-level flags like POE2_MCP_AUTO_UPDATE /
        # POE2_MCP_NO_CODE_CHECK / POE2_MCP_NO_DATA_FETCH live in os.environ
        # but aren't Settings fields. Without `extra='ignore'` pydantic
        # raises ValidationError on them. Also future-proofs any new
        # process-level env var we add without touching this class.
        extra="ignore",
    )


def load_yaml_config(config_path: str = "config.yaml") -> dict:
    """Load configuration from YAML file"""
    config_file = Path(config_path)
    if config_file.exists():
        try:
            loaded = yaml.safe_load(config_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, yaml.YAMLError) as e:
            logger.warning(f"{config_file} is ignored: {e}")
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


# Global settings instance
settings = Settings()

# Load additional YAML config if exists
yaml_config = load_yaml_config()


def get_setting(key: str, default=None):
    """
    Get setting from environment, YAML config, or default
    Priority: Environment > YAML > Default
    """
    # Try environment variable first
    if hasattr(settings, key):
        return getattr(settings, key)

    # Try YAML config
    if key in yaml_config:
        return yaml_config[key]

    return default


# Paths already defined at top of file
