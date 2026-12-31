from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import Any, TypeVar

from pydantic import BaseModel

from backend.core.config import settings
from backend.core.logging import logger

T = TypeVar("T", bound=BaseModel)

THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)


def strip_think_tags(text: str | None) -> str:
    if not text:
        return ""
    return THINK_TAG_RE.sub("", str(text)).strip()


def _extract_text_content(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return strip_think_tags(content)
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return strip_think_tags("\n".join(parts))
    return strip_think_tags(str(content))


def resolve_llm_provider() -> tuple[str, str]:
    """
    Xác định provider đang dùng theo biến môi trường:
    - LLM_PROVIDER=auto (mặc định): ưu tiên GEMINI_API_KEY -> GROQ_API_KEY -> Ollama local.
    - Có thể ép cứng bằng LLM_PROVIDER=gemini | groq | ollama.
    """
    provider = os.getenv("LLM_PROVIDER", "auto").strip().lower()
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()

    if provider == "gemini" or (provider == "auto" and gemini_key):
        return "gemini", os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    if provider == "groq" or (provider == "auto" and groq_key):
        return "groq", os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()

    return "ollama", settings.ollama_model


def get_active_llm_info() -> dict[str, str]:
    provider, model = resolve_llm_provider()
    return {"provider": provider, "model": model}


@lru_cache(maxsize=1)
def get_chat_llm() -> Any:
    provider, model = resolve_llm_provider()
    temperature = getattr(settings, "ollama_temperature", 0.2)

    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        api_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
        logger.info(f"Initializing Gemini LLM: model={model}")
        return ChatGoogleGenerativeAI(
            model=model,
            google_api_key=api_key,
            temperature=temperature,
        )

    if provider == "groq":
        from langchain_groq import ChatGroq

        api_key = os.getenv("GROQ_API_KEY", "").strip()
        logger.info(f"Initializing Groq LLM: model={model}")
        return ChatGroq(
            model=model,
            api_key=api_key,
            timeout=15, max_retries=0,
            temperature=temperature,
        )

    from langchain_ollama import ChatOllama

    logger.info(
        f"Initializing Ollama LLM: model={model}, num_ctx={settings.ollama_num_ctx}"
    )
    try:
        return ChatOllama(
            base_url=settings.ollama_base_url,
            model=model,
            temperature=temperature,
            num_ctx=settings.ollama_num_ctx,
            reasoning=False,
        )
    except TypeError:
        return ChatOllama(
            base_url=settings.ollama_base_url,
            model=model,
            temperature=temperature,
            num_ctx=settings.ollama_num_ctx,
        )


def _format_user_prompt(prompt: str) -> str:
    provider, _ = resolve_llm_provider()
    return f"/no_think\n{prompt}" if provider == "ollama" else prompt


def invoke_text(prompt: str) -> str:
    llm = get_chat_llm()
    msg = llm.invoke([{"role": "user", "content": _format_user_prompt(prompt)}])
    return _extract_text_content(getattr(msg, "content", ""))


def invoke_structured(prompt: str, schema: type[T]) -> T | None:
    """Ép LLM trả đúng JSON Schema theo Pydantic model."""
    if settings.space_demo and resolve_llm_provider()[0] == "groq" and not os.getenv("GROQ_API_KEY"):
        return None
    try:
        structured_llm = get_chat_llm().with_structured_output(schema)
        result = structured_llm.invoke([{"role": "user", "content": _format_user_prompt(prompt)}])
        return result
    except Exception as exc:
        logger.warning(f"Structured LLM call failed for {schema.__name__}: {type(exc).__name__}")
        return None