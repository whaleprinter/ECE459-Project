"use strict";
// The console screen: named actions only. The server refuses anything else from it.
let st = null, shown = "", lost = false, confirmUntil = 0, firstPage = 0;
// The display on the machine has no touch or mouse: it shows, it never controls.
const VIEW_ONLY = CLIENT === "display";
if (VIEW_ONLY) document.body.classList.add("view-only");
// Starting page 0: the camera reads it.
const stepPage = d => () => { firstPage = Math.max(0, firstPage + d); render(true); };

function act(fn) { fn().catch(e => { $("sub").textContent = e.message; }).then(poll); }
const post = (path, body) => () => act(() => api(path, body || {}));

function actions() {
  const s = st.session, f = st.safety, a = [];
  const add = (label, go, primary, off) => a.push({ label, go, primary, off });
  if (f.latched) {
    const armed = Date.now() < confirmUntil;
    add(armed ? "Press again to release" : "Release stop", () => {
      if (Date.now() < confirmUntil) { confirmUntil = 0; post("/api/release")(); }
      else { confirmUntil = Date.now() + 4000; render(true); setTimeout(() => render(true), 4100); }
    }, true);
  } else if (s.attention) {
    s.attention.actions.forEach((x, i) => add(x.label, post("/api/session/answer", { action: x.id }), i === 0, f.doubt));
  } else if (s.state === "running" || s.state === "pausing") {
    add(s.state === "pausing" ? "Pausing" : "Pause", post("/api/session/pause"), true, s.state === "pausing");
    add("Next page", post("/api/session/next"), false, !canNext(st));
    add("Finish", post("/api/session/finish"), false, s.busy);
  } else if (s.state === "paused") {
    add("Resume", post("/api/session/resume"), true, f.doubt || s.busy);
    add("Finish", post("/api/session/finish"), false, s.busy);
  } else {
    add("−10", stepPage(-10)); add("−1", stepPage(-1)); add("+1", stepPage(1)); add("+10", stepPage(10));
    add("Start", post("/api/session/start", { first: firstPage || null }), true, f.doubt || s.state === "starting");
  }
  return a;
}

function render(force) {
  if (!st) return;
  const s = st.session, f = st.safety, off = !f.console_on;
  const w = lost && VIEW_ONLY ? ["Waiting for the page turner.", "Start it on the Jetson with start.sh."]
    : lost ? ["Lost contact with the main program.", "This screen cannot stop the arm until it comes back. Keep clear."]
    : off ? ["The console is off.", "Turned off from the main screen. The stop still works."] : words(st);
  $("head").textContent = w[0];
  $("sub").textContent = w[1];
  const ready = !VIEW_ONLY && (s.state === "finished" || s.state === "idle");
  if (VIEW_ONLY && !lost && !off && !f.latched && !s.attention && s.state === "idle") {
    $("head").textContent = "Ready for a session.";
    $("sub").textContent = "Start one from the main screen.";
  }
  const numbers = !off && !lost && !f.latched && !s.attention;
  $("numbers").hidden = !numbers;
  $("gap").hidden = numbers;
  $("pagesLabel").textContent = ready ? "Starting page" : "Pages";
  $("spread").textContent = ready ? (firstPage || "Camera") : spreadText(s);
  $("count").textContent = countText(s);
  $("bar").style.width = countPct(s) + "%";

  const dead = lost || (f.link === "lost" && s.mode === "arm");
  const stop = $("stop");
  if (VIEW_ONLY) {   // a status block, not a button nobody can press
    stop.disabled = true; stop.tabIndex = -1;
    stop.className = "stop indicator" + (f.latched ? " latched" : "");
    $("stop1").textContent = f.latched ? "Stopped" : "Stop from";
    $("stop2").textContent = f.latched ? "" : "the main screen";
  } else {
    stop.disabled = lost;
    stop.className = "stop" + (f.latched ? " latched" : "");
    $("stop1").textContent = lost ? "No link" : f.latched ? "Stopped" : "Emergency";
    $("stop2").textContent = lost || f.latched ? "" : "stop";
  }

  $("arm").textContent = dead ? "Unknown" : f.latched ? "Stopped" : s.phase === "turning" ? "Turning" : s.mode === "hand" ? "By hand" : "Parked";
  $("cam").textContent = !st.camera_ok ? "Not answering" : s.phase === "capturing" || s.phase === "reading" ? "Capturing" : "Ready";
  $("link").textContent = lost || f.link === "lost" ? "Lost" : f.link === "stale" ? "Slow" : "Good";

  // Rebuilt only when it changes, so a press is never lost to a redraw
  if (VIEW_ONLY) return renderSteps(s, numbers && !off && !lost);
  const list = off || lost ? [] : actions();
  const key = list.map(a => a.label + a.off).join("|") + firstPage;
  if (key !== shown || force) {
    shown = key;
    const box = $("actions"); box.textContent = "";
    for (const a of list) {
      const b = document.createElement("button");
      b.className = "btn" + (a.primary ? " primary" : ""); b.textContent = a.label; b.disabled = !!a.off; b.onclick = a.go;
      box.appendChild(b);
    }
  }
}

// Where the buttons would be, the display shows where the cycle is.
const PHASES = [["waiting", "Waiting"], ["turning", "Turning"], ["settling", "Settling"], ["capturing", "Capturing"], ["reading", "Reading"]];
function renderSteps(s, show) {
  const box = $("actions");
  if (!box.children.length) PHASES.forEach(p => { const e = document.createElement("span"); e.className = "step"; e.dataset.p = p[0]; e.textContent = p[1]; box.appendChild(e); });
  box.style.visibility = show ? "visible" : "hidden";
  const active = s.state === "running" || s.state === "pausing";
  [...box.children].forEach(e => e.classList.toggle("on", active && s.phase === e.dataset.p));
}

async function poll() {
  try { st = await api("/api/state?client=" + CLIENT); lost = false; reloadIfNewWeb(st); }
  catch (e) { lost = true; }
  render(false);
}

if (!VIEW_ONLY) $("stop").onclick = () => act(() => api("/api/stop", {}));
loadTheme();
poll();
setInterval(poll, 400);
