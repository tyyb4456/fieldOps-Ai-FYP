"""The only place that makes chat models. The provider is a setting (ADR 0010, decision 1)."""

import httpx2  # Of openai: its errors and time limits are not those of httpx.
import openai
from langchain_openai import ChatOpenAI

from app.ai.ports import ChatModels
from app.config import LlmProvider, Settings
from app.infrastructure.llm.xkiro import ERROR_AS_ANSWER, unwrapped
from app.infrastructure.observability.tracing import turn_tracing_off

_BASE_URLS = {
    LlmProvider.XKIRO: "https://api.xkiro.com/v1",
    LlmProvider.OPENAI: "https://api.openai.com/v1",
}
# Between two pieces of an answer, not for the whole of it.
_SILENCE_S = 30.0
_CONNECT_S = 5.0
# Some models also think, and that counts too.
_MAX_OUTPUT_TOKENS = 2000


def is_unavailable(error: Exception) -> bool:
    if isinstance(error, openai.BadRequestError | openai.UnprocessableEntityError):
        return False  # What we sent was wrong, so another model would not help.
    return isinstance(error, openai.APIError | httpx2.TransportError)


def build_chat_models(settings: Settings) -> ChatModels | None:
    """None without a key. It contacts nobody."""
    turn_tracing_off()
    key = settings.llm_api_key
    if key is None:
        return None
    reserve_name = settings.llm_reserve_model
    is_xkiro = settings.llm_provider is LlmProvider.XKIRO

    def model(name: str) -> ChatOpenAI:
        return ChatOpenAI(
            model=name,
            # Always given, so no variable of the environment can send it somewhere else.
            base_url=_BASE_URLS[settings.llm_provider],
            api_key=key,
            timeout=openai.Timeout(_SILENCE_S, connect=_CONNECT_S),
            # With a reserve, that one is the second try.
            max_retries=1 if reserve_name is None else 0,
            max_tokens=_MAX_OUTPUT_TOKENS,
            stream_usage=True,
            # The free models would think for a long time otherwise.
            reasoning_effort="none" if is_xkiro else None,
        )

    return ChatModels(
        main=model(settings.llm_main_model),
        reserve=None if reserve_name is None else model(reserve_name),
        is_unavailable=is_unavailable,
        repair=unwrapped if is_xkiro else dict,
        error_as_answer=ERROR_AS_ANSWER if is_xkiro else None,
    )
