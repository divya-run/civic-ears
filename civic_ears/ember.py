"""Muse Ember client with a hard budget guard and a token trace.

Why a guard: the Meta spend-limit alert only emails you; it does not stop
usage. Going over $10 disqualifies the entry. Every call goes through
`Ember.call`, which refuses to send a request if the worst-case cost would
push total spend past the cap.

Every call is appended to traces/ember_trace.jsonl (prompt summary, token
counts, cost). That file is the "prompt/token trace" the submission needs.
"""
from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

MODEL = os.environ.get("EMBER_MODEL", "muse-ember-1.0")
BASE_URL = os.environ.get("EMBER_BASE_URL", "https://api.meta.ai/v1")

# Published Muse Ember prices (USD per 1M tokens), standard context (<200K input).
PRICE_IN = 0.10
PRICE_OUT = 0.50
# Requests over 200K input tokens are billed at a higher long-context rate that
# isn't published on the model page, so we never send one.
MAX_INPUT_TOKENS_PER_CALL = 190_000


class BudgetExceeded(RuntimeError):
    pass


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return input_tokens / 1e6 * PRICE_IN + output_tokens / 1e6 * PRICE_OUT


@dataclass
class Budget:
    cap_usd: float
    trace_path: Path
    spent_usd: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    # Learned ratio of real input tokens per second of audio. Starts
    # conservative and is replaced after the first real audio call.
    audio_tokens_per_sec: float = 50.0
    _audio_calibrated: bool = field(default=False, repr=False)

    @classmethod
    def load(cls, cap_usd: float, trace_path: Path) -> "Budget":
        """Rebuild running totals from an existing trace so restarts can't overspend."""
        b = cls(cap_usd=cap_usd, trace_path=trace_path)
        if trace_path.exists():
            for line in trace_path.read_text().splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec.get("mock"):
                    continue
                b.spent_usd += rec["cost_usd"]
                b.input_tokens += rec["input_tokens"]
                b.output_tokens += rec["output_tokens"]
                b.calls += 1
                if rec.get("audio_seconds"):
                    b.audio_tokens_per_sec = max(
                        1.0, rec["input_tokens"] / rec["audio_seconds"])
                    b._audio_calibrated = True
        return b

    def check(self, est_input: int, max_output: int) -> None:
        if est_input > MAX_INPUT_TOKENS_PER_CALL:
            raise BudgetExceeded(
                f"Request would use ~{est_input:,} input tokens; "
                f"split it to stay under {MAX_INPUT_TOKENS_PER_CALL:,} (long-context pricing).")
        worst = cost_usd(est_input, max_output)
        if self.spent_usd + worst > self.cap_usd:
            raise BudgetExceeded(
                f"Stopping: spent ${self.spent_usd:.4f}, this call could cost up to "
                f"${worst:.4f}, cap is ${self.cap_usd:.2f}.")

    def record(self, rec: dict) -> None:
        self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        with self.trace_path.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        if rec.get("mock"):
            return
        self.spent_usd += rec["cost_usd"]
        self.input_tokens += rec["input_tokens"]
        self.output_tokens += rec["output_tokens"]
        self.calls += 1
        if rec.get("audio_seconds") and not self._audio_calibrated:
            self.audio_tokens_per_sec = max(1.0, rec["input_tokens"] / rec["audio_seconds"])
            self._audio_calibrated = True


class Ember:
    """Thin wrapper over the Responses API (OpenAI-compatible) for Muse Ember."""

    def __init__(self, budget: Budget, mock: bool = False, effort: str = "low"):
        self.budget = budget
        self.mock = mock
        # Muse Ember defaults to "max" reasoning effort. Reasoning tokens are
        # billed as output, so extraction runs at "low" unless told otherwise.
        self.effort = effort
        self._client = None
        if not mock:
            from openai import OpenAI
            key = os.environ.get("MODEL_API_KEY")
            if not key:
                raise SystemExit("Set MODEL_API_KEY (from dev.meta.ai) or use --mock.")
            self._client = OpenAI(base_url=BASE_URL, api_key=key)

    # -- content helpers -------------------------------------------------
    @staticmethod
    def text_part(text: str) -> dict:
        return {"type": "input_text", "text": text}

    @staticmethod
    def audio_part(path: Path) -> dict:
        fmt = "mp3" if path.suffix.lower() == ".mp3" else "wav"
        data = base64.b64encode(path.read_bytes()).decode()
        return {"type": "input_audio", "input_audio": {"data": data, "format": fmt}}

    def file_part(self, path: Path) -> dict:
        """Upload a PDF or MP4 through the Files API and reference it by id."""
        if self.mock:
            return {"type": "input_file", "file_id": f"mock-{path.name}"}
        with path.open("rb") as fh:
            up = self._client.files.create(file=fh, purpose="user_data")
        return {"type": "input_file", "file_id": up.id}

    # -- main call -------------------------------------------------------
    def call(self, *, task: str, parts: list[dict], schema: dict | None,
             est_input_tokens: int, max_output_tokens: int = 6000,
             audio_seconds: float | None = None, meta: dict | None = None,
             mock_response: dict | None = None) -> dict:
        self.budget.check(est_input_tokens, max_output_tokens)
        t0 = time.time()

        if self.mock:
            out = mock_response if mock_response is not None else {}
            in_tok, out_tok = est_input_tokens, len(json.dumps(out)) // 4
        else:
            kwargs = dict(
                model=MODEL,
                input=[{"role": "user", "content": parts}],
                max_output_tokens=max_output_tokens,
                reasoning={"effort": self.effort},
            )
            if schema is not None:
                kwargs["text"] = {"format": {
                    "type": "json_schema", "name": task, "schema": schema, "strict": True}}
            resp = self._client.responses.create(**kwargs)
            raw = resp.output_text or "{}"
            try:
                out = json.loads(raw)
            except json.JSONDecodeError:
                # Salvage the outermost JSON object if the model wrapped it in prose.
                start, end = raw.find("{"), raw.rfind("}")
                out = json.loads(raw[start:end + 1]) if start >= 0 else {}
            in_tok = resp.usage.input_tokens
            out_tok = resp.usage.output_tokens

        prompt_text = " ".join(p.get("text", "") for p in parts if p["type"] == "input_text")
        rec = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "model": MODEL, "task": task, "mock": self.mock,
            "effort": self.effort,
            "prompt_preview": prompt_text[:300],
            "media": [p["type"] for p in parts if p["type"] != "input_text"],
            "input_tokens": in_tok, "output_tokens": out_tok,
            "cost_usd": round(cost_usd(in_tok, out_tok), 6),
            "latency_s": round(time.time() - t0, 2),
            "audio_seconds": audio_seconds,
            **(meta or {}),
        }
        self.budget.record(rec)
        return out
