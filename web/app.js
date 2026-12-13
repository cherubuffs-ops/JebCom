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
const EVENT_CLASS = {
  liftoff: "ok", orbit_achieved: "ok", max_q: "warn", low_fuel: "warn", tumble: "warn",
  reentry: "warn", crash: "bad",
  pad_intro: "ok", target_set: "ok", target_changed: "ok", soi_change: "ok", altitude_milestone: "ok",
  apoapsis_clear: "ok", docked: "ok", escape: "ok", low_power: "warn", high_g: "warn", crew_change: "warn",
  chatter: "chat",
};
function updateBrief(c) {
  // One line that shows what mission control currently knows (from the mission briefing).
  if (!c || !c.vessel_name) { set("briefLine", ""); return; }
  const bits = [c.vessel_name];
  if (c.mass_t != null) bits.push(c.mass_t + " t");
  if (c.length_m != null) bits.push(c.length_m + " m long");
  bits.push(c.crew && c.crew.length ? "crew: " + c.crew.map((m) => m.name + " (" + m.role.toLowerCase() + ")").join(", ") : "unmanned");
  if (c.target_name) bits.push("target: " + c.target_name);
  if (c.electric_pct != null) bits.push("power " + Math.round(c.electric_pct) + "%");
  set("briefLine", "Mission control sees: " + bits.join(" \u00B7 "));
}
function fmtMet(met) {
  if (dash(met)) return "T-  --:--";
  const s = Math.max(0, Math.floor(met));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return `T+${h ? h + ":" : ""}${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
}
const logRows = new Map();   // event id -> { say } so a radio line can be added to its row later
function renderSay(el, c) {
  // c = the radio-line result for this event, or null. Always textContent, never innerHTML.
  el.textContent = ""; el.className = "log-say"; el.hidden = false;
  if (!c || ["no_key", "offline", "cap", "unpriced"].includes(c.status)) { el.hidden = true; return; }
  if (c.status === "pending") { el.className = "log-say dim"; el.textContent = "radio line..."; return; }
  if (c.status === "ok") {
    el.textContent = "\u201C" + c.text + "\u201D";
    const meta = document.createElement("span"); meta.className = "meta";
    meta.textContent = c.model + (c.cost_usd > 0 ? " \u00B7 $" + c.cost_usd.toFixed(5) : " \u00B7 free");
    el.appendChild(meta); return;
  }
  el.className = "log-say dim";
  if (c.status === "discarded") el.textContent = "Radio line discarded: " + c.note + ".";
  else if (c.status === "skipped") el.textContent = "No radio line (" + c.note + ").";
  else el.textContent = "No radio line: " + (c.note || "the AI call failed") + (c.note.endsWith(".") ? "" : ".");
}
function updateLog(msg) {
  const box = $("logBox");
  if (msg.log_epoch !== logEpoch) {
    logEpoch = msg.log_epoch; logRows.clear();
    box.innerHTML = '<div class="log-empty">No events yet. Liftoff, max-Q, staging and the rest appear here as they happen.</div>';
  }
  const fresh = msg.events || [];
  if (!fresh.length) return;
  const empty = box.querySelector(".log-empty");
  if (empty) empty.remove();
  const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  for (const e of fresh) {          // new rows, or a row whose radio line just arrived
    let r = logRows.get(e.id);
    if (!r) {
      const row = document.createElement("div");
      row.className = "log-row " + (EVENT_CLASS[e.type] || "");
      const time = document.createElement("span"); time.className = "log-time"; time.textContent = fmtMet(e.met);
      const body = document.createElement("div"); body.className = "log-body";
      const cap = document.createElement("div"); cap.className = "log-cap"; cap.textContent = e.caption;
      const say = document.createElement("div"); say.className = "log-say"; say.hidden = true;
      body.append(cap, say); row.append(time, body);
      box.appendChild(row);
      r = { say }; logRows.set(e.id, r);
    }
    renderSay(r.say, e.callout);
  }
  if (stick) box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------- Voice (Phase 4)
let voice = null;             // last /api/voice view

async function apiVoice(path, body, method) {
  const res = await fetch(path, method === "GET" ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const data = await res.json();
  if (!res.ok) { $("voiceMsg").textContent = data.error || "Something went wrong."; return null; }
  return data;
}
function applyVoiceStatus(s) {
  if (!s) return;
  const mb = $("btnMute");
  set("btnMute", s.muted ? "Unmute" : "Mute");
  const cls = "btn" + (s.muted ? " on" : "");
  if (mb.className !== cls) mb.className = cls;
  let text = s.message;
  if (!text) {
    text = s.muted ? "Muted: nothing is spoken." : "Voice: " + (s.active || "getting ready...") +
      (s.cpu_only ? " (CPU only)" : "") + (s.speaking === "callout" ? " \u00B7 speaking" : s.speaking === "babble" ? " \u00B7 babble" : "");
  }
  set("voiceMsg", text);
}
function renderVoice() {
  if (!voice) return;
  $("ttsEngine").innerHTML = voice.engines.map((e) =>
    `<option value="${e.id}" title="${e.available ? "" : e.reason}">${e.label}${e.available ? "" : " (not available)"}</option>`).join("");
  $("ttsEngine").value = voice.engine;
  $("ttsVoice").innerHTML = voice.voices.map((v) => `<option value="${v}">${v}</option>`).join("");
  $("ttsVoice").value = voice.voice;
  $("ttsSpeed").value = voice.speed;
  $("radioToggle").checked = voice.radio_effect;
  $("staticAmt").value = voice.static_amount; set("staticVal", String(Math.round(voice.static_amount)));
  $("kerbalToggle").checked = voice.kerbal_mode;
  $("pitchAmt").value = voice.pitch_semitones; set("pitchVal", voice.pitch_semitones + " st");
  $("babbleSel").innerHTML = voice.babble_options.map((b) => `<option value="${b}">${b}</option>`).join("");
  $("babbleSel").value = voice.babble;
  $("ttsVoiceBits").style.display = voice.engine === "kokoro" ? "" : "none";
  applyVoiceStatus(voice.status);
}
async function loadVoice() { voice = await apiVoice("/api/voice", null, "GET"); renderVoice(); }
async function saveVoice(body) {
  const data = await apiVoice("/api/voice", body);
  if (data) { voice = data; renderVoice(); } else { await loadVoice(); }
}
$("ttsEngine").onchange = (e) => saveVoice({ engine: e.target.value });
$("ttsVoice").onchange = (e) => saveVoice({ voice: e.target.value });
$("ttsSpeed").onchange = (e) => saveVoice({ speed: Number(e.target.value) });
$("radioToggle").onchange = (e) => saveVoice({ radio_effect: e.target.checked });
$("kerbalToggle").onchange = (e) => saveVoice({ kerbal_mode: e.target.checked });
$("babbleSel").onchange = (e) => saveVoice({ babble: e.target.value });
$("staticAmt").oninput = (e) => set("staticVal", e.target.value);
$("staticAmt").onchange = (e) => saveVoice({ static_amount: Number(e.target.value) });
$("pitchAmt").oninput = (e) => set("pitchVal", e.target.value + " st");
$("pitchAmt").onchange = (e) => saveVoice({ pitch_semitones: Number(e.target.value) });
$("btnMute").onclick = () => saveVoice({ muted: !(voice && voice.muted) });
$("btnVoiceTest").onclick = async () => { await apiVoice("/api/voice/test", {}); };

// ---------------------------------------------------------------- Voice & AI (Phase 3)
let llm = null;               // last /api/llm view (settings)
let llmFetchedModels = [];
const money = (x) => "$" + (x < 1 ? x.toFixed(4) : x.toFixed(2));

function applyLlmStatus(s) {
  // Banners and the spend line follow the live status that rides along with every websocket message.
  if (!s) return;
  const b = $("llmBanner");
  let text = "";
  if (s.state === "no_key") text = "Voice of mission control is offline \u2014 events are still being logged. Paste an API key under Voice & AI (or pick a local model) to get radio callouts.";
  else if (s.state === "offline") text = `Voice of mission control is offline \u2014 no local model answering at ${s.host}. Start ${s.label.replace(" (local)", "")}, or pick a cloud provider. Events are still being logged.`;
  else if (s.state === "cap") text = `Spend cap reached (${money(s.spent_usd)} of ${money(s.cap_usd)}). Events are still logged as plain captions. Raise the cap under Voice & AI to continue.`;
  else if (s.state === "unpriced") text = `No price is set for "${s.model}", so it will not be called. Add its price under Voice & AI, Prices.`;
  else if (s.state === "error") text = s.message;
  if (b.hidden !== !text) b.hidden = !text;
  set("llmBanner", text);
  const cls = "banner" + (s.state === "cap" || s.state === "error" ? " bad" : "");
  if (b.className !== cls) b.className = cls;
  const v = $("vramBanner");
  if (v.hidden !== !s.vram_warning) v.hidden = !s.vram_warning;
  set("vramBanner", s.vram_warning
    ? "Heads up: KSP with 4K textures already uses about 13 of your 16 GB of video memory. A local AI model may make the game stutter or crash. Prefer the cloud default, or a tiny 1.5\u20133B model."
    : "");
  set("spendText", s.local ? `${s.label}: no cost` : `${s.label} \u00B7 ${s.model} \u00B7 spent ${money(s.spent_usd)} of ${money(s.cap_usd)} (${money(s.remaining_usd)} left)`);
  set("keyState", s.local ? "(not needed for a local model)" : s.has_key ? "key saved \u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022" : "no key saved for this provider");
}

function renderPrices() {
  if (!llm) return;
  const rows = Object.entries(llm.price_table).sort((a, b) => a[0].localeCompare(b[0]));
  const t = $("priceTable"); t.textContent = "";
  const head = t.insertRow(); ["model", "input", "output"].forEach((h) => { const th = document.createElement("th"); th.textContent = h; head.appendChild(th); });
  for (const [name, [pin, pout]] of rows) {
    const tr = t.insertRow(); tr.className = "pick" + (name === $("llmModel").value.trim() ? " current" : "");
    const edited = name in llm.price_overrides;
    [name + (edited ? "  (edited)" : ""), pin.toFixed(2), pout.toFixed(2)].forEach((txt, i) => {
      const td = tr.insertCell(); td.textContent = txt; if (edited && i === 0) td.className = "edited";
    });
    tr.onclick = () => { $("priceModel").value = name; $("priceIn").value = pin; $("priceOut").value = pout; };
  }
  $("priceDisclaimer").textContent = `${llm.disclaimer} Defaults checked ${llm.prices_checked_on}. Click a row to edit it. A model that is not in this list is never called until you add its price.`;
  $("priceSources").textContent = "Price pages: " + llm.price_sources.map(([n, u]) => `${n} ${u}`).join(" | ");
}

function renderLlm() {
  if (!llm) return;
  $("llmProvider").innerHTML = llm.providers.map((p) => `<option value="${p.id}">${p.label}</option>`).join("");
  $("llmProvider").value = llm.provider;
  $("llmModel").value = llm.model;
  $("llmBase").value = llm.base_url || "";
  $("llmCap").value = llm.spend_cap_usd;
  $("llmWait").value = llm.timeout_s;
  $("chatterToggle").checked = !!llm.chatter;
  $("llmThink").value = llm.reasoning_effort || "";
  $("llmKey").value = "";
  $("persona").innerHTML = llm.personas.map((p) => `<option value="${p.id}">${p.label}</option>`).join("");
  $("persona").value = llm.persona;
  syncProviderRows();
  renderPrices();
  applyLlmStatus(llm.status);
}

function syncProviderRows() {
  const id = $("llmProvider").value;
  const p = llm.providers.find((x) => x.id === id) || {};
  $("llmBaseRow").style.display = id === "custom" ? "" : "none";
  $("llmKeyRow").style.display = p.local ? "none" : "";
  $("llmThinkRow").style.display = id === "xai" ? "" : "none";
  const opts = new Set([...(p.models || []), ...llmFetchedModels]);
  $("llmModels").innerHTML = [...opts].map((m) => `<option value="${m}">`).join("");
  $("llmModel").placeholder = p.local ? "the model loaded in the app" : "model name";
}

async function apiLlm(path, body, method) {
  const res = await fetch(path, method === "GET" ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const data = await res.json();
  if (!res.ok) { $("llmMsg").textContent = data.error || "Something went wrong."; return null; }
  return data;
}
async function loadLlm() { llm = await apiLlm("/api/llm", null, "GET"); renderLlm(); }

$("llmProvider").onchange = () => {
  const p = llm.providers.find((x) => x.id === $("llmProvider").value);
  llmFetchedModels = [];
  $("llmModel").value = p.model || "";
  syncProviderRows();
  $("llmMsg").textContent = "Press Save AI settings to use this provider.";
};
$("llmModel").addEventListener("input", renderPrices);
$("btnLlmSave").onclick = async () => {
  const body = { provider: $("llmProvider").value, model: $("llmModel").value, spend_cap_usd: Number($("llmCap").value),
                 timeout_s: Number($("llmWait").value) || 6 };
  if ($("llmProvider").value === "xai") body.reasoning_effort = $("llmThink").value;
  if ($("llmProvider").value === "custom") body.base_url = $("llmBase").value;
  if ($("llmKey").value.trim()) body.api_key = $("llmKey").value;
  const data = await apiLlm("/api/llm", body);
  if (data) { llm = data; renderLlm(); $("llmMsg").textContent = "Saved."; }
};
$("btnKeyClear").onclick = async () => {
  const data = await apiLlm("/api/llm", { provider: $("llmProvider").value, clear_api_key: true });
  if (data) { llm = data; renderLlm(); $("llmMsg").textContent = "Key removed."; }
};
$("btnSpendReset").onclick = async () => {
  if (!confirm("Reset the spent total back to $0? Do this only if you have started a new budget.")) return;
  const data = await apiLlm("/api/llm/reset_spend", {});
  if (data) { llm = data; renderLlm(); $("llmMsg").textContent = "Spend total reset."; }
};
$("btnModels").onclick = async () => {
  $("llmMsg").textContent = "Asking the provider for its model list... (save your key first)";
  const data = await apiLlm("/api/llm/models", null, "GET");
  if (data) { llmFetchedModels = data.models; syncProviderRows(); $("llmMsg").textContent = `Found ${data.models.length} models. Click the Model box to pick one.`; }
};
$("chatterToggle").onchange = async (e) => {
  const data = await apiLlm("/api/llm", { chatter: e.target.checked });
  if (data) { llm = data; applyLlmStatus(llm.status); }
};
$("persona").onchange = async () => {
  const data = await apiLlm("/api/llm", { persona: $("persona").value });
  if (data) { llm = data; applyLlmStatus(llm.status); }
};
$("btnPriceSave").onclick = async () => {
  const name = $("priceModel").value.trim();
  if (!name || $("priceIn").value === "" || $("priceOut").value === "") { $("llmMsg").textContent = "Enter a model name and both prices."; return; }
  const overrides = Object.assign({}, llm.price_overrides, { [name]: [Number($("priceIn").value), Number($("priceOut").value)] });
  const data = await apiLlm("/api/llm", { price_overrides: overrides });
  if (data) { llm = data; renderPrices(); applyLlmStatus(llm.status); $("llmMsg").textContent = `Price saved for ${name}.`; }
};

// ---------------------------------------------------------------- mission notes
async function loadNotes() {
  try { $("notesBox").value = (await (await fetch("/api/notes")).json()).notes || ""; } catch (e) { /* later */ }
}
async function saveNotes(text) {
  const res = await fetch("/api/notes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ notes: text }) });
  const data = await res.json();
  if (!res.ok) { set("notesMsg", data.error || "Could not save the notes."); return; }
  $("notesBox").value = data.notes;
  set("notesMsg", data.notes ? "Saved. Mission control will use it sparingly." : "Notes cleared.");
}
$("btnNotesSave").onclick = () => saveNotes($("notesBox").value);
$("btnNotesClear").onclick = () => saveNotes("");

// ---------------------------------------------------------------- debrief (Phase 5)
let shownDebrief = null;     // the debrief on the card (live or an old flight)
function statSpan(label, value) {
  const s = document.createElement("span"); s.append(label + " ");
  const b = document.createElement("b"); b.textContent = value; s.appendChild(b); return s;
}
function renderDebrief(d) {
  shownDebrief = d;
  const card = $("debriefCard");
  if (!d) { card.hidden = true; $("debEmpty").hidden = false; return; }
  $("debEmpty").hidden = true; card.hidden = false;
  if (d.status === "pending") {
    set("debVerdict", "Preparing the debrief...");
    $("debVerdict").className = "deb-verdict";
    set("debSub", d.vessel + " \u00B7 " + d.outcome_label);
    set("debText", ""); $("debStats").textContent = ""; $("debMoments").textContent = ""; set("debMeta", "");
    $("btnDebReplay").disabled = true;
    return;
  }
  const p = d.packet, n = p.numbers, deb = d.debrief;
  $("btnDebReplay").disabled = false;
  const bad = ["crashed", "vessel_lost", "crew_lost"].includes(p.outcome) || p.crew_status === "lost";
  $("debVerdict").className = "deb-verdict " + (bad ? "bad" : (["orbit", "landed", "splashed"].includes(p.outcome) ? "good" : ""));
  set("debVerdict", deb.verdict);
  const crew = p.crew.length ? " \u00B7 crew: " + p.crew.map((c) => c.name).join(", ") : " \u00B7 unmanned";
  set("debSub", p.vessel + " \u00B7 " + p.outcome_label + " at " + p.body + crew);
  set("debText", deb.text);
  const st = $("debStats"); st.textContent = "";
  const mins = Math.floor(n.flight_time_s / 60), secs = n.flight_time_s % 60;
  st.append(statSpan("TIME", mins + "m " + String(secs).padStart(2, "0") + "s"),
            statSpan("MAX ALT", n.max_altitude_km + " km"),
            statSpan("MAX SPEED", n.max_speed_ms + " m/s"),
            statSpan("MAX G", n.max_g));
  if (n.max_q_kpa != null) st.append(statSpan("MAX Q", n.max_q_kpa + " kPa"));
  if (n.orbit_apoapsis_km != null) st.append(statSpan("ORBIT", n.orbit_apoapsis_km + " x " + n.orbit_periapsis_km + " km"));
  else if (n.max_apoapsis_km != null) st.append(statSpan("APOAPSIS", n.max_apoapsis_km + " km"));
  if (n.fuel_pct != null) st.append(statSpan("FUEL LEFT", n.fuel_pct + "%"));
  if (n.delta_v_ms != null) st.append(statSpan("DELTA-V LEFT", n.delta_v_ms + " m/s"));
  $("debMoments").textContent = p.moments.map((m) => fmtMet(m.t_s) + " " + m.caption).join("   |   ");
  const src = deb.source === "ai" ? "Written by " + deb.model + (deb.cost_usd > 0 ? " \u00B7 $" + deb.cost_usd.toFixed(5) : " \u00B7 free") : "Plain debrief" + (deb.note ? " \u00B7 " + deb.note : "");
  set("debMeta", "About " + d.seconds + " s spoken \u00B7 " + src + (d.id ? " \u00B7 saved as missions/" + d.id : ""));
}
async function loadPast() {
  try {
    const data = await (await fetch("/api/debriefs")).json();
    const box = $("pastFlights"); box.textContent = "";
    if (!data.flights.length) { const s = document.createElement("span"); s.className = "hint"; s.textContent = "No saved flights yet."; box.appendChild(s); return; }
    for (const f of data.flights) {
      const b = document.createElement("button"); b.className = "past-row"; b.type = "button";
      for (const [cls, txt] of [["when", f.saved_at], ["ves", f.vessel], ["ver", f.verdict + " (" + f.outcome_label + ")"]]) {
        const s = document.createElement("span"); s.className = cls; s.textContent = txt; b.appendChild(s);
      }
      b.onclick = async () => {
        const res = await fetch("/api/debriefs/" + encodeURIComponent(f.id));
        const d = await res.json();
        if (!res.ok) { set("debMsg", d.error || "Could not open that flight."); return; }
        set("debMsg", ""); renderDebrief(d);
        $("debriefCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
      };
      box.appendChild(b);
    }
  } catch (e) { /* the server will answer next time */ }
}
$("btnEndFlight").onclick = async () => {
  const res = await fetch("/api/debrief/end", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
  const data = await res.json();
  set("endMsg", res.ok ? "Ending the flight..." : data.error);
  if (res.ok) setTimeout(() => set("endMsg", ""), 3000);
};
$("btnDebReplay").onclick = async () => {
  const body = shownDebrief && shownDebrief.id ? { id: shownDebrief.id } : {};
  const res = await fetch("/api/debrief/replay", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  set("debMsg", res.ok ? "" : (await res.json()).error);
};
$("btnDebClose").onclick = () => renderDebrief(null);

// ---------------------------------------------------------------- websocket
let wsWasOpen = false;
function connectWs() {
  const ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => {
    // The server was restarted while this page stayed open: pick up its settings again.
    if (wsWasOpen) { loadSettings(); loadLlm(); loadVoice(); loadPast(); }
    wsWasOpen = true;
  };
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    status = msg.status; tel = msg.telemetry;
    updateLog(msg);
    if ("debrief" in msg) {
      renderDebrief(msg.debrief);
      if (msg.debrief && msg.debrief.status === "ready") loadPast();
    }
    applyLlmStatus(msg.llm);
    applyVoiceStatus(msg.voice);
    updateBrief(msg.context);
    if (voice && msg.voice) voice.muted = msg.voice.muted;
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
loadSettings().then(() => { loadLlm(); loadVoice(); loadPast(); loadNotes(); connectWs(); frame(); });
