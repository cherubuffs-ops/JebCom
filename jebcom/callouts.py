"""LLM radio callouts: prompt, personas, number validation, spend cap, queue, transcript.

The LLM never sees raw telemetry. It gets one event (name, factual caption, a small bag of rounded
real numbers) and writes one or two sentences. Anything that goes wrong (no key, spend cap reached,
unknown price, timeout, a number that was not in the data) falls back to the factual caption that
the event detector already logged, so the mission log never waits for or depends on the LLM.

Uses the official `openai` library against any OpenAI-compatible base URL.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlparse

from .prices import SpendLedger, merge_prices, rates_for
from .stale import FAST_NOTE, MAX_FAST_AGE_S, stale_proof

log = logging.getLogger("jebcom.callouts")

RECENT_LINES = 6          # how many of its own recent lines the AI is shown (to avoid repeating itself)
MAX_TOKENS = 120          # hard ceiling on the reply; also what the spend cap reserves
MAX_WORDS = 45            # a reply longer than this is not a radio call
QUEUE_LIMIT = 4           # pending callouts; extra old ones are dropped, never stacked
NOTES_USE_PROB = 0.2      # how often the player's mission notes are shown to the AI at all (never on fast events)

# ---------------------------------------------------------------- providers

# Every one of these speaks the OpenAI chat-completions format. `model` is the suggested default.
PROVIDERS: dict = {
    "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com", "local": False,
                 "model": "deepseek-flash", "models": ["deepseek-flash"], "token_param": "max_tokens"},
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
               "local": False, "model": "gemini-3.5-flash-lite", "models": ["gemini-3.5-flash-lite"],
               "token_param": "max_tokens"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "local": False,
               "model": "gpt-6-luna", "models": ["gpt-6-luna"], "token_param": "max_completion_tokens"},
    "xai": {"label": "xAI Grok", "base_url": "https://api.x.ai/v1", "local": False,
            "model": "grok-4.3", "models": ["grok-4.3"], "token_param": "max_tokens"},
    "anthropic": {"label": "Anthropic", "base_url": "https://api.anthropic.com/v1/", "local": False,
                  "model": "claude-haiku-5-5", "models": ["claude-haiku-5-5"], "token_param": "max_tokens"},
    "lmstudio": {"label": "LM Studio (local)", "base_url": "http://127.0.0.1:1234/v1", "local": True,
                 "model": "local-model", "models": [], "token_param": "max_tokens", "placeholder_key": "lm-studio"},
    "ollama": {"label": "Ollama (local)", "base_url": "http://127.0.0.1:11434/v1", "local": True,
               "model": "local-model", "models": [], "token_param": "max_tokens", "placeholder_key": "ollama"},
    "custom": {"label": "Custom base URL", "base_url": "", "local": False,
               "model": "", "models": [], "token_param": "max_tokens"},
}
DEFAULT_PROVIDER = "deepseek"
REASONING_EFFORTS = ("none", "low", "medium")      # what the dashboard offers (xAI Grok only)

# ---------------------------------------------------------------- personas and prompt

PERSONAS: dict = {
    "calm_flight_director": {
        "label": "Calm Flight Director",
        "style": ("You are the Calm Flight Director, Gene Kranz energy: short, steady, procedural, "
                  "never excited. Example of the tone only: \"Flight, we have a good staging. "
                  "Looking good.\""),
    },
    "panicking_intern": {
        "label": "Panicking Intern",
        "style": ("You are the Panicking Intern: anxious, a little breathless, giving slightly too much "
                  "information, but every fact you state is accurate. Example of the tone only: "
                  "\"Oh, that's staging, that's good, I think that's good, everybody stay calm.\""),
    },
}
DEFAULT_PERSONA = "calm_flight_director"

SYSTEM_PROMPT = (
    "You are the voice of mission control on the radio during a Kerbal Space Program flight. "
    "Reply with one or two sentences, 8 to 20 words preferred. American English. Plain text only: "
    "no markdown, no emoji, no quotation marks, no stage directions. "
    "You are given an event, a factual caption, a JSON object of numbers, and often a mission briefing "
    "of real facts. Use only numbers that appear in the caption, the JSON or the briefing, written the "
    "same way, with their units. Use only the names, places and facts that appear in them. "
    "Never invent a number, a crew member, a cause, or any other mission fact. "
    "You may use the briefing but you do not have to, and you never recite it. "
    "Vary your wording from call to call and never reuse a recent line. "
    "Sound like a real, experienced mission controller: plain, specific and a little dry. "
    "No catchphrases, no forced jokes, no pleasantry at the end of every line, no exclamation marks "
    "unless it is an emergency, and never repeat a fact the crew has already been told. "
    "If unsure, just restate the caption in a radio voice. "
)

# A 'chatter' event is not news: it is a casual remark between events.
CHATTER_NOTE = ("(a casual remark in a quiet moment, not an alert and not news: sound like a controller "
                "making conversation, and do not announce it as an event)")

_BASE_NUDGES = [
    "Keep it brief and procedural.",
    "Keep it brief and procedural.",
    "Stay calm and matter-of-fact.",
    "Stay calm and matter-of-fact.",
    "Be crisp, like a veteran controller who has seen it all.",
    "Sound warm and encouraging.",
    "Add one dry, understated joke, only if it comes naturally.",
]
_TOPIC_NUDGES = {
    "crew": "Make a light-hearted remark about one crew member, using only facts from the briefing.",
    "history": "Refer to a crew member's earlier flights, using only the briefing's crew history.",
    "vehicle": "Make a passing remark about the size or weight of the vehicle, using only the briefing's numbers.",
    "target": "Remark on the current target.",
    "world": "Remark on the world the ship is at, using only the briefing.",
    "parts": ("Make a short, dry remark about this part or the company behind it, using only the background "
              "line given. Add no new facts about it."),
    "lore": "Mention this fact about the world in a casual way, using only the fact given. Add nothing to it.",
}


def pick_nudge(rng, event: dict, ctx: Optional[dict]) -> str:
    """A random style angle and length for this one call, so consecutive lines do not sound alike."""
    ctx = ctx or {}
    if event.get("fast"):                       # no room for colour while the ship is moving fast
        return "Keep it brief and procedural. Use one short sentence."
    crew = ctx.get("crew") or []
    opts = list(_BASE_NUDGES)
    if crew:
        opts += ["Address one crew member by first name, using only names from the briefing.",
                 "Make a light-hearted remark about one crew member, using only facts from the briefing."]
    if any(c.get("log") for c in crew):
        opts.append(_TOPIC_NUDGES["history"])
    if ctx.get("mass_t") is not None or ctx.get("length_m") is not None:
        opts.append(_TOPIC_NUDGES["vehicle"])
    if ctx.get("target_name"):
        opts.append("If it fits, mention the current target.")
    length = rng.choice(["Use one short sentence.", "Use two sentences."])
    if event.get("type") == "chatter":
        angle = (event.get("numbers") or {}).get("angle", "")
        lead = _TOPIC_NUDGES.get(angle, "Make a natural, casual remark about the topic.")
        return f"{lead} {length}"
    return f"{rng.choice(opts)} {length}"


def build_messages(persona: str, event: dict, ctx: Optional[dict] = None, recent: tuple = (),
                   history: tuple = (), nudge: str = "") -> list:
    from .context import briefing_lines
    style = PERSONAS.get(persona, PERSONAS[DEFAULT_PERSONA])["style"]
    numbers = dict(event.get("numbers") or {})
    chatter = event.get("type") == "chatter"
    parts = [f"Event: {event['type']}" + (f" {CHATTER_NOTE}" if chatter else "")
             + (f" {FAST_NOTE}" if event.get("fast") else ""),
             f"Caption: {event['caption']}"]
    if chatter:
        parts.append(f"Topic: {numbers.get('angle', '')}")
    parts.append(f"Numbers: {json.dumps(numbers, sort_keys=True)}")
    lines = briefing_lines(ctx, tuple(history))
    if lines:
        parts.append("Mission briefing (real facts):\n" + "\n".join("- " + ln for ln in lines))
    if recent:
        parts.append("Recent radio lines (do not repeat or closely paraphrase these):\n"
                     + "\n".join("- " + r for r in recent))
    if nudge:
        parts.append("Style for this line: " + nudge)
    return [{"role": "system", "content": SYSTEM_PROMPT + style},
            {"role": "user", "content": "\n".join(parts)}]


# ---------------------------------------------------------------- number validation

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_BIG = {"hundred": 100, "thousand": 1000, "million": 1000000}
_DIGITS = re.compile(r"\d[\d,]*(?:\.\d+)?")

# What a number measures, taken from the unit written right after it. A number is only matched against
# data of the same kind, so "31 kPa" has to be a pressure from the data, not the ship's 31 m length.
# (A number with no unit after it can match anything, as before.)
_UNIT_KIND: dict = {}
for _kind, _words_ in {
        "pressure": "kpa kilopascal kilopascals pascal pascals",
        "distance": "km kilometer kilometers kilometre kilometres m meter meters metre metres",
        "mass": "t ton tons tonne tonnes kg kilogram kilograms",
        "percent": "percent"}.items():
    for _w in _words_.split():
        _UNIT_KIND[_w] = _kind
_AFTER_NUMBER = re.compile(r"\s*(%|[A-Za-z]+(?:/[A-Za-z]+)?)(?:\s+per\s+([A-Za-z]+))?")


def unit_kind(after: str) -> Optional[str]:
    """The kind of quantity ("pressure", "distance", "speed", "mass", "percent") whose unit starts `after`."""
    m = _AFTER_NUMBER.match(after)
    if not m:
        return None
    w = m.group(1).lower()
    if w == "%":
        return "percent"
    if "/" in w:                                                  # m/s, km/s
        top, bottom = w.split("/", 1)
        return "speed" if _UNIT_KIND.get(top) == "distance" and bottom in ("s", "sec", "h", "hr") else None
    if m.group(2) and _UNIT_KIND.get(w) == "distance" and m.group(2).lower() in ("second", "seconds", "hour", "hours"):
        return "speed"                                            # "meters per second"
    return _UNIT_KIND.get(w)


def _key_kind(key: str) -> Optional[str]:
    """The kind of quantity a payload key holds, from its suffix (q_kpa, altitude_km, speed_ms...)."""
    if key.endswith("_kpa"):
        return "pressure"
    if key.endswith(("_km", "_m")):
        return "distance"
    if key.endswith("_ms"):
        return "speed"
    if key.endswith("_t"):
        return "mass"
    if key.endswith("_pct"):
        return "percent"
    return None


def _digit_numbers(text: str) -> list:
    """[(value, decimals_written, kind)] for every digit number in the text."""
    out = []
    for m in _DIGITS.finditer(text):
        raw = m.group(0).rstrip(",").replace(",", "")
        if not raw:
            continue
        decimals = len(raw.split(".")[1]) if "." in raw else 0
        out.append((float(raw), decimals, unit_kind(text[m.end():])))
    return out


def _text_numbers(text: str) -> list:
    """The numbers written in a caption or briefing line, as allowed facts: [(value, scalable, kind)]."""
    return [(v, False, k) for v, _, k in _digit_numbers(text)]


def _word_numbers(text: str) -> list:
    """[(value, kind)] of spelled-out numbers ("twenty four", "ten"). A lone "one" is ignored: it is
    usually an ordinary word ("one moment", "no one")."""
    runs, run, end = [], [], 0
    for m in list(re.finditer(r"[a-z]+", text.lower())) + [None]:
        tok = m.group(0) if m is not None else None
        if tok is not None and (tok in _UNITS or tok in _TENS or tok in _BIG):
            run.append(tok)
            end = m.end()
        elif run:
            runs.append((run, end))
            run = []
    values = []
    for r, run_end in runs:
        if r == ["one"]:
            continue
        total = current = 0
        for w in r:
            if w in _UNITS:
                current += _UNITS[w]
            elif w in _TENS:
                current += _TENS[w]
            elif w == "hundred":
                current = max(current, 1) * 100
            else:
                total += max(current, 1) * _BIG[w]
                current = 0
        values.append((float(total + current), unit_kind(text[run_end:])))
    return values


def _flatten(value, key: str = "") -> list:
    """[(number, scalable, kind)] from a payload value. `scalable` means a km <-> m style rewrite is fine;
    `kind` is what it measures when the key says so (None: could be anything)."""
    scalable = key.endswith(("_km", "_m", "_ms", "_t"))
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        return [(float(value), scalable, _key_kind(key))]
    if isinstance(value, str):
        return [(v, False, k) for v, _, k in _digit_numbers(value)]
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in _flatten(v, str(k))]
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in _flatten(v, key)]
    return []


def _norm_fact(f) -> tuple:
    return tuple(f) if len(f) == 3 else (f[0], f[1], None)


def _allowed(x: float, decimals: int, allowed: list, kind: Optional[str] = None) -> bool:
    if x == 0:
        return True
    tol = 0.5 * 10 ** (-decimals) + 1e-9      # "25" is fine for 24.5; "24.5" must match exactly
    for v, scalable, k in allowed:
        if kind and k and kind != k:
            continue                          # a pressure is never excused by a length
        for s in ((v, v * 1000, v / 1000) if scalable else (v,)):
            if abs(x - s) <= tol:
                return True
    return False


def clean_line(text: str) -> str:
    """Strip markdown, emoji, quotes and extra whitespace from a model reply."""
    text = (text or "").strip()
    text = re.sub(r"[*_`#>]+", "", text)
    text = "".join(ch for ch in text if not (0x1F000 <= ord(ch) or 0x2600 <= ord(ch) <= 0x27BF))
    text = re.sub(r"\s+", " ", text).strip().strip("\"'\u201c\u201d\u2018\u2019").strip()
    return text


# Capitalised words that are fine mid-sentence without being in the data (radio talk, the home world).
_NAME_OK = {"houston", "flight", "control", "mission", "kerbal", "kerbals", "roger", "copy", "godspeed",
            "ksp", "jebcom", "capcom", "max-q", "meco", "seco", "mach", "kerbin", "kerbol", "fido"}


def _words(text: str) -> set:
    return {w.lower().rstrip("'-") for w in re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", text or "")}


def unknown_names(line: str, known_text: str) -> list:
    """Capitalised words in the middle of a sentence (names, places) that are not in the data. A short form
    of a known name is fine ("Jeb" for Jebediah). The first word of a sentence is skipped: it is always
    capitalised."""
    known = _words(known_text) | _NAME_OK
    bad = []
    for sentence in re.split(r"(?<=[.!?])\s+", line):
        for w in re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", sentence)[1:]:
            if not w[0].isupper():
                continue
            base = re.sub(r"['\u2019]s$", "", w).lower().rstrip("'-")
            if len(base) < 3 or base in known:
                continue
            if any(k.startswith(base) and len(k) > len(base) for k in known):
                continue
            bad.append(w)
    return bad


def validate_line(text: str, caption: str, numbers: dict, facts: Optional[list] = None,
                  known_text: str = "", max_words: int = MAX_WORDS) -> tuple:
    """(ok, cleaned_text, reason). A line is discarded if it has a number that is not in the data, or a
    name or place that is not in the data. `facts` is [(number, scalable)] from the briefing;
    `known_text` is the text names may come from (briefing, recent events)."""
    line = clean_line(text)
    if not line:
        return False, "", "the model sent an empty reply"
    if len(line.split()) > max_words:
        return False, line, "the reply was too long for a radio call"
    allowed = _flatten(numbers or {}) + _text_numbers(caption or "") + [_norm_fact(f) for f in (facts or [])]
    bad = []
    for v, d, k in _digit_numbers(line):
        if not _allowed(v, d, allowed, k):
            bad.append(v)
    for v, k in _word_numbers(line):
        if not _allowed(v, 0, allowed, k):
            bad.append(v)
    if bad:
        shown = ", ".join(f"{b:g}" for b in bad[:3])
        return False, line, f"it contained a number that is not in the data ({shown})"
    names = unknown_names(line, " ".join([caption or "", known_text or "", json.dumps(numbers or {})]))
    if names:
        return False, line, f"it mentioned a name that is not in the data ({', '.join(names[:3])})"
    return True, line, ""


# ---------------------------------------------------------------- settings

@dataclass
class LlmSettings:
    provider: str
    label: str
    base_url: str
    model: str
    api_key: str
    local: bool
    cap_usd: float
    timeout_s: float
    token_param: str
    price_table: dict = field(default_factory=dict)
    reasoning_effort: str = ""      # xAI Grok only; "" means: do not send it, use the model's default

    @property
    def host(self) -> str:
        return urlparse(self.base_url).netloc or self.base_url


def resolve_settings(config: dict) -> LlmSettings:
    llm = config.get("llm") or {}
    provider = llm.get("provider") if llm.get("provider") in PROVIDERS else DEFAULT_PROVIDER
    p = PROVIDERS[provider]
    base_url = (llm.get("base_url") or "").strip() if provider == "custom" else p["base_url"]
    host = (urlparse(base_url).hostname or "").lower()
    local = bool(p["local"]) or (provider == "custom" and host in ("localhost", "127.0.0.1", "::1"))
    key = ((llm.get("api_keys") or {}).get(provider) or "").strip()
    if local and not key:
        key = p.get("placeholder_key", "local")
    model = (llm.get("model") or "").strip() or p["model"]
    try:
        cap = max(0.0, float(llm.get("spend_cap_usd", 1.0)))
    except (TypeError, ValueError):
        cap = 1.0
    try:
        timeout = min(60.0, max(2.0, float(llm.get("timeout_s", 6.0) or 6.0)))
    except (TypeError, ValueError):
        timeout = 6.0
    # xAI documents `reasoning_effort` (none / low / medium on grok-4.3; "none" turns thinking off and
    # is rejected by newer Grok models). Other providers never get it.
    effort = str(llm.get("reasoning_effort") or "")
    effort = effort if provider == "xai" and effort in REASONING_EFFORTS else ""
    return LlmSettings(provider=provider, label=p["label"], base_url=base_url, model=model, api_key=key,
                       local=local, cap_usd=cap, timeout_s=timeout,
                       token_param=p["token_param"], price_table=merge_prices(llm.get("price_table")),
                       reasoning_effort=effort)


def redact(text: str, key: str) -> str:
    text = str(text)
    if key and len(key) >= 6:
        text = text.replace(key, "[key]")
    return text[:200]


def friendly_error(exc: Exception, s: LlmSettings) -> str:
    """A plain-language reason. Never includes the API key (provider error text can echo part of it)."""
    name = type(exc).__name__
    if name == "AuthenticationError" or name == "PermissionDeniedError":
        return f"{s.label} rejected the API key. Check the key you pasted for {s.label}."
    if name == "RateLimitError":
        return f"{s.label} says too many requests or the account is out of credit."
    if name == "APITimeoutError":
        return (f"{s.label} took longer than {s.timeout_s:g} seconds to answer. Raise \"Wait up to\" under "
                "Voice & AI, or pick a faster model.")
    if name == "APIConnectionError":
        if s.local:
            return f"Could not reach the local model server at {s.host}. Is {s.label} running?"
        return f"Could not reach {s.host}. Check the internet connection (and the base URL)."
    if name == "NotFoundError":
        return f"{s.label} does not know a model called '{s.model}'. Check the model name."
    if name == "BadRequestError":
        return f"{s.label} refused the request ({redact(exc, s.api_key)})"
    return f"The AI call failed ({name})."


# ---------------------------------------------------------------- the service

@dataclass
class CalloutResult:
    status: str                    # ok, discarded, error, cap, unpriced, no_key, offline, skipped, pending
    text: Optional[str] = None
    model: str = ""
    cost_usd: float = 0.0
    note: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def to_dict(self) -> dict:
        return {"status": self.status, "text": self.text, "model": self.model,
                "cost_usd": round(self.cost_usd, 6), "note": self.note}


def default_client_factory(s: LlmSettings):
    from openai import OpenAI      # imported late so everything else works without the network stack
    return OpenAI(base_url=s.base_url, api_key=s.api_key, timeout=s.timeout_s, max_retries=0)


class CalloutService:
    """Turns an event into a radio line (or says why not). `get_config` returns the live config dict."""

    def __init__(self, get_config: Callable[[], dict], ledger: SpendLedger,
                 client_factory: Callable = default_client_factory, rng=None):
        self.get_config = get_config
        self.ledger = ledger
        self.client_factory = client_factory
        self.rng = rng or random.Random()
        self.recent: deque = deque(maxlen=RECENT_LINES)   # lines already said, shown to the AI so it varies
        self._recent_lock = threading.Lock()
        self.last_error = ""            # shown in the banner until the next success or settings change
        self.local_reachable: Optional[bool] = None   # None = not checked yet

    def settings(self) -> LlmSettings:
        return resolve_settings(self.get_config())

    def settings_changed(self) -> None:
        self.last_error = ""
        self.local_reachable = None

    # -- state for the banners and the status line
    def rates(self, s: Optional[LlmSettings] = None) -> Optional[tuple]:
        s = s or self.settings()
        return (0.0, 0.0) if s.local else rates_for(s.model, s.price_table)

    def state(self, s: Optional[LlmSettings] = None) -> str:
        s = s or self.settings()
        if s.local:
            return "offline" if self.local_reachable is False else ("error" if self.last_error else "ok")
        if not s.api_key:
            return "no_key"
        rates = self.rates(s)
        if rates is None:
            return "unpriced"
        if not self.ledger.allow(s.cap_usd, rates, 600, MAX_TOKENS):
            return "cap"
        return "error" if self.last_error else "ok"

    def precheck(self) -> Optional[CalloutResult]:
        """A reason not to call at all, or None. Cheap; runs for every event before queuing."""
        s = self.settings()
        st = self.state(s)
        if st in ("no_key", "unpriced", "cap", "offline"):
            return CalloutResult(st, model=s.model)
        return None

    # -- the call itself (blocking; run it in a thread)
    def call(self, event: dict, persona: str, ctx: Optional[dict] = None, history: tuple = ()) -> CalloutResult:
        from .context import briefing_lines
        s = self.settings()
        pre = self.precheck()
        if pre is not None:
            return pre
        rates = self.rates(s)
        with self._recent_lock:
            recent = tuple(self.recent)
        if ctx and ctx.get("notes") and (event.get("fast") or self.rng.random() >= NOTES_USE_PROB):
            ctx = {k: v for k, v in ctx.items() if k != "notes"}     # the mission notes colour only a few lines
        nudge = pick_nudge(self.rng, event, ctx)
        messages = build_messages(persona, event, ctx, recent, tuple(history), nudge)
        prompt_chars = sum(len(m["content"]) for m in messages)
        if not s.local and not self.ledger.allow(s.cap_usd, rates, prompt_chars, MAX_TOKENS):
            return CalloutResult("cap", model=s.model)

        try:
            client = self.client_factory(s)
            resp = self._complete(client, s, messages)
        except Exception as exc:  # noqa: BLE001 - any failure falls back to the factual caption
            name = type(exc).__name__
            log.warning("AI call failed: %s: %s", name, redact(exc, s.api_key))
            self.last_error = friendly_error(exc, s)
            if name == "APIConnectionError" and s.local:
                self.local_reachable = False
            return CalloutResult("error", model=s.model, note=self.last_error)

        usage = getattr(resp, "usage", None)
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        if pt is None or ct is None:       # no usage reported: assume the worst so the cap stays safe
            pt, ct = prompt_chars // 4, MAX_TOKENS
        else:
            # Some providers (xAI) report thinking tokens outside completion_tokens but still bill them.
            # total - prompt covers both ways of counting, so the cap can only err on the high side.
            total = getattr(usage, "total_tokens", None)
            if isinstance(total, (int, float)) and total - pt > ct:
                ct = int(total - pt)
        cost = 0.0 if s.local else self.ledger.add(rates, pt, ct)
        self.last_error = ""
        self.local_reachable = True if s.local else self.local_reachable

        try:
            content = resp.choices[0].message.content
        except (AttributeError, IndexError, TypeError):
            content = ""
        # Facts from the briefing (and what just happened) are allowed in the reply as well as the event's own.
        brief = briefing_lines(ctx, tuple(history))
        facts = _flatten(ctx or {}) + [x for ln in brief for x in _text_numbers(ln)]
        ok, line, reason = validate_line(content or "", event["caption"], event.get("numbers") or {},
                                         facts, " ".join(brief))
        if not ok:
            log.info("Discarded a radio line: %s", reason)
            return CalloutResult("discarded", model=s.model, cost_usd=cost, note=reason,
                                 prompt_tokens=pt, completion_tokens=ct)
        with self._recent_lock:
            self.recent.append(line)
        return CalloutResult("ok", text=line, model=s.model, cost_usd=cost,
                             prompt_tokens=pt, completion_tokens=ct)

    def raw_call(self, messages: list, max_tokens: int, min_timeout: float = 0.0) -> tuple:
        """One plain chat call (used by the Phase 5 debrief) with the same key, price table, spend cap and
        billing as `call`. Returns (result, reply text): result.status is "ok" when a reply came back
        (the text is NOT checked here), otherwise a reason (cap, no_key, error...) and an empty text."""
        s = self.settings()
        pre = self.precheck()
        if pre is not None:
            return pre, ""
        rates = self.rates(s)
        prompt_chars = sum(len(m["content"]) for m in messages)
        if not s.local and not self.ledger.allow(s.cap_usd, rates, prompt_chars, max_tokens):
            return CalloutResult("cap", model=s.model), ""
        if min_timeout and s.timeout_s < min_timeout:
            s = replace(s, timeout_s=min_timeout)
        try:
            client = self.client_factory(s)
            resp = self._complete(client, s, messages, max_tokens)
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__
            log.warning("AI call failed: %s: %s", name, redact(exc, s.api_key))
            self.last_error = friendly_error(exc, s)
            if name == "APIConnectionError" and s.local:
                self.local_reachable = False
            return CalloutResult("error", model=s.model, note=self.last_error), ""
        usage = getattr(resp, "usage", None)
        pt = getattr(usage, "prompt_tokens", None)
        ct = getattr(usage, "completion_tokens", None)
        if pt is None or ct is None:
            pt, ct = prompt_chars // 4, max_tokens
        else:
            total = getattr(usage, "total_tokens", None)
            if isinstance(total, (int, float)) and total - pt > ct:
                ct = int(total - pt)
        cost = 0.0 if s.local else self.ledger.add(rates, pt, ct)
        self.last_error = ""
        self.local_reachable = True if s.local else self.local_reachable
        try:
            content = resp.choices[0].message.content
        except (AttributeError, IndexError, TypeError):
            content = ""
        return CalloutResult("ok", model=s.model, cost_usd=cost, prompt_tokens=pt, completion_tokens=ct), content or ""

    def _complete(self, client, s: LlmSettings, messages: list, max_tokens: int = MAX_TOKENS):
        kwargs = {"model": s.model, "messages": messages, s.token_param: max_tokens}
        if s.reasoning_effort:
            kwargs["extra_body"] = {"reasoning_effort": s.reasoning_effort}
        try:
            return client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001
            # Providers disagree on max_tokens vs max_completion_tokens. A 400 about it is rejected
            # before anything is generated, so retrying with the other name costs nothing.
            text = str(exc)
            other = "max_tokens" if s.token_param == "max_completion_tokens" else "max_completion_tokens"
            if type(exc).__name__ == "BadRequestError" and (s.token_param in text or other in text):
                kwargs.pop(s.token_param)
                kwargs[other] = max_tokens
                return client.chat.completions.create(**kwargs)
            raise

    # -- helpers for the Settings panel
    def list_models(self) -> list:
        s = self.settings()
        if not s.api_key:
            raise ValueError("Paste an API key first.")
        client = self.client_factory(s)
        return sorted(m.id for m in client.models.list())

    def probe_local(self) -> Optional[bool]:
        """Is the local model server answering? None when a cloud provider is selected."""
        s = self.settings()
        if not s.local:
            self.local_reachable = None
            return None
        try:
            req = urllib.request.Request(s.base_url.rstrip("/") + "/models")
            with urllib.request.urlopen(req, timeout=1.5):
                pass
            self.local_reachable = True
        except Exception:  # noqa: BLE001
            self.local_reachable = False
        return self.local_reachable

    def status(self, krpc_connected: bool) -> dict:
        s = self.settings()
        rates = self.rates(s)
        spent = 0.0 if s.local else self.ledger.spent
        return {
            "state": self.state(s),
            "message": self.last_error,
            "provider": s.provider, "label": s.label, "model": s.model, "local": s.local,
            "base_url": s.base_url, "host": s.host,
            "has_key": bool(s.api_key) and not (s.local and s.api_key in ("lm-studio", "ollama", "local")),
            "spent_usd": round(spent, 6), "cap_usd": s.cap_usd,
            "remaining_usd": round(max(0.0, s.cap_usd - spent), 6),
            "priced": rates is not None,
            "vram_warning": bool(s.local and krpc_connected),
        }


def spoken_text(caption: str, result: CalloutResult, event_type: str = "") -> Optional[str]:
    """What the voice should say for a finished callout: the AI line if it passed validation,
    otherwise the factual caption. Nothing for a callout that was dropped because events piled up
    (it would be out of date) or one that is still pending. A 'chatter' remark is only ever spoken if
    the AI wrote a good line for it: reading out its dry factual caption would just be noise."""
    if result.status == "ok" and result.text:
        return result.text
    if event_type == "chatter":
        return None
    if result.status in ("discarded", "error", "no_key", "offline", "cap", "unpriced"):
        return caption or None
    return None


# ---------------------------------------------------------------- transcript (JSONL on disk)

class Transcript:
    """Appends one JSON line per event and per radio line under data/missions/, as the flight goes."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._epoch = None
        self._path: Optional[Path] = None
        self._lock = threading.Lock()

    def write(self, epoch: int, record: dict) -> None:
        with self._lock:
            try:
                if epoch != self._epoch or self._path is None:
                    self.folder.mkdir(parents=True, exist_ok=True)
                    self._path = self.folder / f"{datetime.now():%Y%m%d-%H%M%S}_flight.jsonl"
                    n = 1
                    while self._path.exists():       # two flights in one second
                        n += 1
                        self._path = self.folder / f"{datetime.now():%Y%m%d-%H%M%S}_flight_{n}.jsonl"
                    self._epoch = epoch
                with open(self._path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            except OSError:
                log.warning("Could not write the mission transcript to %s", self.folder)


# ---------------------------------------------------------------- queue between the log and the LLM

class CalloutRunner:
    """Takes new log entries, asks the LLM in the background, and writes the answer back onto the
    entry. The 10 Hz detector loop never waits on it. At most QUEUE_LIMIT calls wait their turn; if
    more pile up the oldest are dropped (their factual caption is already in the log)."""

    def __init__(self, monitor, service: CalloutService, transcript: Transcript,
                 get_persona: Callable[[], str], on_final: Optional[Callable[[str], None]] = None,
                 on_final_fast: Optional[Callable[[str], None]] = None):
        self.monitor = monitor
        self.on_final_fast = on_final_fast  # same as on_final, but drops the line if it waits too long (fast moments)
        self.service = service
        self.transcript = transcript
        self.get_persona = get_persona
        self.on_final = on_final            # called with the text to speak, once, when a line is final
        self._queue: deque = deque()
        self._wake: Optional[asyncio.Event] = None
        self._meta: dict = {}               # entry id -> (when it was queued, was it a fast moment)
        self.floor_id = 0                   # entries below this id are never spoken (the flight ended)

    def _finish(self, entry_id: int, epoch: int, result: CalloutResult, caption: str = "",
                event_type: str = "") -> None:
        spoken = spoken_text(caption, result, event_type)
        born, fast = self._meta.pop(entry_id, (None, False))
        if entry_id < self.floor_id:
            spoken = None                     # the flight ended after this event: it would be talking over a wreck
        elif fast and born is not None and time.monotonic() - born > MAX_FAST_AGE_S:
            spoken = None                     # it waited so long that what it describes is long past
        if spoken and self.on_final is not None and epoch == self.monitor.epoch:
            try:
                (self.on_final_fast if fast and self.on_final_fast else self.on_final)(spoken)
            except Exception as exc:  # noqa: BLE001 - the voice must never break the log
                log.warning("Could not hand text to the voice: %s", type(exc).__name__)
        updated = self.monitor.update_callout(entry_id, epoch, result.to_dict())
        if updated is not None and result.status in ("ok", "discarded", "error"):
            self.transcript.write(epoch, {
                "kind": "callout", "id": entry_id, "status": result.status, "text": result.text,
                "model": result.model, "cost_usd": round(result.cost_usd, 6), "note": result.note,
                "prompt_tokens": result.prompt_tokens, "completion_tokens": result.completion_tokens})

    def submit(self, entry: dict, epoch: int, ctx: Optional[dict] = None, history: tuple = ()) -> None:
        """Called once for each new log entry (from the event loop; must not block). `ctx` is the mission
        briefing at this moment and `history` the captions of what just happened, both for the AI."""
        self.transcript.write(epoch, {k: entry[k] for k in ("id", "type", "ts", "met", "caption", "numbers")}
                              | {"kind": "event"})
        event = stale_proof(entry)           # fast-moving moments are told without stale numbers (stale.py)
        self._meta[entry["id"]] = (time.monotonic(), bool(entry.get("fast")))
        pre = self.service.precheck()
        if pre is not None:
            self._finish(entry["id"], epoch, pre, event["caption"], entry["type"])
            return
        self.monitor.update_callout(entry["id"], epoch, CalloutResult("pending").to_dict())
        while len(self._queue) >= QUEUE_LIMIT:
            old_id, old_epoch, old_event, _, _ = self._queue.popleft()
            self._finish(old_id, old_epoch, CalloutResult("skipped", note="too many events at once"),
                         old_event["caption"], old_event["type"])
        self._queue.append((entry["id"], epoch, event, ctx, tuple(history)))
        if self._wake is not None:
            self._wake.set()

    def drop_waiting(self, floor_id: int) -> None:
        """The flight has ended (crash, landing): nothing older than `floor_id` may be spoken any more.
        Calls still waiting are dropped; one already out with the AI is silenced when it comes back."""
        self.floor_id = max(self.floor_id, floor_id)
        keep = deque()
        while self._queue:
            item = self._queue.popleft()
            if item[0] < floor_id:
                self._finish(item[0], item[1], CalloutResult("skipped", note="the flight was over"),
                             item[2]["caption"], item[2]["type"])
            else:
                keep.append(item)
        self._queue = keep

    async def run(self) -> None:
        self._wake = asyncio.Event()
        if self._queue:
            self._wake.set()
        while True:
            await self._wake.wait()
            self._wake.clear()
            while self._queue:
                entry_id, epoch, event, ctx, history = self._queue.popleft()
                if epoch != self.monitor.epoch:
                    continue                      # a new launch cleared the log while this waited
                try:
                    result = await asyncio.to_thread(self.service.call, event, self.get_persona(), ctx, history)
                except Exception as exc:  # noqa: BLE001 - never let the worker die
                    log.error("Callout worker error: %s", type(exc).__name__)
                    result = CalloutResult("error", note="The AI call failed.")
                self._finish(entry_id, epoch, result, event["caption"], event["type"])
