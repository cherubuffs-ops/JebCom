// JebCom dashboard. All gauges are drawn from scratch (canvas / DOM). No game art.
"use strict";

const $ = (id) => document.getElementById(id);
let tel = null;          // latest telemetry (or null)
let status = {};         // latest status
let settings = null;
let dirtyUntil = 0;      // don't overwrite inputs the user is editing

// ---------------------------------------------------------------- formatting
function dash(v) { return v === null || v === undefined || Number.isNaN(v); }
function fmtDist(m) {
  if (dash(m)) return "---";
  const a = Math.abs(m);
  if (a >= 1e6) return (m / 1000).toLocaleString("en-US", { maximumFractionDigits: 0 }) + " km";
  if (a >= 10000) return (m / 1000).toFixed(1) + " km";
  return Math.round(m).toLocaleString("en-US") + " m";
}
function fmtSpeed(v) {
  if (dash(v)) return "---";
  return (Math.abs(v) >= 10 ? Math.round(v) : v.toFixed(1)).toLocaleString("en-US") + " m/s";
}
function fmtTime(t) {
  if (dash(t)) return "---";
  const s = Math.max(0, Math.floor(t));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return `T+${h ? h + ":" : ""}${String(m).padStart(h ? 2 : 1, "0")}:${String(sec).padStart(2, "0")}`;
}
function set(id, txt) { const el = $(id); if (el.textContent !== txt) el.textContent = txt; }

// ---------------------------------------------------------------- DOM readouts
function updateReadouts() {
  const off = !tel;
  set("vesselName", off ? "---" : tel.vessel_name || "---");
  set("situation", off ? "---" : tel.situation.replace("_", " ").toUpperCase());
  set("body", off ? "---" : tel.body);
  set("missionTime", off ? "---" : status.mode === "mock" ? fmtTime(tel.t) : "LIVE");

  set("rdAlt", off ? "---" : fmtDist(tel.mean_altitude));
  set("rdApo", off ? "---" : fmtDist(tel.apoapsis_altitude));
  set("rdPeri", off ? "---" : fmtDist(tel.periapsis_altitude));
  set("rdSpeed", off ? "---" : fmtSpeed(tel.speed));
  set("rdVs", off ? "---" : fmtSpeed(tel.vertical_speed));
  set("rdStage", off ? "---" : String(tel.current_stage));
  set("rdG", off ? "---" : tel.g_force.toFixed(2) + " g");
  set("rdQ", off ? "---" : (tel.dynamic_pressure / 1000).toFixed(1) + " kPa");
  set("rdLf", off ? "---" : tel.liquid_fuel_pct.toFixed(0) + " %");
  set("rdPitch", off ? "---" : tel.pitch.toFixed(0) + "°");
  set("rdHeading", off ? "---" : tel.heading.toFixed(0) + "°");
  set("rdRoll", off ? "---" : tel.roll.toFixed(0) + "°");
  set("thrText", off ? "---" : Math.round(tel.throttle * 100) + " %");
  $("thrFill").style.width = off ? "0%" : tel.throttle * 100 + "%";

  // staging stack
  const stack = $("stageStack");
  const fuels = off ? [] : tel.stage_fuels.slice().sort((a, b) => b[0] - a[0]);
  if (stack.children.length !== fuels.length) stack.innerHTML = fuels.map(() => '<div class="stage"></div>').join("");
  fuels.forEach(([n, pct], i) => {
    const el = stack.children[i];
    el.className = "stage" + (n === tel.current_stage ? " current" : pct <= 0.05 ? " gone" : "");
    el.innerHTML = `<div class="lab"><span>STAGE ${n}</span><span>${pct.toFixed(0)}%</span></div>` +
                   `<div class="bar"><i style="width:${Math.max(0, Math.min(100, pct))}%"></i></div>`;
  });
}

