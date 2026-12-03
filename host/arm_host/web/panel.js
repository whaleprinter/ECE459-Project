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
  fill(box, rows.map((r, i) => {
    const li = el("li", i === cursor ? "on" : "");
    li.appendChild(el("span", "panel-row-label", r.label));
    if (r.text !== undefined) li.appendChild(el("span", "panel-row-value", r.text));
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
    : "Open the book first. Left and right change a value; holding them moves page numbers by 10.";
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

function renderArm() {
  const m = st.mega, x = (m && m.status) || {}, t = st.turn || {};
  const homed = { "theta,r": "θ and r", theta: "θ only", r: "r only", none: "Not homed" }[x.homed] || "—";
  $("armHead").textContent = !st.connected ? "The arm is not connected." : x.homed === "theta,r" ? "The arm is ready." : "The arm needs setting up.";
  const rows = [
    ["Link", st.safety.link === "good" ? "Good" : st.safety.link === "stale" ? "Slow" : "Lost"],
    ["State", x.state || "—"], ["Homed", homed],
    ["Position", typeof x.theta === "number" ? `θ ${x.theta.toFixed(1)}°, r ${x.r.toFixed(1)} mm` : "—"],
    ["Motors", x.motors ? (x.motors === "none" ? "Off" : x.motors === "theta,r" ? "On" : x.motors) : "—"],
    ["Pump", x.pump ? (x.pump === "1" || x.pump === "on" ? "On" : "Off") : "—"],
    ["Alarm", x.alarm && x.alarm !== "none" ? x.alarm : "None"],
    ["Turns", st.session.mode === "arm" ? "By the arm" : "By hand"],
  ];
  if (t.problems && t.problems.length) rows.push(["Turn setup", t.problems[0]]);
  const box = $("armKv"); box.textContent = "";
  rows.forEach(([k, v]) => { box.appendChild(el("dt", "", k)); box.appendChild(el("dd", "", v)); });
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
  block.className = "stop indicator" + (f.latched ? " latched" : "");
  $("stop1").textContent = f.latched ? "Stopped" : "STOP";
  $("stop2").textContent = f.latched ? "hold . to release" : "key 0";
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
  if (kp.screen === "arm") renderArm();
  if (kp.screen === "keytest") renderKeytest(kp);
  if (kp.screen === "camera") $("camHead").textContent = s.left === null ? "Camera" : `Camera, pages ${s.left} and ${s.left + 1}`;

  show("hold", !!kp.hold);
  if (kp.hold) { $("holdLabel").textContent = `Keep holding: ${kp.hold.label}`; $("holdBar").style.width = kp.hold.pct + "%"; }
  show("toast", !!kp.toast);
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
  try { st = await api("/api/state?client=display"); lost = false; }
  catch (e) { lost = true; }
  render();
}
loadTheme();
poll();
setInterval(poll, 250);
