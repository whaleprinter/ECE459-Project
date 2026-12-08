"use strict";
// The display on the machine. The number pad drives it through the app
// (keypad_ui.py): this page only draws /api/state, so it holds no state of its
// own and sends nothing. It doesn't count as a screen that's watching.
let st = null, lost = false, camBusy = false, built = "";

function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function keycap(k) { return el("b", "keycap", k); }
function fill(box, nodes) { box.textContent = ""; nodes.forEach(n => box.appendChild(n)); }
function show(id, on) { $(id).hidden = !on; }

// A list with one row picked out, used by the menu, settings and questions
function listRows(box, rows, cursor) {
  const typing = st && st.keypad && st.keypad.entry;
  fill(box, rows.map((r, i) => {
    const li = el("li", i === cursor ? "on" : "");
    li.appendChild(el("span", "panel-row-label", r.label));
    if (typing && r.key === typing.key) {        // number mode: what is typed so far, with a cursor
      li.classList.add("typing");
      li.appendChild(el("span", "panel-row-value", (typing.buf || "") + "▌" + (typing.unit ? " " + typing.unit : "")));
    } else if (r.text !== undefined) li.appendChild(el("span", "panel-row-value", r.text));
    if (r.action) li.classList.add("action");
    return li;
  }));
}

function renderHome(s, kp) {
  const w = words(st);
  $("head").textContent = w[0];
  $("sub").textContent = w[1];
  $("spread").textContent = spreadText(s);
  $("count").textContent = countText(s);
  $("bar").style.width = countPct(s) + "%";
  const steps = $("steps");
  if (!steps.children.length) [["waiting", "Waiting"], ["turning", "Turning"], ["settling", "Settling"], ["capturing", "Capturing"], ["reading", "Reading"]]
    .forEach(p => { const e = el("span", "step", p[1]); e.dataset.p = p[0]; steps.appendChild(e); });
  const active = s.state === "running" || s.state === "pausing";
  [...steps.children].forEach(e => e.classList.toggle("on", active && s.phase === e.dataset.p));
  steps.style.visibility = active ? "visible" : "hidden";
  show("homeCam", kp.camera_home);
}

function renderSetup(s, kp) {
  const live = ["running", "pausing", "paused"].includes(s.state);
  $("setupHead").textContent = live ? "Session settings" : "A new session";
  $("setupSub").textContent = s.state === "paused" ? "Paused. Say how many sheets you turned by hand, then resume."
    : live ? "Changes apply to the running session at once."
    : "Open the book first. On a number, press Enter to type it, then Enter again to save. Starting page 0: the camera reads it.";
  listRows($("setupList"), kp.fields, kp.cursor);
}

function renderTurns(s, kp) {
  $("turnsSub").textContent = s.turns.length ? `Session ${s.name || ""}. Question marks are assumed numbers.` : "No turns yet.";
  fill($("turnsList"), s.turns.map((t, i) => {
    const row = el("div", "list-row" + (t.flag ? " flag" : "") + (i === kp.cursor ? " on" : ""));
    row.appendChild(el("span", "", "Turn " + t.n)); row.appendChild(el("span", "", "pp. " + t.pages)); row.appendChild(el("span", "", t.text));
    return row;
  }));
}

function renderMachine(kp) {
  const x = (st.mega && st.mega.status) || {};
  const homed = { "theta,r": "θ and r homed", theta: "θ homed, r not", r: "r homed, θ not", none: "Not homed" }[x.homed] || "No status";
  $("machHead").textContent = !st.connected ? "The arm is not connected." : x.homed === "theta,r" ? "The arm is ready." : "The arm needs homing.";
  $("machSub").textContent = (typeof x.theta === "number" ? `${homed}. θ ${x.theta.toFixed(1)}°, r ${x.r.toFixed(1)} mm. ` : homed + ". ")
    + (x.state ? `Mega ${x.state}.` : "");
  listRows($("machList"), kp.machine.map(r => ({ label: r.label + (r.key === kp.confirm ? "  (press OK again)" : ""), text: r.text })), kp.cursor);
  [...$("machList").children].forEach((li, i) => li.classList.toggle("armed", kp.machine[i] && kp.machine[i].key === kp.confirm));
}

// Up to 'n' rows around the cursor, for lists longer than the screen
function windowed(rows, cursor, n) {
  const start = Math.max(0, Math.min(cursor - Math.floor(n / 2), rows.length - n));
  return { rows: rows.slice(start, start + n), cursor: cursor - start, more: start + n < rows.length, before: start > 0 };
}

