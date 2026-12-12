from __future__ import annotations

import re
from functools import lru_cache
from typing import TypeVar

from langchain_ollama import ChatOllama
from pydantic import BaseModel

from backend.core.config import settings
from backend.core.logging import logger

T = TypeVar("T", bound=BaseModel)

THINK_TAG_RE = re.compile(r"<think>[\s\S]*?</think>", re.IGNORECASE)


def strip_think_tags(text: str | None) -> str:
    if not text:
        return ""
    return THINK_TAG_RE.sub("", str(text)).strip()


@lru_cache(maxsize=1)
def get_chat_llm() -> ChatOllama:
    logger.info(
        f"Initializing Ollama LLM: model={settings.ollama_model}, num_ctx={settings.ollama_num_ctx}"
    )
    # Tắt reasoning/thinking trên Ollama để phản hồi nhanh trong 1-2s trên RTX 3050
    try:
        return ChatOllama(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            temperature=settings.ollama_temperature,
            num_ctx=settings.ollama_num_ctx,
            reasoning=False,
        )
    except TypeError:
        return ChatOllama(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
            temperature=settings.ollama_temperature,
            num_ctx=settings.ollama_num_ctx,
        )


def invoke_text(prompt: str) -> str:
    llm = get_chat_llm()
    msg = llm.invoke([{"role": "user", "content": f"/no_think\n{prompt}"}])
    return strip_think_tags(getattr(msg, "content", ""))


def invoke_structured(prompt: str, schema: type[T]) -> T | None:
    """Ép Ollama trả đúng JSON Schema theo Pydantic model, không cần regex parse."""
    try:
        structured_llm = get_chat_llm().with_structured_output(schema)
        result = structured_llm.invoke([{"role": "user", "content": f"/no_think\n{prompt}"}])
        return result
    except Exception as exc:
        logger.warning(f"Structured LLM call failed for {schema.__name__}: {exc}")
        return None