function updateBadge() {
  const b = $("connBadge");
  const banner = $("banner");
  let cls = "badge badge-off", txt = "DISCONNECTED";
  if (status.mode === "mock") {
    cls = "badge badge-mock"; txt = "MOCK";
  } else if (status.mode === "krpc" && status.connected) {
    cls = "badge badge-ok"; txt = "CONNECTED TO kRPC" + (status.version ? " " + status.version : "");
  }
  if (b.className !== cls) b.className = cls;
  set("connBadge", txt);

  // banner: only for real problems
  if (status.mode === "krpc" && !status.connected) {
    banner.hidden = false; banner.className = "banner bad"; banner.textContent = status.message || "Disconnected.";
  } else if (status.mode === "krpc" && status.connected && !tel) {
    banner.hidden = false; banner.className = "banner"; banner.textContent = status.message;
  } else {
    banner.hidden = true;
  }
  set("statusMsg", status.mode === "mock" && status.mock_finished
    ? "Mock flight finished. Press Restart to fly it again." : (status.message || ""));
  if (status.mode === "mock") $("mockProgress").style.width = (status.mock_progress || 0) * 100 + "%";
}

// ---------------------------------------------------------------- navball
const ball = $("navball");
const bctx = ball.getContext("2d");
function drawNavball() {
  const W = ball.width, H = ball.height, cx = W / 2, cy = H / 2, R = W / 2 - 4;
  const pitch = tel ? tel.pitch : 0, heading = tel ? tel.heading : 0, roll = tel ? tel.roll : 0;
  const k = R / 55; // pixels per degree
  bctx.clearRect(0, 0, W, H);
  bctx.save();
  bctx.beginPath(); bctx.arc(cx, cy, R, 0, Math.PI * 2); bctx.clip();

  bctx.translate(cx, cy);
  bctx.rotate((-roll * Math.PI) / 180);
  const horizonY = pitch * k; // looking up (pitch>0) pushes the horizon down
  const big = R * 4;
  // sky and ground
  let g = bctx.createLinearGradient(0, horizonY - big, 0, horizonY);
  g.addColorStop(0, "#0f3b78"); g.addColorStop(1, "#3f8fe0");
  bctx.fillStyle = g; bctx.fillRect(-big, horizonY - big, big * 2, big);
  g = bctx.createLinearGradient(0, horizonY, 0, horizonY + big);
  g.addColorStop(0, "#8a5a2b"); g.addColorStop(1, "#3a230f");
  bctx.fillStyle = g; bctx.fillRect(-big, horizonY, big * 2, big);

  // pitch ladder
  bctx.strokeStyle = "rgba(255,255,255,0.75)"; bctx.fillStyle = "rgba(255,255,255,0.85)";
  bctx.font = "12px 'Share Tech Mono', monospace"; bctx.textAlign = "center"; bctx.textBaseline = "middle";
  for (let p = -90; p <= 90; p += 10) {
    const y = horizonY - p * k;
    if (Math.abs(y) > R * 1.3) continue;
    const half = p === 0 ? R * 2 : p % 30 === 0 ? 38 : 22;
    bctx.lineWidth = p === 0 ? 2.5 : 1.2;
    bctx.beginPath(); bctx.moveTo(-half, y); bctx.lineTo(half, y); bctx.stroke();
    if (p !== 0 && p % 30 === 0) { bctx.fillText(String(Math.abs(p)), -half - 14, y); bctx.fillText(String(Math.abs(p)), half + 14, y); }
  }
  // heading ticks along the horizon
  bctx.lineWidth = 1.5; bctx.textBaseline = "top";
  const cardinals = { 0: "N", 90: "E", 180: "S", 270: "W" };
  for (let d = -80; d <= 80; d += 5) {
    let h = Math.round((heading + d) / 5) * 5;
    const x = (h - heading) * k;
    if (Math.abs(x) > R * 1.2) continue;
    const major = h % 10 === 0;
    bctx.beginPath(); bctx.moveTo(x, horizonY); bctx.lineTo(x, horizonY + (major ? 9 : 5)); bctx.stroke();
    const hn = ((h % 360) + 360) % 360;
    if (major && hn % 30 === 0) {
      bctx.fillStyle = cardinals[hn] ? "#ffb347" : "rgba(255,255,255,0.85)";
      bctx.fillText(cardinals[hn] || String(hn), x, horizonY + 12);
    }
  }
  bctx.restore();

  // sphere shading (makes it read as a ball)
  const sh = bctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
  sh.addColorStop(0, "rgba(255,255,255,0.18)");
  sh.addColorStop(0.55, "rgba(0,0,0,0)");
  sh.addColorStop(1, "rgba(0,0,0,0.65)");
  bctx.fillStyle = sh; bctx.beginPath(); bctx.arc(cx, cy, R, 0, Math.PI * 2); bctx.fill();

  // fixed vessel marker (orange wings)
  bctx.strokeStyle = "#ff9a1f"; bctx.lineWidth = 4; bctx.lineCap = "round";
  bctx.beginPath();
  bctx.moveTo(cx - 62, cy); bctx.lineTo(cx - 20, cy); bctx.lineTo(cx - 8, cy + 10);
  bctx.moveTo(cx + 62, cy); bctx.lineTo(cx + 20, cy); bctx.lineTo(cx + 8, cy + 10);
  bctx.stroke();
  bctx.fillStyle = "#ff9a1f"; bctx.beginPath(); bctx.arc(cx, cy, 4, 0, Math.PI * 2); bctx.fill();
  if (!tel) { bctx.fillStyle = "rgba(0,0,0,0.55)"; bctx.beginPath(); bctx.arc(cx, cy, R, 0, Math.PI * 2); bctx.fill(); }
}

