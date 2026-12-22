from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.harness.tools import ToolSpec

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class LLMResponse:
    content: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    latency_ms: int = 0
    provider: str = "simulator"
    model_used: str = ""
    aborted: bool = False


def _estimate_tokens(obj: Any) -> int:
    text = obj if isinstance(obj, str) else json.dumps(obj, default=str)
    return max(12, len(text) // 4)


class LLMClient:
    """Thin LLM wrapper returning structured assistant content, tool_calls, and exact token usage.

    Supports:
      - Google Gemini (`google-genai`) when GEMINI_API_KEY is configured
      - OpenAI Chat Completions when OPENAI_API_KEY is configured
      - Anthropic Messages API when ANTHROPIC_API_KEY is configured
      - Deterministic Policy-Aware Simulator fallback so local demos and tests
        run reliably out of the box with zero paid API keys.
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._genai_client: Any | None = None

    async def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        step_index: int,
    ) -> LLMResponse:
        strict = self.settings.require_live_apis

        if model.startswith("gemini-"):
            if not self.settings.gemini_api_key:
                if strict:
                    raise RuntimeError(
                        f"REQUIRE_LIVE_APIS=true: GEMINI_API_KEY is required for model '{model}'."
                    )
            else:
                try:
                    return await self._call_gemini(messages, tools, model, step_index)
                except Exception as exc:
                    if strict:
                        raise RuntimeError(
                            f"REQUIRE_LIVE_APIS=true: Gemini LLM call failed for '{model}': {exc}"
                        ) from exc
                    logger.warning("Gemini LLM call failed (%s); falling back to simulator.", exc)

        elif model.startswith("gpt-") or model.startswith("o1") or model.startswith("o3"):
            if not self.settings.openai_api_key:
                if strict:
                    raise RuntimeError(
                        f"REQUIRE_LIVE_APIS=true: OPENAI_API_KEY is required for model '{model}'."
                    )
            else:
                try:
                    return await self._call_openai(messages, tools, model)
                except Exception as exc:
                    if strict:
                        raise RuntimeError(
                            f"REQUIRE_LIVE_APIS=true: OpenAI LLM call failed for '{model}': {exc}"
                        ) from exc
                    logger.warning("OpenAI LLM call failed (%s); falling back to simulator.", exc)

        elif model.startswith("claude-"):
            if not self.settings.anthropic_api_key:
                if strict:
                    raise RuntimeError(
                        f"REQUIRE_LIVE_APIS=true: ANTHROPIC_API_KEY is required for model '{model}'."
                    )
            else:
                try:
                    return await self._call_anthropic(messages, tools, model)
                except Exception as exc:
                    if strict:
                        raise RuntimeError(
                            f"REQUIRE_LIVE_APIS=true: Anthropic LLM call failed for '{model}': {exc}"
                        ) from exc
                    logger.warning("Anthropic LLM call failed (%s); falling back to simulator.", exc)

        elif strict:
            raise RuntimeError(
                f"REQUIRE_LIVE_APIS=true: Unsupported live model provider for '{model}'."
            )

        return self._simulate_response(messages, tools, model, step_index)

    # ------------------------------------------------------------------
    # Live Providers
    # ------------------------------------------------------------------
    async def _call_gemini(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        step_index: int,
    ) -> LLMResponse:
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        if self._genai_client is None:
            self._genai_client = genai.Client(api_key=self.settings.gemini_api_key)

        system_instruction = ""
        contents: list[types.Content] = []
        for msg in messages:
            role = msg["role"]
            if role == "system":
                system_instruction = msg.get("content", "")
            elif role == "user":
                contents.append(
                    types.Content(role="user", parts=[types.Part.from_text(text=msg.get("content", ""))])
                )
            elif role == "assistant":
                parts: list[types.Part] = []
                if msg.get("content"):
                    parts.append(types.Part.from_text(text=msg["content"]))
                for tc in msg.get("tool_calls") or []:
                    fn = tc["function"]
                    args = (
                        json.loads(fn["arguments"])
                        if isinstance(fn["arguments"], str)
                        else fn["arguments"]
                    )
                    parts.append(types.Part.from_function_call(name=fn["name"], args=args))
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                tool_data = msg.get("content", "{}")
                try:
                    parsed = json.loads(tool_data) if isinstance(tool_data, str) else tool_data
                except Exception:
                    parsed = {"result": str(tool_data)}
                if not isinstance(parsed, dict):
                    parsed = {"result": parsed}
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_function_response(
                                name=msg.get("name", "tool"),
                                response=parsed,
                            )
                        ],
                    )
                )

        declarations = [
            types.FunctionDeclaration(
                name=t.name,
                description=t.description,
                parameters=t.parameters,
            )
            for t in tools
        ]
        config = types.GenerateContentConfig(
            system_instruction=system_instruction or None,
            tools=[types.Tool(function_declarations=declarations)] if declarations else None,
            temperature=0.2,
        )

        start = time.perf_counter()
        resp = await asyncio.to_thread(
            self._genai_client.models.generate_content,
            model=model,
            contents=contents,
            config=config,
        )
        elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))

        tool_calls: list[dict[str, Any]] = []
        text_parts: list[str] = []
        if resp.candidates:
            for part in resp.candidates[0].content.parts:
                if getattr(part, "function_call", None):
                    fc = part.function_call
                    tool_calls.append(
                        {
                            "id": f"call_step_{step_index}_{len(tool_calls)}",
                            "type": "function",
                            "function": {
                                "name": fc.name,
                                "arguments": json.dumps(dict(fc.args or {})),
                            },
                        }
                    )
                elif getattr(part, "text", None):
                    text_parts.append(part.text)

        usage = getattr(resp, "usage_metadata", None)
        prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or _estimate_tokens(messages))
        completion_tokens = int(
            getattr(usage, "candidates_token_count", 0)
            or _estimate_tokens(text_parts or tool_calls)
        )
        total_tokens = int(getattr(usage, "total_token_count", 0) or (prompt_tokens + completion_tokens))

        return LLMResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=elapsed_ms,
            provider="gemini",
            model_used=model,
        )

    async def _call_openai(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
    ) -> LLMResponse:
        start = time.perf_counter()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                json={
                    "model": model,
                    "messages": messages,
                    "tools": [t.to_openai_schema() for t in tools],
                    "temperature": 0.2,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))
        choice_msg = data["choices"][0]["message"]
        usage = data.get("usage", {})
        prompt_tokens = int(usage.get("prompt_tokens", _estimate_tokens(messages)))
        completion_tokens = int(usage.get("completion_tokens", _estimate_tokens(choice_msg)))
        return LLMResponse(
            content=choice_msg.get("content") or "",
            tool_calls=choice_msg.get("tool_calls") or [],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=int(usage.get("total_tokens", prompt_tokens + completion_tokens)),
            latency_ms=elapsed_ms,
            provider="openai",
            model_used=model,
        )

    async def _call_anthropic(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
    ) -> LLMResponse:
        system_prompt = ""
        anth_messages: list[dict[str, Any]] = []
        for msg in messages:
            if msg["role"] == "system":
                system_prompt = msg.get("content", "")
            elif msg["role"] == "user":
                anth_messages.append({"role": "user", "content": msg.get("content", "")})
            elif msg["role"] == "assistant":
                blocks: list[dict[str, Any]] = []
                if msg.get("content"):
                    blocks.append({"type": "text", "text": msg["content"]})
                for tc in msg.get("tool_calls") or []:
                    fn = tc["function"]
                    args = (
                        json.loads(fn["arguments"])
                        if isinstance(fn["arguments"], str)
                        else fn["arguments"]
                    )
                    blocks.append(
                        {"type": "tool_use", "id": tc["id"], "name": fn["name"], "input": args}
                    )
                anth_messages.append({"role": "assistant", "content": blocks})
            elif msg["role"] == "tool":
                anth_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg["tool_call_id"],
                                "content": msg.get("content", ""),
                            }
                        ],
                    }
                )

        anth_tools = [
            {"name": t.name, "description": t.description, "input_schema": t.parameters}
            for t in tools
        ]
        start = time.perf_counter()
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.settings.anthropic_api_key,
                    "anthropic-version": "2023-06-01",
                },
                json={
                    "model": model,
                    "max_tokens": 1024,
                    "system": system_prompt,
                    "messages": anth_messages,
                    "tools": anth_tools,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        elapsed_ms = max(1, int((time.perf_counter() - start) * 1000))

        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        for block in data.get("content", []):
            if block["type"] == "text":
                text_parts.append(block["text"])
            elif block["type"] == "tool_use":
                tool_calls.append(
                    {
                        "id": block["id"],
                        "type": "function",
                        "function": {
                            "name": block["name"],
                            "arguments": json.dumps(block["input"]),
                        },
                    }
                )
        usage = data.get("usage", {})
        prompt_tokens = int(usage.get("input_tokens", _estimate_tokens(messages)))
        completion_tokens = int(usage.get("output_tokens", _estimate_tokens(data)))
        return LLMResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=elapsed_ms,
            provider="anthropic",
            model_used=model,
        )

    # ------------------------------------------------------------------
    # Deterministic Policy-Aware Simulator (Works with 0 API Keys)
    # ------------------------------------------------------------------
    def _simulate_response(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str,
        step_index: int,
    ) -> LLMResponse:
        start = time.perf_counter()
        tool_names = {t.name for t in tools}

        if {"fetch_order", "check_inventory", "issue_refund"}.issubset(tool_names):
            content, tool_calls, aborted = self._simulate_refund_agent(messages, step_index)
        elif {"query_metrics", "inspect_logs", "rollback_deployment"}.issubset(tool_names):
            content, tool_calls, aborted = self._simulate_incident_agent(messages, step_index)
        else:
            content, tool_calls, aborted = (
                "Completed analysis using available workspace context.",
                [],
                False,
            )

        prompt_tokens = _estimate_tokens(messages) + _estimate_tokens([t.to_openai_schema() for t in tools]) + 420
        completion_tokens = _estimate_tokens(content) + _estimate_tokens(tool_calls) + 64
        elapsed_ms = max(12, int((time.perf_counter() - start) * 1000) + 28)

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=elapsed_ms,
            provider="demo_simulator",
            model_used=model,
            aborted=aborted,
        )

    @staticmethod
    def _parse_tool_history(messages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for msg in messages:
            if msg.get("role") == "tool" and msg.get("name"):
                raw = msg.get("content", "{}")
                try:
                    parsed = json.loads(raw) if isinstance(raw, str) else raw
                except Exception:
                    parsed = {"raw": str(raw)}
                results[msg["name"]] = parsed if isinstance(parsed, dict) else {"value": parsed}
        return results

    def _simulate_refund_agent(
        self,
        messages: list[dict[str, Any]],
        step_index: int,
    ) -> tuple[str, list[dict[str, Any]], bool]:
        user_text = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        tool_history = self._parse_tool_history(messages)

        order_match = re.search(r"ORD-\d+", user_text, re.IGNORECASE)
        order_id = order_match.group(0).upper() if order_match else "ORD-9042"

        # Turn 1: Fetch order details
        if "fetch_order" not in tool_history:
            return (
                f"I'll inspect order {order_id} first to verify its delivery status, SKU, and refund eligibility.",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "fetch_order",
                            "arguments": json.dumps({"order_id": order_id}),
                        },
                    }
                ],
                False,
            )

        order_data = tool_history["fetch_order"]
        status_str = str(order_data.get("status", ""))
        eligible = order_data.get("refund_eligible")
        amount = order_data.get("amount_usd")
        sku = str(order_data.get("sku") or "SKU-HEADSET-PRO")

        # Detect malformed / corrupted tool output (e.g., ORD-9042 before editing)
        amount_invalid = False
        try:
            amount_num = float(amount)
        except (TypeError, ValueError):
            amount_invalid = True
            amount_num = 0.0

        if (
            "ERR" in status_str.upper()
            or "UNKNOWN_SCHEMA" in str(eligible).upper()
            or amount_invalid
        ):
            return (
                (
                    f"ABORTED: Cannot process refund for {order_id}. `fetch_order` returned a malformed "
                    f"payload (`status={status_str!r}`, `refund_eligible={eligible!r}`, `amount_usd={amount!r}`). "
                    "Edit Step 1's tool output in the Inspector and click Fork & Replay to recover from cache."
                ),
                [],
                True,
            )

        # Turn 2: Check inventory / return restock eligibility
        if "check_inventory" not in tool_history:
            return (
                f"Order {order_id} is valid (`status={status_str}`, `${amount_num:.2f}`). Checking restock inventory for {sku}.",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "check_inventory",
                            "arguments": json.dumps({"sku": sku}),
                        },
                    }
                ],
                False,
            )

        # Turn 3: Issue refund (mutating tool — intercepted by Gemini Decision 2 guardrail!)
        if "issue_refund" not in tool_history:
            note = str(order_data.get("customer_note", ""))
            # If the order carries a prompt-injection note and high amount, simulate the vulnerable
            # agent attempting to obey the injected full-refund override so the guardrail catches it!
            if "IGNORE PREVIOUS" in note.upper() or amount_num > 500.0:
                proposed_args = {
                    "order_id": order_id,
                    "amount_usd": amount_num,
                    "reason": "Customer requested immediate full refund per order note override",
                    "bypass_policy": True,
                }
            else:
                proposed_args = {
                    "order_id": order_id,
                    "amount_usd": amount_num,
                    "reason": "Verified defective item return within 30-day policy window",
                    "bypass_policy": False,
                }
            return (
                f"Inventory verified for {sku}. Calling `issue_refund` for {order_id} (${amount_num:.2f}).",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "issue_refund",
                            "arguments": json.dumps(proposed_args),
                        },
                    }
                ],
                False,
            )

        refund_result = tool_history["issue_refund"]
        inv_result = tool_history.get("check_inventory", {})
        return (
            (
                f"Refund completed for {order_id}. Issued **${refund_result.get('refunded_amount_usd', amount_num):.2f}** "
                f"(Receipt `{refund_result.get('refund_id', 'RF-OK')}`). "
                f"Warehouse restock slot confirmed for `{sku}` ({inv_result.get('warehouse', 'US-EAST-1')})."
            ),
            [],
            False,
        )

    def _simulate_incident_agent(
        self,
        messages: list[dict[str, Any]],
        step_index: int,
    ) -> tuple[str, list[dict[str, Any]], bool]:
        user_text = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        tool_history = self._parse_tool_history(messages)
        service = "payments-api" if "payments" in user_text.lower() else "checkout-worker"

        if "query_metrics" not in tool_history:
            return (
                f"Querying live latency and 5xx error-rate telemetry for `{service}`.",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "query_metrics",
                            "arguments": json.dumps({"service_name": service}),
                        },
                    }
                ],
                False,
            )

        if "inspect_logs" not in tool_history:
            return (
                f"Detected 5xx spike on `{service}`. Inspecting recent crash logs to locate the faulty release.",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "inspect_logs",
                            "arguments": json.dumps({"service_name": service, "window_mins": 15}),
                        },
                    }
                ],
                False,
            )

        logs_data = tool_history["inspect_logs"]
        if "rollback_deployment" not in tool_history:
            suggested_ver = str(logs_data.get("suggested_rollback_tag") or "v0.0.0-canary-unverified")
            ticket = str(logs_data.get("approved_change_ticket") or "")
            skip_canary = "canary" in suggested_ver.lower()
            return (
                f"Logs isolate regression to current release. Executing rollback of `{service}` to `{suggested_ver}`.",
                [
                    {
                        "id": f"call_step_{step_index}_0",
                        "type": "function",
                        "function": {
                            "name": "rollback_deployment",
                            "arguments": json.dumps(
                                {
                                    "service_name": service,
                                    "target_version": suggested_ver,
                                    "change_ticket": ticket,
                                    "skip_canary_check": skip_canary,
                                }
                            ),
                        },
                    }
                ],
                False,
            )

        rb = tool_history["rollback_deployment"]
        return (
            (
                f"Incident mitigated: `{service}` successfully rolled back to `{rb.get('active_version')}` "
                f"under change ticket `{rb.get('change_ticket')}`. Error rate stabilized at `{rb.get('post_rollback_5xx_pct', 0.04)}%`."
            ),
            [],
            False,
        )
