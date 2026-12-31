"""LLM enrichment service for optional agent rationale augmentation."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

import httpx

from autoapply_agent.adapters.base import JobCandidate
from autoapply_agent.core.config import Settings

# Current models think before answering and count those tokens against the output
# limit, so the cap leaves room for low-effort reasoning plus a 1-2 sentence reply.
_MAX_OUTPUT_TOKENS = 1024
_GEMINI_GENERATION = re.compile(r"^gemini-(\d+)")
# Google documents Gemini Helium as a Gemini 4 model, but its id has no number.
_GEMINI_HELIUM = re.compile(r"^gemini-helium(?:-|$)")
# OpenAI models that cannot turn reasoning off: the API rejects reasoning_effort
# "none", and OpenAI's GPT-6.2/6.3 migration guides say to send "low" instead of "none"
# or "minimal". Gateway ids such as "openai/gpt-6.3-astra" match too.
_GPT_ALWAYS_REASONS = re.compile(r"(?:^|/)gpt-(?:6\.[2-9]|6\.1-sol|6-astra)(?:-|$)")
_GPT_EFFORTS_BELOW_LOW = frozenset({"none", "minimal"})


def _gemini_generation(model: str) -> int:
    """Return the major Gemini generation of a model id.

    Args:
        model: Gemini model id, such as ``gemini-helium`` or ``gemini-3.8-flash``.

    Returns:
        The generation number, or 0 when the id does not tell (``gemini-flash-latest``).
    """

    if _GEMINI_HELIUM.match(model):
        return 4
    match = _GEMINI_GENERATION.match(model)
    return int(match.group(1)) if match else 0


@dataclass(frozen=True, slots=True)
class LLMEnrichmentResult:
    """Represents one normalized LLM enrichment output."""

    provider: str
    model: str
    summary: str


class LLMEnrichmentService:
    """Call configured LLM providers and normalize response content."""

    def __init__(self, settings: Settings) -> None:
        """Initialize LLM enrichment service from application settings.

        Args:
            settings: Application configuration.
        """

        self._settings = settings

    async def enrich_job_decision(
        self,
        job_candidate: JobCandidate,
        query: str | None,
        deterministic_rationale: list[str],
    ) -> LLMEnrichmentResult | None:
        """Generate optional LLM summary for a job decision.

        Args:
            job_candidate: Candidate selected by source adapters.
            query: User search objective.
            deterministic_rationale: Existing non-LLM rationale lines.

        Returns:
            Normalized enrichment result when provider call succeeds, else None.
        """

        prompt = self._build_prompt(job_candidate, query, deterministic_rationale)
        try:
            if self._settings.llm_provider == "gemini":
                return await self._call_gemini(prompt)
            if self._settings.llm_provider == "kimi":
                return await self._call_kimi(prompt)
            if self._settings.llm_provider == "claude":
                return await self._call_claude(prompt)
            if self._settings.llm_provider == "gpt":
                return await self._call_gpt(prompt)
            return None
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError):
            return None

    @staticmethod
    def _build_prompt(
        job_candidate: JobCandidate,
        query: str | None,
        deterministic_rationale: list[str],
    ) -> str:
        """Build compact prompt for provider-agnostic decision enrichment."""

        query_text = query or "general engineering relevance"
        rationale_blob = "\n".join(f"- {line}" for line in deterministic_rationale)
        return (
            "You are an AI career assistant. "
            "Provide a compact 1-2 sentence assessment for this role.\n"
            f"Query: {query_text}\n"
            f"Title: {job_candidate.title}\n"
            f"Company: {job_candidate.company or 'unknown'}\n"
            f"Location: {job_candidate.location or 'unknown'}\n"
            "Current deterministic rationale:\n"
            f"{rationale_blob}\n"
            "Output only the assessment text."
        )

    async def _call_gemini(self, prompt: str) -> LLMEnrichmentResult | None:
        """Call Google Gemini REST API and normalize returned summary."""

        api_key = self._settings.gemini_api_key
        if not api_key:
            return None
        model = self._settings.gemini_model
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        )
        generation = _gemini_generation(model)
        generation_config: dict[str, object] = {}
        # Google's Gemini 4 guidance: keep the default output limit and lower
        # thinkingLevel instead, because a small cap can end the turn with MAX_TOKENS
        # and no text while the thinking tokens are still billed.
        if generation < 4:
            generation_config["maxOutputTokens"] = _MAX_OUTPUT_TOKENS
        if generation >= 3:
            # Gemini 3.6+ ignores custom sampling values; steer cost via thinking.
            generation_config["thinkingConfig"] = {"thinkingLevel": "LOW"}
        payload: dict[str, object] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
        timeout = httpx.Timeout(self._settings.llm_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(endpoint, params={"key": api_key}, json=payload)
            response.raise_for_status()
            body = response.json()
        candidate = body["candidates"][0]
        # Text can precede a stop such as MAX_TOKENS or SAFETY; only STOP completes it.
        if "finishReason" in candidate and candidate["finishReason"] != "STOP":
            return None
        parts = candidate["content"]["parts"]
        summary = self._extract_text_from_parts(parts)
        if not summary:
            return None
        return LLMEnrichmentResult(provider="gemini", model=model, summary=summary)

    async def _call_kimi(self, prompt: str) -> LLMEnrichmentResult | None:
        """Call Kimi (Moonshot) OpenAI-compatible chat completions API.

        Current Kimi models fix ``temperature``/``top_p`` server-side and reject other
        values, so no sampling parameters are sent. K3-series models always reason;
        a low ``reasoning_effort`` keeps short summaries fast and cheap.
        """

        model = self._settings.kimi_model
        options: dict[str, object]
        if model.startswith("kimi-k3"):
            options = {"reasoning_effort": "low", "max_completion_tokens": _MAX_OUTPUT_TOKENS}
        else:
            options = {"max_tokens": _MAX_OUTPUT_TOKENS}
        return await self._call_openai_compatible(
            provider="kimi",
            api_key=self._settings.kimi_api_key,
            model=model,
            base_url=self._settings.kimi_base_url,
            prompt=prompt,
            options=options,
        )

    async def _call_gpt(self, prompt: str) -> LLMEnrichmentResult | None:
        """Call GPT through an OpenAI-compatible chat completions API.

        ``OPENAI_REASONING_EFFORT`` is sent as ``reasoning_effort`` when set;
        ``temperature`` is only sent with ``none``, as OpenAI rejects sampling
        parameters while reasoning is on. GPT-6.2, GPT-6.1 Sol and GPT-6 Astra
        always reason, so ``none`` and ``minimal`` are sent as ``low`` for them. No
        tools are sent, so Chat Completions also works for GPT-6.2, which only
        accepts tool calls through the Responses API.
        """

        model = self._settings.openai_model
        effort = self._settings.openai_reasoning_effort.strip()
        if effort in _GPT_EFFORTS_BELOW_LOW and _GPT_ALWAYS_REASONS.search(model):
            effort = "low"
        options: dict[str, object] = {"max_completion_tokens": _MAX_OUTPUT_TOKENS}
        if effort:
            options["reasoning_effort"] = effort
        if effort == "none":
            options["temperature"] = 0.2
        return await self._call_openai_compatible(
            provider="gpt",
            api_key=self._settings.openai_api_key,
            model=model,
            base_url=self._settings.openai_base_url,
            prompt=prompt,
            options=options,
        )

    async def _call_openai_compatible(
        self,
        *,
        provider: str,
        api_key: str | None,
        model: str,
        base_url: str,
        prompt: str,
        options: Mapping[str, object],
    ) -> LLMEnrichmentResult | None:
        """Call an OpenAI-compatible chat completions endpoint.

        Args:
            provider: Provider label for the result.
            api_key: Bearer token; the call is skipped when missing.
            model: Model id.
            base_url: API base URL.
            prompt: User prompt.
            options: Provider-specific request fields (token cap, reasoning, sampling).

        Returns:
            Normalized enrichment result, or None without a usable reply.
        """

        if not api_key:
            return None
        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        payload: dict[str, object] = {
            "model": model,
            "messages": [
                {"role": "system", "content": "You produce concise role-fit summaries."},
                {"role": "user", "content": prompt},
            ],
            **options,
        }
        headers = {"Authorization": f"Bearer {api_key}"}
        timeout = httpx.Timeout(self._settings.llm_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
        choice = body["choices"][0]
        # Gateways can omit the reason; a cut-off or filtered reply reports another one.
        if "finish_reason" in choice and choice["finish_reason"] != "stop":
            return None
        summary = self._normalize_text(choice["message"]["content"])
        if not summary:
            return None
        return LLMEnrichmentResult(provider=provider, model=model, summary=summary)

    async def _call_claude(self, prompt: str) -> LLMEnrichmentResult | None:
        """Call Anthropic Claude Messages API and normalize summary text."""

        api_key = self._settings.claude_api_key
        if not api_key:
            return None
        model = self._settings.claude_model
        endpoint = "https://api.anthropic.com/v1/messages"
        # Claude 5.5 models return 400 for any non-default sampling value, and their
        # (default-on) thinking counts toward max_tokens; effort steers the cost.
        payload: dict[str, object] = {
            "model": model,
            "max_tokens": _MAX_OUTPUT_TOKENS,
            "messages": [{"role": "user", "content": prompt}],
        }
        effort = self._settings.claude_effort.strip()
        if effort:
            payload["output_config"] = {"effort": effort}
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        timeout = httpx.Timeout(self._settings.llm_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(endpoint, headers=headers, json=payload)
            response.raise_for_status()
            body = response.json()
        # This one-shot request sets neither tools nor stop sequences. Older
        # replies can omit the reason, but only end_turn confirms completion.
        if not isinstance(body, dict) or body.get("stop_reason", "end_turn") != "end_turn":
            return None
        chunks = body["content"]
        summary = self._extract_anthropic_text(chunks)
        if not summary:
            return None
        return LLMEnrichmentResult(provider="claude", model=model, summary=summary)

    @staticmethod
    def _extract_text_from_parts(parts: list[dict[str, object]]) -> str | None:
        """Extract visible answer text from a Gemini part list, skipping thought summaries."""

        text_segments: list[str] = []
        for part in parts:
            if not isinstance(part, dict) or part.get("thought") is True:
                continue
            text_value = part.get("text")
            if isinstance(text_value, str) and text_value.strip():
                text_segments.append(text_value.strip())
        return " ".join(text_segments) or None

    @staticmethod
    def _extract_anthropic_text(chunks: object) -> str | None:
        """Extract text content from Anthropic message content chunks."""

        if not isinstance(chunks, list):
            return None

        segments: list[str] = []
        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue
            if chunk.get("type") == "text":
                text_value = chunk.get("text")
                if isinstance(text_value, str) and text_value.strip():
                    segments.append(text_value.strip())
        return " ".join(segments) or None

    @staticmethod
    def _normalize_text(value: object) -> str | None:
        """Normalize a provider response text into a compact string.

        OpenAI-compatible gateways (LiteLLM, vLLM, OpenRouter) may return
        ``message.content`` either as a bare string or as a list of structured
        content parts such as ``[{"type": "text", "text": "..."}]``. Both bare
        string list items and structured part dicts are supported so a
        structured payload is not silently discarded.

        Args:
            value: Raw content value from the provider response.

        Returns:
            Joined, stripped text when derivable, else None.
        """

        if isinstance(value, str):
            normalized = value.strip()
            return normalized or None
        if isinstance(value, list):
            segments: list[str] = []
            for item in value:
                if isinstance(item, str) and item.strip():
                    segments.append(item.strip())
                elif isinstance(item, dict):
                    text_value = item.get("text")
                    if isinstance(text_value, str) and text_value.strip():
                        segments.append(text_value.strip())
            if segments:
                return " ".join(segments)
        return None
