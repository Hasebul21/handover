"""The live model client: one OpenAI-compatible endpoint, set in .env.

One `complete()` is one HTTP request. The SDK's own retries are off (`max_retries=0`), so
the retry policy lives in `model_call` and every attempt is a traced call. Every failure
becomes a `ModelError` with a fixed class. The key goes only into the Authorization
header: it is never in a repr, an error, a log line or a trace.

Every request asks for strict structured output with the call's JSON schema, and carries
the OpenRouter provider preference `data_collection: "deny"`, so the request is routed only
to providers that do not store or train on the data. `require_parameters: true` keeps it
off providers that would ignore the schema. Both settings come from OpenRouter's provider
routing documentation, read on November 28, 2026.
"""

import json
import math
from pathlib import Path
from typing import Any

import httpx2
import openai
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from handover.runtime.model import ModelError, ModelReply, ModelRequest

NO_DATA_COLLECTION: dict[str, Any] = {"data_collection": "deny", "require_parameters": True}
PER_MTOK = 1_000_000
DEFAULT_ENV_FILE = Path(".env")


class SettingsError(Exception):
    """A model setting is missing or invalid. The message names variables, never values."""


class ModelSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)
    # The model for the routing call only. None means the router uses `model`.
    router_model: str | None = Field(default=None, min_length=1)
    api_key: SecretStr
    price_input_per_mtok: float = Field(gt=0, allow_inf_nan=False)
    price_output_per_mtok: float = Field(gt=0, allow_inf_nan=False)
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout_s: float = Field(default=30.0, gt=0, le=600)


class _EnvSettings(BaseSettings):
    """The model variables in .env or the process environment. Other lines are ignored."""

    model_config = SettingsConfigDict(extra="ignore")

    model_base_url: str | None = None
    model_name: str | None = None
    router_model_name: str | None = None
    model_api_key: SecretStr | None = None
    model_price_input_usd_per_mtok: str | None = None
    model_price_output_usd_per_mtok: str | None = None
    model_temperature: str | None = None
    model_timeout_s: str | None = None


_ENV_NAMES = {
    "base_url": "MODEL_BASE_URL",
    "model": "MODEL_NAME",
    "router_model": "ROUTER_MODEL_NAME",
    "api_key": "MODEL_API_KEY",
    "price_input_per_mtok": "MODEL_PRICE_INPUT_USD_PER_MTOK",
    "price_output_per_mtok": "MODEL_PRICE_OUTPUT_USD_PER_MTOK",
    "temperature": "MODEL_TEMPERATURE",
    "timeout_s": "MODEL_TIMEOUT_S",
}


def read_model_name(env_file: Path | str | None = DEFAULT_ENV_FILE) -> str | None:
    """The model name in the env file and nothing else, so a report can name the model.

    Only `MODEL_NAME` is returned. The key is never read into the result."""
    try:
        env = _EnvSettings(_env_file=Path(env_file) if env_file is not None else None)
    except (OSError, UnicodeError, ValidationError):
        return None
    name = (env.model_name or "").strip()
    return name or None


def load_model_settings(env_file: Path | str | None = DEFAULT_ENV_FILE) -> ModelSettings:
    """Read the model settings. A missing or bad value raises SettingsError by name only."""
    try:
        env = _EnvSettings(_env_file=Path(env_file) if env_file is not None else None)
    except (OSError, UnicodeError, ValidationError):
        raise SettingsError("the model settings in the env file cannot be read") from None
    key = env.model_api_key
    values: dict[str, Any] = {
        "base_url": env.model_base_url,
        "model": env.model_name,
        "router_model": (env.router_model_name or "").strip() or None,
        "api_key": key if key is not None and key.get_secret_value().strip() else None,
        "price_input_per_mtok": _number(env.model_price_input_usd_per_mtok),
        "price_output_per_mtok": _number(env.model_price_output_usd_per_mtok),
        "temperature": _number(env.model_temperature),
        "timeout_s": _number(env.model_timeout_s),
    }
    problems = [
        f"{_ENV_NAMES[k]} is not set" for k in _ENV_NAMES if k in _REQUIRED and not values[k]
    ]
    if problems:
        raise SettingsError("; ".join(problems))
    try:
        return ModelSettings(**{k: v for k, v in values.items() if v is not None})
    except ValidationError as exc:
        names = sorted({_ENV_NAMES.get(str(e["loc"][0]), "a model setting") for e in exc.errors()})
        raise SettingsError("; ".join(f"{n} has a bad value" for n in names)) from None


_REQUIRED = ("base_url", "model", "api_key", "price_input_per_mtok", "price_output_per_mtok")


def _number(raw: str | None) -> float | str | None:
    """A float, or the raw text so validation reports it, or None when unset."""
    if raw is None or not raw.strip():
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return raw
    return value if math.isfinite(value) else raw


