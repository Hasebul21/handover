"""Read RUN_COST_LIMIT_USD from .env or the process environment, and nothing else.

The same file holds the model key. This module declares one variable and ignores every
other line, so the key is never returned, printed or put in an error.
"""

import math
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

COST_LIMIT_VARIABLE = "RUN_COST_LIMIT_USD"
DEFAULT_ENV_FILE = Path(".env")


class _CostLimit(BaseSettings):
    """The one variable that is read. The process environment beats the file."""

    model_config = SettingsConfigDict(extra="ignore")

    run_cost_limit_usd: str | None = None


def read_cost_limit(
    env_file: Path | str | None = DEFAULT_ENV_FILE,
) -> tuple[float | None, list[str]]:
    """The cost limit in US dollars, or None when none is set, and any problems with it."""
    path = Path(env_file) if env_file is not None else None
    if path is not None and path.is_dir():
        return None, [f"{COST_LIMIT_VARIABLE}: the env file cannot be read"]
    try:
        raw = _CostLimit(_env_file=path).run_cost_limit_usd
    except (OSError, UnicodeError):
        return None, [f"{COST_LIMIT_VARIABLE}: the env file cannot be read"]
    if raw is None or not raw.strip():
        return None, []
    try:
        value = float(raw.strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value <= 0:
        return None, [f"{COST_LIMIT_VARIABLE}: must be a positive number of US dollars"]
    return value, []
