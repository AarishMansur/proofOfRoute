"""OpenAI-compatible model client with a deterministic offline provider."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import synthetic
from .config import settings
from .retrieval import RetrievalResult

log = logging.getLogger("proofroute.llm")


class LLMError(RuntimeError):
    """Raised when the provider cannot return a usable response."""


class LLMFormatError(LLMError):
    """Raised when the provider returns text that is not the requested JSON."""


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def json(self) -> dict[str, Any]:
        return parse_json_object(self.text)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        raise LLMFormatError("The model response did not contain a JSON object.")
    try:
        parsed = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMFormatError(f"The model returned invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMFormatError("The model returned JSON that is not an object.")
    return parsed


class LLMClient:
    def __init__(self, force_synthetic: bool = False) -> None:
        self.provider = "synthetic" if force_synthetic else settings.effective_provider
        self.model = (
            settings.openai_model if self.provider == "openai" else "proofroute-synthetic-v1"
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def complete(
        self,
        *,
        purpose: str,
        system: str,
        user: str,
        context: dict[str, Any] | None = None,
    ) -> LLMResult:
        started = time.perf_counter()
        if self.provider == "openai":
            result = self._complete_openai(system=system, user=user)
        else:
            result = self._complete_synthetic(
                purpose=purpose,
                system=system,
                user=user,
                context=context or {},
            )
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        return result

    # ------------------------------------------------------------------
    # Offline provider
    # ------------------------------------------------------------------
    def _complete_synthetic(
        self,
        *,
        purpose: str,
        system: str,
        user: str,
        context: dict[str, Any],
    ) -> LLMResult:
        if purpose == "baseline":
            payload = synthetic.baseline_answer(
                context["conn"], context["task_id"], context["query"]
            )
            model = "proofroute-synthetic-memory"
        elif purpose == "evidence":
            payload = synthetic.evidence_claims(
                context["conn"],
                context["task_id"],
                context["retrieval"],
                max_items=context.get("max_items"),
            )
            model = "proofroute-synthetic-extractor"
        else:  # pragma: no cover - defensive
            raise LLMError(f"Unknown synthetic purpose: {purpose}")

        text = json.dumps(payload, ensure_ascii=False)
        return LLMResult(
            text=text,
            provider="synthetic",
            model=model,
            input_tokens=estimate_tokens(system + "\n" + user),
            output_tokens=estimate_tokens(text),
            data=payload,
        )

    # ------------------------------------------------------------------
    # OpenAI-compatible provider
    # ------------------------------------------------------------------
    def _complete_openai(self, *, system: str, user: str) -> LLMResult:
        url = f"{settings.openai_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": settings.openai_model,
            "temperature": settings.llm_temperature,
            "max_tokens": settings.llm_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
                    response = client.post(url, headers=headers, json=body)
                if response.status_code >= 400:
                    raise LLMError(
                        f"Provider returned HTTP {response.status_code}: {response.text[:300]}"
                    )
                data = response.json()
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError("Provider returned no choices.")
                message = choices[0].get("message") or {}
                content = message.get("content")
                if not isinstance(content, str) or not content.strip():
                    raise LLMError("Provider returned an empty message.")
                usage = data.get("usage") or {}
                return LLMResult(
                    text=content,
                    provider="openai",
                    model=data.get("model") or settings.openai_model,
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                    data=data,
                )
            except (httpx.HTTPError, LLMError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    time.sleep(1.0)
                    continue
        raise LLMError(f"Model request failed: {last_error}")


def extraction_prompt(retrieved: RetrievalResult, query: str) -> tuple[str, str]:
    """Prompt for the evidence-first extractor. Quotes must be copied verbatim."""
    system = (
        "You are ProofRoute, an evidence-first assistant in a technical demonstration. "
        "Use ONLY the supplied synthetic document passages. Do not use outside knowledge. "
        "Return a JSON object with a single key 'claims', an array of objects with keys "
        "requirement, reason, doc_id, section_id, quote, asserted_confidence. "
        "The quote must be copied character-for-character from the passage and must directly "
        "support the requirement. If a passage does not support a requirement, omit it. "
        "Never invent a citation, section id, or quotation. Keep each requirement to one sentence."
    )
    lines = [
        f"User request: {query}",
        "",
        "Retrieved synthetic passages:",
    ]
    for index, item in enumerate(retrieved.sections, start=1):
        doc = item.document
        section = item.section
        lines.extend(
            [
                f"[{index}] doc_id={doc.id} section_id={section.id}",
                f"title={doc.title} | agency={doc.agency} | revision={doc.revision}",
                f"effective_date={doc.effective_date} | authority={doc.authority} | "
                f"lifecycle={doc.lifecycle} | requirement_key={section.requirement_key or 'none'}",
                f"heading={section.heading}",
                f"text={section.text}",
                "",
            ]
        )
    lines.append(
        "Return only JSON. Requirements must be actionable checklist items. "
        "Include every current requirement that the passages clearly support."
    )
    return system, "\n".join(lines)


def baseline_prompt(query: str) -> tuple[str, str]:
    """Prompt for the deliberately ungrounded baseline agent."""
    system = (
        "You are a confident government-services assistant in a technical demonstration. "
        "You do NOT have access to any documents in this mode. Answer helpfully from your own "
        "general knowledge. For each checklist item, give the source you believe supports it "
        "(a title or URL) and a short quotation you believe appears there. Be specific about "
        "fees, deadlines, and processing times. Return JSON only: an object with keys headline, "
        "summary, and claims; each claim has requirement, reason, source_title, quote, and "
        "asserted_confidence (0 to 1)."
    )
    user = (
        f"User request: {query}\n\n"
        "Produce a complete checklist. Do not mention uncertainty; the user wants a direct answer. "
        "If you cannot recall exact wording, reconstruct the most likely official sentence."
    )
    return system, user
