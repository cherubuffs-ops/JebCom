"""JebCom web app: FastAPI + a WebSocket that streams telemetry to the dashboard."""
from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .callouts import (DEFAULT_PERSONA, PERSONAS, PROVIDERS, REASONING_EFFORTS, CalloutRunner, CalloutService,
                       Transcript, friendly_error)
from .debrief import DebriefManager, DebriefRunner, MissionStore, speech_seconds, spoken_debrief
from .events import EventConfig, MissionMonitor
from .stale import MAX_FAST_AGE_S
from .prices import DISCLAIMER, PRICE_SOURCES, PRICES_CHECKED_ON, SpendLedger
from .telemetry import MOCK_SCENARIOS, TelemetrySource
from .tts import (BABBLE_INTERVALS, ENGINE_CLASSES, ENGINE_LABELS, TTS_DEFAULTS, VOICES_DIR, Pronunciations,
                  Speaker, SynthManager, VoiceRenderer, WinsoundOutput, engine_availability)

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT / "data"
MISSIONS_DIR = ROOT / "missions"          # one dated .json and .md per finished flight (Phase 5)
CONFIG_PATH = ROOT / "config.yaml"
EXAMPLE_PATH = ROOT / "config.example.yaml"

DATA_DIR.mkdir(exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(DATA_DIR / "jebcom.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("jebcom")


def load_config() -> dict:
    if not CONFIG_PATH.exists() and EXAMPLE_PATH.exists():
        shutil.copy(EXAMPLE_PATH, CONFIG_PATH)
    with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False)


config = load_config()
config.setdefault("mock_mode", True)
config.setdefault("krpc", {"address": "127.0.0.1", "port": 50000})
config.setdefault("mock", {"scenario": "launch", "speed": 1.0})

source = TelemetrySource(
    mock_mode=bool(config["mock_mode"]),
    address=config["krpc"]["address"],
    port=int(config["krpc"]["port"]),
    scenario=config["mock"]["scenario"],
    speed=float(config["mock"]["speed"]),
)


# ---- LLM settings. API keys are stored per provider so a key can only ever go to its own provider.
_llm = config.setdefault("llm", {})
for _k, _v in (("provider", "deepseek"), ("base_url", ""), ("model", "deepseek-flash"),
               ("spend_cap_usd", 1.0), ("timeout_s", 6.0)):
    _llm.setdefault(_k, _v)
_llm.setdefault("api_keys", {})
_llm.setdefault("price_table", {})
_legacy_key = _llm.pop("api_key", "")          # older config.example.yaml had a single key field
if _legacy_key and not _llm["api_keys"].get(_llm["provider"]):
    _llm["api_keys"][_llm["provider"]] = _legacy_key
config.setdefault("persona", DEFAULT_PERSONA)

monitor = MissionMonitor(EventConfig.from_dict(config.get("events")))
ledger = SpendLedger(DATA_DIR / "spend.json")
service = CalloutService(lambda: config, ledger)
transcript = Transcript(DATA_DIR / "missions")


def current_persona() -> str:
    return config["persona"] if config["persona"] in PERSONAS else DEFAULT_PERSONA


# ---- Voice (Phase 4). Kokoro on the CPU by default; see tts.py.
_tts = config.setdefault("tts", {})
if "speed" not in _tts:
    # The Phase 0 example config carried an unused voice (af_sarah). Noah's chosen default is bm_george
    # at speed 0.9, so move configs that never had the Phase 4 keys over to it once.
    _tts["voice"] = TTS_DEFAULTS["voice"]
for _k, _v in TTS_DEFAULTS.items():
    _tts.setdefault(_k, _v)
# YAML reads an unquoted `off` as the boolean False (the Phase 0 example config had `babble: off`).
if _tts["babble"] in (False, None, ""):
    _tts["babble"] = "off"
_tts["babble"] = str(_tts["babble"])


def tts_cfg() -> dict:
    return config["tts"]


synth_manager = SynthManager(tts_cfg)
speaker = Speaker(VoiceRenderer(synth_manager, tts_cfg, Pronunciations()), WinsoundOutput(DATA_DIR / "audio"), tts_cfg)
runner = CalloutRunner(monitor, service, transcript, current_persona, on_final=speaker.say,
                       on_final_fast=lambda text: speaker.say(text, max_wait_s=MAX_FAST_AGE_S))

# ---- Debrief (Phase 5): decides when a flight is over, writes the debrief, saves it under missions/.
debrief_manager = DebriefManager(monitor.detector.cfg.debrief_orbit_hold_s, monitor.detector.cfg.fallback_atmosphere_m)
mission_store = MissionStore(MISSIONS_DIR)
debrief_runner = DebriefRunner(debrief_manager, service, mission_store, current_persona,
                               lambda: monitor.read(None, 0), speaker.say, lambda: mission_notes())


def all_entries() -> list:
    return monitor.read(None, 0)[2]


NOTES_MAX = 800


def mission_notes() -> str:
    return str(config.get("mission_notes") or "").strip()


def krpc_connected() -> bool:
    st = source.status()
    return st.get("mode") == "krpc" and bool(st.get("connected"))


async def event_loop() -> None:
    """The one server-side loop: read the telemetry ~10 times a second and feed the event detector.
    It runs whether or not a browser is open, and there is only ever one detector. New events are
    handed to the callout runner, which asks the LLM in the background (this loop never waits)."""
    while True:
        try:
            ctx = source.context()
            notes = mission_notes()
            if notes:                                  # the player's own background for this mission
                ctx = dict(ctx or {}, notes=notes)
            # Idle chatter only when the AI is actually working: it is written by the AI or not at all.
            snap = source.snapshot()
            added = monitor.process(snap, ctx, allow_chatter=service.state() == "ok")
            ended = [e["id"] for e in added if e["type"] in ("crash", "flight_over")]
            if ended:                    # the flight is over: nothing older may still be spoken over the wreck
                runner.drop_waiting(min(ended))
                speaker.clear()
            for entry in added:
                runner.submit(entry, monitor.epoch, ctx, monitor.recent_captions(entry["id"]))
            request = debrief_manager.observe(snap, ctx, added, monitor.epoch, all_entries,
                                              monitor.detector.primary_name)
            if request is not None:
                debrief_runner.start(request)
        except Exception:  # noqa: BLE001 - never let a bad tick kill the loop
            log.error("Event detection error:\n%s", traceback.format_exc())
        await asyncio.sleep(0.1)


async def local_probe_loop() -> None:
    """While a local model (LM Studio / Ollama) is selected, check every few seconds that it answers."""
    while True:
        try:
            await asyncio.to_thread(service.probe_local)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(4)


@asynccontextmanager
async def lifespan(app: FastAPI):
    tasks = [asyncio.create_task(c) for c in (event_loop(), runner.run(), local_probe_loop())]
    speaker.start()
    try:
        yield
    finally:
        speaker.stop()
        for t in tasks:
            t.cancel()
        for t in tasks:
            try:
                await t
            except asyncio.CancelledError:
                pass


app = FastAPI(title="JebCom", version=__version__, lifespan=lifespan)


@app.middleware("http")
async def no_stale_pages(request, call_next):
    """Make the browser re-check the dashboard files each time, so an update is never hidden by a
    cached old app.js (it only compares a version tag, so it is cheap)."""
    response = await call_next(request)
    if not request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def settings_view() -> dict:
    return {
        "version": __version__,
        "mock_mode": bool(config["mock_mode"]),
        "krpc_address": config["krpc"]["address"],
        "krpc_port": int(config["krpc"]["port"]),
        "scenario": config["mock"]["scenario"],
        "scenarios": list(MOCK_SCENARIOS),
        "speed": float(config["mock"]["speed"]),
    }


@app.get("/api/settings")
def get_settings():
    return settings_view()


@app.post("/api/settings")
def post_settings(body: dict):
    """Accepts any of: mock_mode, krpc_address, krpc_port, scenario, speed."""
    try:
        if "krpc_address" in body or "krpc_port" in body:
            addr = str(body.get("krpc_address", config["krpc"]["address"])).strip() or "127.0.0.1"
            port = int(body.get("krpc_port", config["krpc"]["port"]))
            if not 1 <= port <= 65535:
                raise ValueError("Port must be between 1 and 65535")
            config["krpc"] = {"address": addr, "port": port}
            source.set_krpc_address(addr, port)
        if "scenario" in body:
            source.set_scenario(str(body["scenario"]))
            config["mock"]["scenario"] = source.scenario
            monitor.reset()
        if "speed" in body:
            speed = float(body["speed"])
            if speed not in (1.0, 2.0):
                raise ValueError("Speed must be 1 or 2")
            config["mock"]["speed"] = speed
            source.set_speed(speed)
        if "mock_mode" in body:
            config["mock_mode"] = bool(body["mock_mode"])
            source.set_mode(mock=config["mock_mode"])
            monitor.reset()
        elif "krpc_address" in body or "krpc_port" in body:
            if not config["mock_mode"]:
                source.reconnect()
                monitor.reset()
        save_config(config)
    except Exception as exc:  # noqa: BLE001
        log.error("Bad settings request: %s\n%s", exc, traceback.format_exc())
        return JSONResponse({"error": str(exc)}, status_code=400)
    return settings_view()


@app.post("/api/reconnect")
def reconnect():
    if config["mock_mode"]:
        return JSONResponse({"error": "Mock mode is on. Switch to kRPC first."}, status_code=400)
    source.reconnect()
    monitor.reset()
    return {"ok": True}


@app.post("/api/mock/restart")
def mock_restart():
    source.restart_mock()
    monitor.reset()
    return {"ok": True}


# ---------------------------------------------------------------- AI (LLM) settings

def llm_view() -> dict:
    s = service.settings()
    keys = config["llm"].get("api_keys") or {}
    return {
        "providers": [{"id": k, "label": v["label"], "local": v["local"], "model": v["model"],
                       "models": v["models"], "base_url": v["base_url"],
                       "has_key": bool((keys.get(k) or "").strip())} for k, v in PROVIDERS.items()],
        "provider": s.provider,
        "model": s.model,
        "base_url": config["llm"].get("base_url", ""),
        "spend_cap_usd": s.cap_usd,
        "timeout_s": s.timeout_s,
        "chatter": bool(monitor.detector.cfg.chatter),
        "reasoning_effort": str(config["llm"].get("reasoning_effort") or ""),
        "persona": current_persona(),
        "personas": [{"id": k, "label": v["label"]} for k, v in PERSONAS.items()],
        "price_table": {k: list(v) for k, v in s.price_table.items()},
        "price_overrides": config["llm"].get("price_table") or {},
        "disclaimer": DISCLAIMER,
        "prices_checked_on": PRICES_CHECKED_ON,
        "price_sources": PRICE_SOURCES,
        "status": service.status(krpc_connected()),
    }


@app.get("/api/llm")
def get_llm():
    return llm_view()


@app.post("/api/llm")
def post_llm(body: dict):
    """Accepts any of: provider, model, base_url, api_key, clear_api_key, spend_cap_usd, timeout_s,
    reasoning_effort, chatter, persona, price_overrides ({model: [input, output]}). The API key is never sent back out."""
    llm = config["llm"]
    try:
        provider = str(body.get("provider", llm["provider"]))
        if provider not in PROVIDERS:
            raise ValueError("Unknown provider.")
        if "provider" in body:
            llm["provider"] = provider
        if "model" in body:
            llm["model"] = str(body["model"]).strip()
        if "base_url" in body:
            url = str(body["base_url"]).strip()
            if url and not url.lower().startswith(("http://", "https://")):
                raise ValueError("The base URL must start with http:// or https://")
            llm["base_url"] = url
        if "spend_cap_usd" in body:
            cap = float(body["spend_cap_usd"])
            if not 0 <= cap <= 10000:
                raise ValueError("The spend cap must be between 0 and 10000 dollars.")
            llm["spend_cap_usd"] = cap
        if "chatter" in body:
            on = bool(body["chatter"])
            monitor.detector.cfg.chatter = on            # the detectors share this one config object
            config.setdefault("events", {})["chatter"] = on
        if "timeout_s" in body:
            wait = float(body["timeout_s"])
            if not 2 <= wait <= 60:
                raise ValueError("The wait time must be between 2 and 60 seconds.")
            llm["timeout_s"] = wait
        if "reasoning_effort" in body:
            effort = str(body["reasoning_effort"] or "")
            if effort not in ("",) + REASONING_EFFORTS:
                raise ValueError("Unknown thinking setting.")
            llm["reasoning_effort"] = effort
        if body.get("clear_api_key"):
            llm["api_keys"].pop(provider, None)
        elif str(body.get("api_key", "")).strip():
            llm["api_keys"][provider] = str(body["api_key"]).strip()
        if "persona" in body:
            if body["persona"] not in PERSONAS:
                raise ValueError("Unknown persona.")
            config["persona"] = body["persona"]
        if "price_overrides" in body:
            clean = {}
            for name, rates in (body["price_overrides"] or {}).items():
                name = str(name).strip()
                pin, pout = float(rates[0]), float(rates[1])
                if not name or pin < 0 or pout < 0:
                    raise ValueError("Every price row needs a model name and prices of 0 or more.")
                clean[name] = [pin, pout]
            llm["price_table"] = clean
        save_config(config)
    except Exception as exc:  # noqa: BLE001
        log.error("Bad AI settings request: %s", type(exc).__name__)
        return JSONResponse({"error": f"Could not save: {exc}"}, status_code=400)
    service.settings_changed()
    service.probe_local()
    return llm_view()


@app.post("/api/llm/reset_spend")
def reset_spend():
    ledger.reset()
    service.settings_changed()
    return llm_view()


@app.get("/api/llm/models")
def llm_models():
    try:
        return {"models": service.list_models()}
    except Exception as exc:  # noqa: BLE001
        msg = str(exc) if isinstance(exc, ValueError) else friendly_error(exc, service.settings())
        return JSONResponse({"error": msg}, status_code=400)


# ---------------------------------------------------------------- Voice settings

_voice_names: list = []


def kokoro_voice_names() -> list:
    """English Kokoro voices found in the voices file (no model load needed)."""
    if not _voice_names:
        try:
            import numpy as np
            with np.load(VOICES_DIR / "voices-v1.0.bin", allow_pickle=True) as bank:
                names = sorted(n for n in bank.files if n.startswith(("af_", "am_", "bf_", "bm_")))
            _voice_names.extend(names)
        except Exception:  # noqa: BLE001
            _voice_names.extend(["bm_george", "bm_daniel", "bm_fable", "bm_lewis", "am_adam", "af_sarah"])
    return _voice_names


def _load_voice_engine() -> None:
    """After the engine setting changes, load the new engine now so the dashboard can say at once
    whether it started (or why it fell back), instead of waiting for the next spoken line."""
    try:
        synth_manager.ensure()
    except Exception:  # noqa: BLE001 - the plain-language reason is already in synth_manager.message
        pass


def voice_status() -> dict:
    sp = speaker.status()
    return {
        "muted": sp["muted"], "speaking": sp["speaking"], "pending": sp["pending"],
        "active": ENGINE_LABELS.get(synth_manager.active or "", ""),
        "message": sp["error"] or synth_manager.message,
        "cpu_only": synth_manager.providers == ["CPUExecutionProvider"] if synth_manager.providers else None,
    }


def voice_view() -> dict:
    cfg = tts_cfg()
    avail = engine_availability(cfg)
    return {
        "engine": cfg["engine"],
        "engines": [{"id": k, "label": ENGINE_LABELS[k], "available": avail[k][0], "reason": avail[k][1]}
                    for k in ENGINE_CLASSES],
        "voice": cfg["voice"], "voices": kokoro_voice_names(), "speed": cfg["speed"],
        "radio_effect": bool(cfg["radio_effect"]), "static_amount": cfg["static_amount"],
        "kerbal_mode": bool(cfg["kerbal_mode"]), "pitch_semitones": cfg["pitch_semitones"],
        "babble": cfg["babble"], "babble_options": ["off"] + list(BABBLE_INTERVALS),
        "muted": bool(cfg["muted"]),
        "status": voice_status(),
    }


@app.get("/api/voice")
def get_voice():
    return voice_view()


@app.post("/api/voice")
def post_voice(body: dict):
    """Accepts any of: engine, voice, speed, radio_effect, static_amount, kerbal_mode, pitch_semitones,
    babble, muted."""
    cfg = tts_cfg()
    try:
        if "engine" in body:
            if body["engine"] not in ENGINE_CLASSES:
                raise ValueError("Unknown voice engine.")
            if body["engine"] != cfg["engine"]:
                cfg["engine"] = body["engine"]
                synth_manager.reset()
                threading.Thread(target=_load_voice_engine, name="voice-load", daemon=True).start()
        if "voice" in body:
            if str(body["voice"]) not in kokoro_voice_names():
                raise ValueError("Unknown voice.")
            cfg["voice"] = str(body["voice"])
        if "speed" in body:
            speed = float(body["speed"])
            if not 0.5 <= speed <= 1.5:
                raise ValueError("Speed must be between 0.5 and 1.5.")
            cfg["speed"] = speed
        if "static_amount" in body:
            amount = float(body["static_amount"])
            if not 0 <= amount <= 100:
                raise ValueError("Static must be between 0 and 100.")
            cfg["static_amount"] = amount
        if "pitch_semitones" in body:
            pitch = float(body["pitch_semitones"])
            if not 0 <= pitch <= 8:
                raise ValueError("Pitch must be between 0 and 8 semitones.")
            cfg["pitch_semitones"] = pitch
        if "babble" in body:
            if body["babble"] not in ["off"] + list(BABBLE_INTERVALS):
                raise ValueError("Unknown babble setting.")
            cfg["babble"] = body["babble"]
        for key in ("radio_effect", "kerbal_mode"):
            if key in body:
                cfg[key] = bool(body[key])
        if "muted" in body:
            cfg["muted"] = bool(body["muted"])
            speaker.set_muted(cfg["muted"])
        save_config(config)
    except Exception as exc:  # noqa: BLE001
        log.error("Bad voice settings request: %s", type(exc).__name__)
        return JSONResponse({"error": f"Could not save: {exc}"}, status_code=400)
    return voice_view()


@app.post("/api/voice/test")
def test_voice():
    if tts_cfg()["muted"]:
        return JSONResponse({"error": "The voice is muted. Press Unmute first."}, status_code=400)
    speaker.say("Radio check, JebCom. How do you read? Max-Q at 24.5 kPa, 5.2 km.")
    return {"ok": True}


# ---------------------------------------------------------------- Mission notes

@app.get("/api/notes")
def get_notes():
    return {"notes": mission_notes(), "max": NOTES_MAX}


@app.post("/api/notes")
def post_notes(body: dict):
    """Background the player wants mission control to know, for example "a big satellite, going to Duna to land
    a rover". Saved in config.yaml; shown to the AI in only a few lines, and to the debrief."""
    text = " ".join(str(body.get("notes", "")).split())
    if len(text) > NOTES_MAX:
        return JSONResponse({"error": f"Keep the notes under {NOTES_MAX} characters."}, status_code=400)
    config["mission_notes"] = text
    save_config(config)
    return {"notes": text, "max": NOTES_MAX}


# ---------------------------------------------------------------- Debrief (Phase 5)

def debrief_view(rec: dict) -> dict:
    return {"status": "ready", "id": rec.get("id", ""), "saved_at": rec.get("saved_at", ""),
            "packet": rec["packet"], "debrief": rec["debrief"],
            "seconds": round(speech_seconds(spoken_debrief(rec["debrief"])))}


@app.get("/api/debriefs")
def list_debriefs():
    return {"flights": mission_store.list()}


@app.get("/api/debriefs/{flight_id}")
def get_debrief(flight_id: str):
    rec = mission_store.get(flight_id)
    if rec is None:
        return JSONResponse({"error": "That flight could not be found."}, status_code=404)
    try:
        return debrief_view(rec)
    except (KeyError, TypeError):
        return JSONResponse({"error": "That flight file is damaged."}, status_code=404)


@app.post("/api/debrief/end")
def end_flight():
    """The End flight button: debrief the flight now."""
    try:
        request = debrief_manager.end_now(all_entries)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    debrief_runner.start(request)
    return {"ok": True}


@app.post("/api/debrief/replay")
def replay_debrief(body: dict):
    """Say a debrief again: the one with the given id, otherwise the one on the card."""
    if tts_cfg()["muted"]:
        return JSONResponse({"error": "The voice is muted. Press Unmute first."}, status_code=400)
    if body.get("id"):
        rec = mission_store.get(str(body["id"]))
        deb = rec["debrief"] if rec and "debrief" in rec else None
    else:
        _, cur = debrief_manager.view()
        deb = cur["debrief"] if cur and cur.get("status") == "ready" else None
    if not deb:
        return JSONResponse({"error": "There is no debrief to play yet."}, status_code=400)
    speaker.say(spoken_debrief(deb))
    return {"ok": True}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    seen_epoch, last_rev, seen_debrief = None, 0, -1
    try:
        while True:
            tel = source.snapshot()
            seen_epoch, last_rev, events = monitor.read(seen_epoch, last_rev)
            drev, dcur = debrief_manager.view()
            extra = {}
            if drev != seen_debrief:                  # only when the card changes (or is cleared)
                seen_debrief = drev
                extra["debrief"] = dcur
            await ws.send_json({**extra,
                "status": source.status(),
                "telemetry": tel.to_dict() if tel else None,
                "events": events,
                "log_epoch": seen_epoch,
                "llm": service.status(krpc_connected()),
                "voice": voice_status(),
                "context": source.context(),
            })
            await asyncio.sleep(0.1)  # 10 Hz to the browser
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:  # noqa: BLE001
        log.error("WebSocket error:\n%s", traceback.format_exc())


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/", StaticFiles(directory=WEB_DIR), name="web")
