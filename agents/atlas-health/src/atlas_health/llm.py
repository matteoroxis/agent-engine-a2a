"""LLM for atlas-health."""

from __future__ import annotations

import os

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

MODEL = "claude-sonnet-5"


def build_llm() -> BaseChatModel:
    # app.llm() runs the real call in the tool sandbox. The entrypoint also runs in the
    # agent sandbox, so a missing key here must not fail the build of the graph.
    return ChatAnthropic(
        model_name=MODEL,
        api_key=SecretStr(os.environ.get("LLM_API_KEY", "unset")),
    )