function renderTurnStep(kp) {
  const ts = kp.turnstep || { rows: [], stages: [], running: false };
  const running = ts.running;
  $("tsHead").textContent = running ? (ts.waiting ? "Waiting. Press OK for the next stage." : "Running a stage.") : "Page turn, step by step";
  $("tsSub").textContent = running
    ? (ts.touch ? `Touched the page at θ ${ts.touch[0].toFixed(1)}°, r ${ts.touch[1].toFixed(1)} mm. ` : "") + "STOP (0) stops the arm at once."
    : ts.error ? `Last turn: ${ts.error}. Change a setting below, then start again.`
    : ts.finished ? "Last turn finished. Change a setting below, or start again."
    : "Start a turn that waits before each stage, or change a setting first. Settings save as you change them.";
  const st = $("tsStages");
  st.hidden = !running;
  if (running) fill(st, ts.stages.map(s => el("li", "stage-" + (s.state || "todo"), (s.state === "done" ? "✓ " : s.state === "next" ? "› " : s.state === "now" ? "▸ " : "  ") + s.label)));
  const w = windowed(ts.rows, kp.cursor, running ? 3 : 9);
  listRows($("tsList"), w.rows.map(r => ({ key: r.key, label: r.label + (r.key === kp.confirm ? "  (press OK again)" : ""), text: r.text, action: r.action })), w.cursor);
  [...$("tsList").children].forEach((li, i) => li.classList.toggle("armed", w.rows[i] && w.rows[i].key === kp.confirm));
  if (w.more) $("tsList").appendChild(el("li", "panel-more", "More below: press 2"));
}

function renderSwitches(kp) {
  const sw = kp.switches || { rows: [], live: false, connected: false };
  const passed = sw.rows.filter(r => r.pass).length;
  $("swSub").textContent = !sw.connected ? "The Mega is not connected." : !sw.live ? "This firmware does not report its switch inputs."
    : `Press and release each switch by hand. Nothing moves. ${passed} of ${sw.rows.length} passed.`;
  const box = $("swTable"); box.textContent = "";
  ["Switch", "Port", "Now", "Taps"].forEach(h => box.appendChild(el("span", "head", h)));
  sw.rows.forEach(r => {
    box.appendChild(el("span", "", r.label)); box.appendChild(el("span", "dim", r.port));
    box.appendChild(el("span", r.down ? "down" : "", r.now));
    box.appendChild(el("span", r.pass ? "pass" : "dim", r.pass ? `${r.taps}, passed` : String(r.taps)));
  });
}

function renderDiag(kp) {
  const rows = kp.diag.slice(kp.cursor, kp.cursor + 14);
  const box = $("diagList"); box.textContent = "";
  let sec = kp.cursor > 0 && kp.diag[kp.cursor - 1] ? kp.diag[kp.cursor - 1][0] : "";
  rows.forEach(([s, k, v]) => {
    if (s !== sec) { box.appendChild(el("p", "panel-diag-sec", s)); sec = s; }
    const line = el("p", "panel-diag-row" + (k ? "" : " log"));
    if (k) line.appendChild(el("span", "k", k));
    line.appendChild(el("span", "v", v));
    box.appendChild(line);
  });
  if (kp.cursor + 14 < kp.diag.length) box.appendChild(el("p", "panel-diag-more", "More below: press 2"));
}

function renderKeytest(kp) {
  const k = kp.keytest;
  $("ktLabel").textContent = k ? (k.label || "No job") : "—";
  $("ktKey").textContent = k ? `Linux name ${k.key}` + (k.meaning ? `, does: ${k.meaning}` : "") : "Waiting for a key.";
}

function renderHelp(kp) {
  if (built === "help") return;
  built = "help";
  fill($("keymap"), kp.legend.map(([key, label, what]) => {
    const cell = el("div", "panel-key" + (key === "0" ? " wide" : "") + (key === "+" || key === "Enter" ? " tall" : "") + (key === "NumLock" ? " unused" : ""));
    cell.appendChild(keycap(key)); cell.appendChild(el("span", "panel-key-label", label || "—")); cell.appendChild(el("span", "panel-key-what", what));
    return cell;
  }));
}

function renderSide(s, f) {
  const block = $("stopBlock");
  const typing = st.keypad && st.keypad.entry;
  block.className = "stop indicator" + (f.latched ? " latched" : "") + (typing ? " typing" : "");
  $("stop1").textContent = f.latched ? "Stopped" : typing ? "Typing" : "STOP";
  $("stop2").textContent = f.latched ? "hold . to release" : typing ? "0 is a digit: finish with Enter or *" : "key 0";
  $("arm").textContent = lost || f.link === "lost" ? "Unknown" : f.latched ? "Stopped" : s.phase === "turning" ? "Turning" : s.mode === "hand" ? "By hand" : "Parked";
  $("cam").textContent = !st.camera_ok ? "Not answering" : s.phase === "capturing" || s.phase === "reading" ? "Capturing" : "Ready";
  $("link").textContent = lost || f.link === "lost" ? "Lost" : f.link === "stale" ? "Slow" : "Good";
  $("pad").textContent = st.keypad.connected ? "Connected" : "Not found";
}