// ---------------------------------------------------------------- altimeter tape
const tape = $("altTape");
const tctx = tape.getContext("2d");
let tapeRange = 300; // visible half-range in meters, eased
function niceStep(x) {
  const p = Math.pow(10, Math.floor(Math.log10(x)));
  const f = x / p;
  return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p;
}
function drawTape() {
  const W = tape.width, H = tape.height, cy = H / 2;
  const alt = tel ? tel.mean_altitude : 0;
  const targetRange = alt < 1500 ? 300 : alt < 8000 ? 1500 : alt < 60000 ? 8000 : 30000;
  tapeRange += (targetRange - tapeRange) * 0.08;
  const pxPerM = (H / 2) / tapeRange;
  tctx.clearRect(0, 0, W, H);
  tctx.fillStyle = "#0d0f11"; tctx.fillRect(0, 0, W, H);

  const major = niceStep(tapeRange / 2.2);
  const minor = major / 5;
  const lo = alt - tapeRange, hi = alt + tapeRange;
  tctx.font = "14px 'Share Tech Mono', monospace"; tctx.textBaseline = "middle"; tctx.textAlign = "left";
  for (let v = Math.ceil(lo / minor) * minor; v <= hi; v += minor) {
    const y = cy - (v - alt) * pxPerM;
    const isMajor = Math.abs(v / major - Math.round(v / major)) < 1e-6;
    tctx.strokeStyle = isMajor ? "#5fe05a" : "#2c7a2a";
    tctx.lineWidth = isMajor ? 2 : 1;
    tctx.beginPath(); tctx.moveTo(W, y); tctx.lineTo(W - (isMajor ? 22 : 12), y); tctx.stroke();
    if (isMajor) {
      tctx.fillStyle = "#9fe69b";
      const txt = Math.abs(v) >= 10000 ? (v / 1000).toFixed(0) + "k" : Math.round(v).toLocaleString("en-US");
      tctx.fillText(txt, 8, y);
    }
  }
  // fade top/bottom
  const fade = tctx.createLinearGradient(0, 0, 0, H);
  fade.addColorStop(0, "rgba(13,15,17,0.95)"); fade.addColorStop(0.2, "rgba(13,15,17,0)");
  fade.addColorStop(0.8, "rgba(13,15,17,0)"); fade.addColorStop(1, "rgba(13,15,17,0.95)");
  tctx.fillStyle = fade; tctx.fillRect(0, 0, W, H);

  // pointer box with exact value
  tctx.fillStyle = "#1c2024"; tctx.strokeStyle = "#ff9a1f"; tctx.lineWidth = 2;
  tctx.beginPath(); tctx.moveTo(0, cy - 14); tctx.lineTo(W - 12, cy - 14); tctx.lineTo(W, cy);
  tctx.lineTo(W - 12, cy + 14); tctx.lineTo(0, cy + 14); tctx.closePath(); tctx.fill(); tctx.stroke();
  tctx.fillStyle = "#ff9a1f"; tctx.textAlign = "center";
  tctx.fillText(tel ? Math.round(alt).toLocaleString("en-US") : "---", (W - 12) / 2, cy + 1);
  if (!tel) { tctx.fillStyle = "rgba(0,0,0,0.5)"; tctx.fillRect(0, 0, W, H); }
}

