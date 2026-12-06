"""JebCom web app: FastAPI + a WebSocket that streams telemetry to the dashboard."""
from __future__ import annotations

import asyncio
import logging
import shutil
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

import yaml
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .events import EventConfig, MissionMonitor
from .telemetry import MOCK_SCENARIOS, TelemetrySource

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT / "data"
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


monitor = MissionMonitor(EventConfig.from_dict(config.get("events")))


async def event_loop() -> None:
    """The one server-side loop: read the telemetry ~10 times a second and feed the event detector.
    It runs whether or not a browser is open, and there is only ever one detector."""
    while True:
        try:
            monitor.process(source.snapshot())
        except Exception:  # noqa: BLE001 - never let a bad tick kill the loop
            log.error("Event detection error:\n%s", traceback.format_exc())
        await asyncio.sleep(0.1)


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(event_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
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


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    seen_epoch, last_id = None, 0
    try:
        while True:
            tel = source.snapshot()
            seen_epoch, events = monitor.read(seen_epoch, last_id)
            if events:
                last_id = events[-1]["id"]
            await ws.send_json({
                "status": source.status(),
                "telemetry": tel.to_dict() if tel else None,
                "events": events,
                "log_epoch": seen_epoch,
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