class LiveModel:
    impl = "live"

    def __init__(self, settings: ModelSettings, *, http_client: Any = None) -> None:
        self.name = settings.model
        self._settings = settings
        if http_client is None:
            # No kept-alive connection and no redirects: one model call is one connection,
            # so the transport counter can match connections to calls (T-2).
            http_client = httpx2.AsyncClient(
                limits=httpx2.Limits(max_keepalive_connections=0),
                follow_redirects=False,
                timeout=settings.timeout_s,
            )
        self._client = openai.AsyncOpenAI(
            api_key=settings.api_key.get_secret_value(),
            base_url=settings.base_url,
            max_retries=0,
            timeout=settings.timeout_s,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        return f"LiveModel(model={self.name!r})"

    @property
    def base_url(self) -> str:
        """The provider endpoint, so the transport counter can tell model connections."""
        return str(self._settings.base_url)

    @property
    def router_name(self) -> str | None:
        """The model for the routing call, or None when `ROUTER_MODEL_NAME` is unset."""
        return self._settings.router_model

    @property
    def sdk_max_retries(self) -> int:
        return self._client.max_retries

    def max_cost_usd(self, request: ModelRequest) -> float:
        """An upper bound: every input byte as a token, and every allowed output token."""
        s = self._settings
        input_bound = len(request.canonical_bytes()) * s.price_input_per_mtok / PER_MTOK
        return input_bound + request.max_tokens * s.price_output_per_mtok / PER_MTOK

    def request_body(self, request: ModelRequest) -> dict[str, Any]:
        """The keyword arguments of the SDK call. The key is not among them."""
        # Order: what stays the same between calls first (the model, then the schema), then
        # the messages, whose last part is the email. No tools: the model never calls one.
        body: dict[str, Any] = {"model": request.model or self._settings.model}
        if request.schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name or "reply",
                    "strict": True,
                    "schema": request.schema,
                },
            }
        body["messages"] = request.messages
        body["max_tokens"] = request.max_tokens
        body["extra_body"] = {"provider": dict(NO_DATA_COLLECTION)}
        if self._settings.temperature is not None:
            body["temperature"] = self._settings.temperature
        return body

    async def complete(self, request: ModelRequest) -> ModelReply:
        error: ModelError | None = None
        try:
            response = await self._client.chat.completions.create(**self.request_body(request))
        except openai.APITimeoutError:
            error = ModelError("timeout")
        except openai.APIConnectionError:
            error = ModelError("network")
        except openai.APIStatusError as exc:
            error = _status_error(exc.status_code, exc.body, exc.response.headers)
        # Raised outside the except block, so no SDK exception, request or header is chained.
        if error is not None:
            raise error
        return self._reply(response)

    def _reply(self, response: Any) -> ModelReply:
        tokens_in, tokens_out, cost = self._usage(getattr(response, "usage", None))
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise ModelError("empty", tokens_in=tokens_in, cost_usd=cost)
        choice = choices[0]
        message = choice.message
        finish = choice.finish_reason
        spent = {"tokens_in": tokens_in, "cost_usd": cost}
        if finish == "length":
            raise ModelError("truncated", **spent)
        if finish == "content_filter" or getattr(message, "refusal", None):
            raise ModelError("refused", **spent)
        if finish == "error":
            raise ModelError("provider_5xx", **spent)
        text = message.content
        if text is None or not text.strip():
            raise ModelError("empty", **spent)
        try:
            content = json.loads(text, parse_constant=_reject_constant)
        except ValueError:
            content = None
        if not isinstance(content, dict):
            raise ModelError("schema_invalid", raw_text=text, **spent)
        return ModelReply(
            content=content,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost,
            cached_tokens=_cached_tokens(getattr(response, "usage", None)),
        )

    def _usage(self, usage: Any) -> tuple[int, int, float]:
        if usage is None:
            return 0, 0, 0.0
        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        # OpenRouter reports the charge as usage.cost, in credits, where one credit is one
        # US dollar. Without it, the cost comes from the configured price.
        cost = getattr(usage, "cost", None)
        if not isinstance(cost, int | float) or not math.isfinite(cost) or cost < 0:
            s = self._settings
            cost = (
                tokens_in * s.price_input_per_mtok + tokens_out * s.price_output_per_mtok
            ) / PER_MTOK
        return tokens_in, tokens_out, float(cost)


def _cached_tokens(usage: Any) -> int | None:
    """The cached prompt tokens, from `usage.prompt_tokens_details.cached_tokens`.

    That is the field name in a live OpenRouter response (November 28, 2026). A response
    without it gives None, so the trace logs nothing instead of a guess.
    """
    details = getattr(usage, "prompt_tokens_details", None)
    count = getattr(details, "cached_tokens", None)
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None
    return count


def _reject_constant(name: str) -> Any:
    """NaN and Infinity are not JSON. A reply that uses them is invalid."""
    raise ValueError(f"not a JSON number: {name}")


def _status_error(status: int, body: Any, headers: Any) -> ModelError:
    error = body.get("error", body) if isinstance(body, dict) else {}
    error = error if isinstance(error, dict) else {}
    message = str(error.get("message", "")).lower()
    metadata = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
    kind = str(error.get("type", "") or error.get("error_type", "")).lower()
    if status == 401:
        return ModelError("auth", http_status=status)
    if status == 402:
        limited = "limit" in message or "limit" in metadata or "limit_source" in metadata
        return ModelError("spending_limit" if limited else "quota", http_status=status)
    if status == 403:
        refused = (
            "reasons" in metadata
            or "flagged" in message
            or kind in ("refusal", "content_policy_violation")
        )
        return ModelError("refused" if refused else "auth", http_status=status)
    if status in (408, 504):
        return ModelError("timeout", http_status=status)
    if status == 429:
        return ModelError("rate_limit", http_status=status, retry_after_s=_retry_after(headers))
    if status in (503, 529):
        return ModelError("overloaded", http_status=status)
    if status >= 500:
        return ModelError("provider_5xx", http_status=status)
    return ModelError("bad_request", http_status=status)


def _retry_after(headers: Any) -> float | None:
    raw = headers.get("retry-after") if headers is not None else None
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None  # an HTTP date is not used: the default backoff applies
    return value if math.isfinite(value) and value >= 0 else None
