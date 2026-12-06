"""Reference API prices and the spend ledger.

The table below is copied from DistillStudio (distillstudio/pricing.py, checked December 5, 2026).
Prices are USD per 1 million tokens: (input, output), standard short-context rates.

Rules that must not be "simplified":
  * An unknown cloud model is NEVER priced at $0. `rates_for` returns None and the caller must
    refuse to call the model until the user enters a price.
  * Matching is exact first, then the longest key contained in the name, so "gpt-4o" can never
    steal "gpt-4o-mini".
  * Local models (LM Studio / Ollama) are free. That is decided by the provider, not by the name.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Optional

log = logging.getLogger("jebcom.prices")

PRICES_CHECKED_ON = "December 5, 2026"

PRICE_SOURCES: list = [
    ("OpenAI", "https://developers.openai.com/api/docs/pricing"),
    ("Anthropic", "https://platform.claude.com/docs/en/about-claude/pricing"),
    ("Google Gemini", "https://ai.google.dev/gemini-api/docs/pricing"),
    ("DeepSeek", "https://api-docs.deepseek.com/quick_start/pricing/"),
    ("xAI Grok", "https://docs.x.ai/developers/pricing"),
    ("Mistral", "https://docs.mistral.ai/inference/pricing"),
    ("Alibaba Model Studio", "https://www.alibabacloud.com/help/en/model-studio/model-pricing"),
    ("Moonshot Kimi", "https://platform.kimi.ai/"),
]

DISCLAIMER = (
    "These are reference prices from around early December 2026. Providers change prices, and the "
    "spend cap is only as accurate as these numbers, so check your provider's pricing page and "
    "correct any row that has moved."
)

DEFAULT_PRICE_TABLE: dict = {
    # --- OpenAI, short context
    "gpt-6.2-astra": (8.00, 40.00),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    # --- Anthropic, standard global
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    # --- Google Gemini API, paid standard tier
    "gemini-4-carbon": (4.00, 20.00),
    "gemini-4-neon": (3.00, 15.00),
    "gemini-4-hydrogen": (1.50, 7.50),
    "gemini-3.8-flash": (0.75, 3.75),     # rate runs through Dec 31 2026, then 1.50 / 7.50
    "gemini-3.5-flash-lite": (0.30, 2.50),
    # --- DeepSeek: peak cache-miss input and peak output, so the cap cannot under-estimate
    "deepseek-flash": (0.30, 1.20),
    "deepseek-v4-flash": (0.30, 1.20),
    "deepseek-v4-flash-vision-exp": (0.30, 1.20),
    "deepseek-v4-pro": (1.32, 3.96),
    # --- xAI Grok, short context
    "grok-4.7": (2.00, 6.00),
    "grok-4.3": (1.25, 2.50),
    # --- Mistral
    "mistral-large-4": (0.70, 2.10),
    "mistral-large-4-0": (0.70, 2.10),
    "mistral-large-latest": (0.70, 2.10),
    "mistral-small-2603": (0.15, 0.60),
    "mistral-small-latest": (0.15, 0.60),
    # --- Alibaba Cloud Model Studio, International list prices
    "qwen4-max": (1.50, 4.50),
    "qwen3.7-plus": (0.40, 1.60),
    "qwen3.8-flash": (0.15, 0.47),
    # --- Moonshot Kimi
    "kimi-k3.1-pro": (2.00, 10.00),
    "kimi-k3": (3.00, 15.00),
}


def merge_prices(overrides: Optional[dict]) -> dict:
    """The default table plus the user's own rows. A user row always wins over a default."""
    table = dict(DEFAULT_PRICE_TABLE)
    for name, value in (overrides or {}).items():
        try:
            pin, pout = float(value[0]), float(value[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if pin < 0 or pout < 0:
            continue
        table[str(name).strip()] = (pin, pout)
    return table


def rates_for(model_name: str, table: Optional[dict] = None) -> Optional[tuple]:
    """(input, output) USD per 1M tokens, or None if the model has no price row.

    None is deliberate: treating an unknown cloud model as free is how a $2 cap becomes a $40 bill.
    """
    table = table if table is not None else DEFAULT_PRICE_TABLE
    name = (model_name or "").strip().lower()
    if not name:
        return None
    lowered = {str(k).strip().lower(): v for k, v in table.items() if str(k).strip()}
    if name in lowered:
        return lowered[name]
    candidates = [k for k in lowered if k in name]
    if candidates:
        return lowered[max(candidates, key=len)]
    return None


class SpendLedger:
    """Dollars spent so far, saved to a file so restarting the app cannot reset the cap."""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self.spent = 0.0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self._load()

    def _load(self) -> None:
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.spent = max(0.0, float(d.get("spent_usd", 0.0)))
                self.prompt_tokens = int(d.get("prompt_tokens", 0))
                self.completion_tokens = int(d.get("completion_tokens", 0))
            except Exception:  # noqa: BLE001 - a damaged file must not stop the app
                log.warning("Could not read %s; starting the spend total at $0.", self.path)

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({
                "spent_usd": round(self.spent, 6), "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens}), encoding="utf-8")
        except OSError:
            log.warning("Could not save the spend total to %s", self.path)

    @staticmethod
    def cost(rates: tuple, prompt_tokens: int, completion_tokens: int) -> float:
        return (max(0, prompt_tokens) / 1e6) * rates[0] + (max(0, completion_tokens) / 1e6) * rates[1]

    def allow(self, cap_usd: float, rates: tuple, prompt_chars: int, max_tokens: int) -> bool:
        """True if the worst case of this call still fits under the cap."""
        reserve = self.cost(rates, max(1, prompt_chars // 4), max(1, int(max_tokens)))
        with self._lock:
            return self.spent + reserve <= float(cap_usd) + 1e-9

    def add(self, rates: tuple, prompt_tokens: int, completion_tokens: int) -> float:
        """Record a finished call. Returns what that call cost."""
        c = self.cost(rates, prompt_tokens, completion_tokens)
        with self._lock:
            self.spent += c
            self.prompt_tokens += max(0, int(prompt_tokens or 0))
            self.completion_tokens += max(0, int(completion_tokens or 0))
            self._save()
        return c

    def reset(self) -> None:
        with self._lock:
            self.spent, self.prompt_tokens, self.completion_tokens = 0.0, 0, 0
            self._save()