// ---------------------------------------------------------------- mission log
let logEpoch = null;     // changes when the server starts a new flight (log cleared)
let lastEventId = 0;     // so a reconnect never duplicates rows
const EVENT_CLASS = {
  liftoff: "ok", orbit_achieved: "ok", max_q: "warn", low_fuel: "warn", tumble: "warn",
  reentry: "warn", crash: "bad",
};
function fmtMet(met) {
  if (dash(met)) return "T-  --:--";
  const s = Math.max(0, Math.floor(met));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return `T+${h ? h + ":" : ""}${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}
function updateLog(msg) {
  const box = $("logBox");
  if (msg.log_epoch !== logEpoch) {
    logEpoch = msg.log_epoch; lastEventId = 0;
    box.innerHTML = '<div class="log-empty">No events yet. Liftoff, max-Q, staging and the rest appear here as they happen.</div>';
  }
  const fresh = (msg.events || []).filter((e) => e.id > lastEventId);
  if (!fresh.length) return;
  const empty = box.querySelector(".log-empty");
  if (empty) empty.remove();
  const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  for (const e of fresh) {
    const row = document.createElement("div");
    row.className = "log-row " + (EVENT_CLASS[e.type] || "");
    const time = document.createElement("span"); time.className = "log-time"; time.textContent = fmtMet(e.met);
    const cap = document.createElement("span"); cap.className = "log-cap"; cap.textContent = e.caption;
    row.append(time, cap);
    box.appendChild(row);
    lastEventId = e.id;
  }
  if (stick) box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------- websocket
function connectWs() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    status = msg.status; tel = msg.telemetry;
    updateLog(msg);
    updateBadge(); updateReadouts();
    syncControls();
  };
  ws.onclose = () => {
    status = { mode: "krpc", connected: false, message: "Lost contact with the JebCom app. Is run.bat still open? Retrying..." };
    tel = null; updateBadge(); updateReadouts();
    setTimeout(connectWs, 1500);
  };
}

// ---------------------------------------------------------------- settings controls
async function api(path, body) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const data = await res.json();
  if (!res.ok) alert(data.error || "Something went wrong.");
  return data;
}
async function loadSettings() {
  // run.bat opens the browser before the server is ready, so keep trying until it answers.
  for (;;) {
    try { settings = await (await fetch("/api/settings")).json(); break; }
    catch (e) { await new Promise((r) => setTimeout(r, 1000)); }
  }
  $("scenario").innerHTML = settings.scenarios.map((s) => `<option value="${s}">${s === "launch" ? "Orbital launch" : "Crash"}</option>`).join("");
  $("krpcAddr").value = settings.krpc_address;
  $("krpcPort").value = settings.krpc_port;
  syncControls(true);
}
function syncControls(force) {
  if (!settings) return;
  if (!force && Date.now() < dirtyUntil) return;
  $("mockToggle").checked = settings.mock_mode;
  $("scenario").value = settings.scenario;
  $("speed").value = String(settings.speed);
  $("mockControls").style.display = settings.mock_mode ? "" : "none";
  $("krpcControls").style.display = settings.mock_mode ? "none" : "";
}
function touch() { dirtyUntil = Date.now() + 2000; }

$("mockToggle").onchange = async (e) => { touch(); settings = await api("/api/settings", { mock_mode: e.target.checked }); syncControls(true); };
$("scenario").onchange = async (e) => { touch(); settings = await api("/api/settings", { scenario: e.target.value }); };
$("speed").onchange = async (e) => { touch(); settings = await api("/api/settings", { speed: Number(e.target.value) }); };
$("btnRestart").onclick = () => api("/api/mock/restart");
$("btnApply").onclick = async () => {
  // An empty box means "use the standard value".
  const addr = $("krpcAddr").value.trim() || "127.0.0.1";
  const port = Number($("krpcPort").value) || 50000;
  $("krpcAddr").value = addr; $("krpcPort").value = port;
  settings = await api("/api/settings", { krpc_address: addr, krpc_port: port });
};
$("btnReconnect").onclick = () => api("/api/reconnect");
["krpcAddr", "krpcPort"].forEach((id) => $(id).addEventListener("input", touch));

// ---------------------------------------------------------------- main loop
function frame() { drawNavball(); drawTape(); requestAnimationFrame(frame); }
loadSettings().then(() => { connectWs(); frame(); });