function render() {
  if (lost || !st) {
    document.querySelectorAll(".pv").forEach(v => { v.hidden = v.dataset.screen !== "home"; });
    $("head").textContent = "Waiting for the page turner.";
    $("sub").textContent = "Start it on the Jetson with start.sh.";
    fill($("hints"), []);
    return;
  }
  const s = st.session, f = st.safety, kp = st.keypad;
  document.body.dataset.theme = kp.theme;
  const overlay = f.latched ? "ovStop" : f.doubt ? "ovDoubt" : s.attention ? "ovQuestion" : kp.help ? "ovHelp" : null;
  document.querySelectorAll(".pv").forEach(v => {
    v.hidden = overlay ? v.id !== overlay : (v.classList.contains("overlay") || v.dataset.screen !== kp.screen);
  });
  if (!kp.help) built = "";

  if (overlay === "ovStop") $("stopSub").textContent = f.stop_reached === false
    ? "The stop did not reach the Mega, so the arm may still move. Keep clear."
    : "The arm is holding where it stopped, weakly. Check that nothing is caught.";
  if (overlay === "ovDoubt") {
    const x = (st.mega && st.mega.status) || {};
    $("doubtPos").textContent = typeof x.theta === "number" ? `θ ${x.theta.toFixed(1)}°   r ${x.r.toFixed(1)} mm` : "No position";
  }
  if (overlay === "ovQuestion") {
    $("qTitle").textContent = s.attention.title;
    $("qBody").textContent = s.attention.body;
    listRows($("qList"), s.attention.actions.map(a => ({ label: a.label })), kp.answer);
  }
  if (overlay === "ovHelp") renderHelp(kp);

  if (kp.screen === "home") renderHome(s, kp);
  if (kp.screen === "menu") listRows($("menuList"), kp.menu.map(l => ({ label: l })), kp.cursor);
  if (kp.screen === "setup") renderSetup(s, kp);
  if (kp.screen === "display") listRows($("displayList"), kp.fields, kp.cursor);
  if (kp.screen === "turns") renderTurns(s, kp);
  if (kp.screen === "machine") renderMachine(kp);
  if (kp.screen === "switches") renderSwitches(kp);
  if (kp.screen === "turnstep") renderTurnStep(kp);
  if (kp.screen === "diag") renderDiag(kp);
  if (kp.screen === "keytest") renderKeytest(kp);
  if (kp.screen === "camera") $("camHead").textContent = s.left === null ? "Camera" : `Camera, pages ${s.left} and ${s.left + 1}`;

  const e = kp.entry;
  show("entryBar", !!e);
  if (e) $("entryBar").textContent = `Typing ${e.label.toLowerCase()} (${e.low} to ${e.high}). 0 is a digit now: Enter saves, * cancels.`;
  show("busy", !!kp.busy && !e);
  $("busy").textContent = kp.busy ? `${kp.busy}: working. STOP (0) stops it.` : "";
  show("hold", !!kp.hold);
  if (kp.hold) { $("holdLabel").textContent = `Keep holding: ${kp.hold.label}`; $("holdBar").style.width = kp.hold.pct + "%"; }
  show("toast", !!kp.toast && !kp.busy && !e);
  $("toast").textContent = kp.toast;

  renderSide(s, f);
  fill($("hints"), kp.hints.map(([k, label]) => { const h = el("span", "panel-hint"); h.appendChild(keycap(k)); h.appendChild(el("span", "", label)); return h; }));
  feedCamera();
}

// The live picture, only while one is showing; never during a capture
function feedCamera() {
  if (camBusy || !st) return;
  const kp = st.keypad, s = st.session;
  const img = kp.screen === "camera" && !st.safety.latched ? $("camImg") : kp.screen === "home" && kp.camera_home ? $("homeCam") : null;
  if (!img || s.phase === "capturing" || s.phase === "reading") return;
  camBusy = true;
  const done = () => { setTimeout(() => { camBusy = false; feedCamera(); }, 800); };
  img.onload = done; img.onerror = done;
  img.src = "/cam/raw.jpg?" + Date.now();
}

async function poll() {
  try { st = await api("/api/state?client=display"); lost = false; reloadIfNewWeb(st); }
  catch (e) { lost = true; }
  render();
}
loadTheme();
poll();
setInterval(poll, 250);
