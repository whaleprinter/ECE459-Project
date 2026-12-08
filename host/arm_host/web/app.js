"use strict";
// The main screen. The arm drawing code is the old arm page's, unchanged.
let cfg = null, view = "polar", tool = "click";
let pts = [];          // the vertices you drew, [theta, r]
let state = null;      // last /api/state
let runPath = null;    // what was sent on the last Run, for progress colors
let screen_ = "run";

function notice(text) { $("note").textContent = text; clearTimeout(notice.t); notice.t = setTimeout(() => { $("note").textContent = ""; }, 8000); }

// ---------- geometry ----------
const rad = d => d * Math.PI / 180, deg = r => r * 180 / Math.PI;
const r0 = () => parseFloat($("r0").value) || 0;
// Seen from above as the reader sees the book: theta 0 (the left switch)
// points left and positive theta sweeps over to the right.
const toXY = ([t, r]) => [-(r0() + r) * Math.cos(rad(t)), (r0() + r) * Math.sin(rad(t))];
function toTR([x, y]) { let t = deg(Math.atan2(y, -x)); if (t < -90) t += 360; return [t, Math.hypot(x, y) - r0()]; }
// 0.01 slack, as on the Mega: homing leaves theta a hair under its minimum (whole steps)
const inside = ([t, r]) => t >= cfg.theta_min - 0.01 && t <= cfg.theta_max + 0.01 && r >= cfg.r_min - 0.01 && r <= cfg.r_max + 0.01;
const round3 = v => Math.round(v * 1000) / 1000;
const feed = () => parseFloat($("feed").value);

// A point is [theta, r] or [theta, r, "j"]. "j" marks a segment drawn with
// the θ-only / r-only tools: the arm moves straight in (θ, r) to it, so only
// one axis turns, and it is never split.
const SPLIT_TOL_MM = 0.2;
// Adds the points that take the arm from a to b along the straight X/Y line:
// the arm moves linearly in (θ, r) between points, which bows away from the
// X/Y line, so halve the segment until the bow is under SPLIT_TOL_MM. Few
// points means few corners for the Mega to slow down for.
function splitXY(a, b, out, depth) {
  const A = toXY(a), B = toXY(b), MX = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2];
  const MJ = toXY([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]);   // where the arm would really be half way
  if (depth < 12 && Math.hypot(MJ[0] - MX[0], MJ[1] - MX[1]) > SPLIT_TOL_MM) {
    const m = toTR(MX);
    splitXY(a, m, out, depth + 1);
    splitXY(m, b, out, depth + 1);
  } else {
    out.push([round3(b[0]), round3(b[1])]);
  }
}
// The points actually sent to the Mega
function sentPath() {
  if (!pts.length) return [];
  const out = [[round3(pts[0][0]), round3(pts[0][1])]];
  for (let i = 1; i < pts.length; i++) {
    if (pts[i][2] === "j" || !$("straight").checked) out.push([round3(pts[i][0]), round3(pts[i][1])]);
    else splitXY(pts[i - 1], pts[i], out, 0);
  }
  return out;
}

// Keeps only the points needed to stay within tol mm of a freehand stroke
// (Ramer-Douglas-Peucker in X/Y)
function simplify(list, tol) {
  if (list.length < 3) return list;
  const xy = list.map(toXY), keep = new Array(list.length).fill(false);
  keep[0] = keep[list.length - 1] = true;
  const stack = [[0, list.length - 1]];
  while (stack.length) {
    const [i, j] = stack.pop(); const [ax, ay] = xy[i], [bx, by] = xy[j];
    const len = Math.hypot(bx - ax, by - ay) || 1e-9;
    let worst = -1, far = 0;
    for (let k = i + 1; k < j; k++) {
      const d = Math.abs((bx - ax) * (ay - xy[k][1]) - (ax - xy[k][0]) * (by - ay)) / len;
      if (d > far) { far = d; worst = k; }
    }
    if (far > tol) { keep[worst] = true; stack.push([i, worst], [worst, j]); }
  }
  return list.filter((_, k) => keep[k]);
}

// ---------- canvas transform ----------
const cv = $("cv"), ctx = cv.getContext("2d");
let W = 0, H = 0, M = null;
function layout() {
  if (!cv.clientWidth) return false;
  const dpr = window.devicePixelRatio || 1;
  W = cv.clientWidth; H = Math.round(Math.min(W * 0.62, window.innerHeight * 0.7));
  cv.style.height = H + "px"; cv.width = W * dpr; cv.height = H * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const pad = 28;
  if (view === "joint") {
    const sx = (W - 2 * pad) / (cfg.theta_max - cfg.theta_min), sy = (H - 2 * pad) / (cfg.r_max - cfg.r_min);
    M = { fwd: ([t, r]) => [pad + (t - cfg.theta_min) * sx, H - pad - (r - cfg.r_min) * sy],
          inv: ([px, py]) => [cfg.theta_min + (px - pad) / sx, cfg.r_min + (H - pad - py) / sy] };
  } else {
    let xs = [], ys = [];
    for (let t = cfg.theta_min; t <= cfg.theta_max + 1e-9; t += (cfg.theta_max - cfg.theta_min) / 60)
      for (const r of [cfg.r_min, cfg.r_max]) { const [x, y] = toXY([t, r]); xs.push(x); ys.push(y); }
    xs.push(0); ys.push(0);   // keep the pivot in view
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const s = Math.min((W - 2 * pad) / (maxX - minX || 1), (H - 2 * pad) / (maxY - minY || 1));
    const ox = (W - (maxX - minX) * s) / 2 - minX * s, oy = (H + (maxY - minY) * s) / 2 + minY * s;
    M = { fwd: p => { const [x, y] = toXY(p); return [ox + x * s, oy - y * s]; },
          inv: ([px, py]) => toTR([(px - ox) / s, (oy - py) / s]), s, ox, oy };
  }
}

// Draws a joint-space-linear move from a to b (what the arm really does)
function traceMove(a, b, first) {
  const n = view === "joint" ? 1 : Math.max(1, Math.ceil(Math.abs(b[0] - a[0]) / 0.5));
  for (let k = first ? 0 : 1; k <= n; k++) {
    const q = M.fwd([a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n]);
    k === 0 ? ctx.moveTo(q[0], q[1]) : ctx.lineTo(q[0], q[1]);
  }
}

function css(name) { return getComputedStyle(document.body).getPropertyValue(name).trim(); }
function armPos() {
  const st = state && state.mega && state.mega.status;
  return st && typeof st.theta === "number" ? [st.theta, st.r] : null;
}
function running() { return !!(state && state.runner && state.runner.running); }
function draw() {
  if (!cfg || layout() === false) return;
  ctx.clearRect(0, 0, W, H);
  // reachable zone
  const c = [[cfg.theta_min, cfg.r_min], [cfg.theta_max, cfg.r_min], [cfg.theta_max, cfg.r_max], [cfg.theta_min, cfg.r_max]];
  ctx.beginPath(); for (let i = 0; i < 4; i++) traceMove(c[i], c[(i + 1) % 4], i === 0); ctx.closePath();
  ctx.fillStyle = css("--background"); ctx.fill(); ctx.strokeStyle = css("--muted"); ctx.lineWidth = 1; ctx.stroke();
  // grid labels
  ctx.fillStyle = css("--muted"); ctx.font = "15px 'Instrument Serif', serif";
  for (let t = cfg.theta_min; t <= cfg.theta_max; t += 30) {
    const q = M.fwd([t, cfg.r_min]); ctx.fillText(t + "°", q[0] + 3, q[1] + 12);
    ctx.beginPath(); traceMove([t, cfg.r_min], [t, cfg.r_max], true); ctx.strokeStyle = css("--muted"); ctx.globalAlpha = .5; ctx.stroke(); ctx.globalAlpha = 1;
  }
  const qr = M.fwd([cfg.theta_min, cfg.r_max]); ctx.fillText(cfg.r_max + " mm", qr[0] + 3, qr[1] - 4);
  if (view === "polar") { const p = [M.ox, M.oy]; ctx.beginPath(); ctx.arc(p[0], p[1], 3, 0, 7); ctx.fill(); ctx.fillText("pivot", p[0] + 6, p[1] - 4); }

  // the path: during a run, the part already queued on the Mega is green
  const path = running() && runPath ? runPath : sentPath();
  const queued = running() && runPath ? state.runner.sent : -1;
  const from = armPos() || [0, 0];
  if (path.length) {
    ctx.lineWidth = 1; ctx.setLineDash([4, 4]); ctx.strokeStyle = css("--muted");
    if (!running()) { ctx.beginPath(); traceMove(from, path[0], true); ctx.stroke(); }
    ctx.setLineDash([]);
    for (let i = 1; i < path.length; i++) {
      ctx.beginPath(); traceMove(path[i - 1], path[i], true);
      ctx.strokeStyle = i < queued ? css("--muted") : css("--accent"); ctx.lineWidth = 2; ctx.stroke();
    }
  }
  // the θ-only / r-only tools: where the next click would go
  if (hover && ["theta", "r", "axis"].includes(tool) && !running()) {
    const ref = snapRef(), q = snapAxis(hover, ref);
    if (ref && inside(q)) {
      ctx.setLineDash([3, 3]); ctx.strokeStyle = css("--accent"); ctx.lineWidth = 1.5;
      ctx.beginPath(); traceMove(ref, q, true); ctx.stroke(); ctx.setLineDash([]);
      const c = M.fwd(q); ctx.beginPath(); ctx.arc(c[0], c[1], 4, 0, 7); ctx.stroke();
    }
  }
  // vertices
  pts.forEach((p, i) => { const q = M.fwd(p); ctx.beginPath(); ctx.arc(q[0], q[1], i === 0 ? 4.5 : 3, 0, 7);
    ctx.fillStyle = i === 0 ? css("--muted") : css("--accent"); ctx.fill(); });
  // where the arm is right now (from the Mega's status)
  const arm = armPos();
  if (arm) {
    const q = M.fwd(arm); ctx.beginPath(); ctx.arc(q[0], q[1], 7, 0, 7);
    ctx.strokeStyle = css("--text"); ctx.lineWidth = 2.5; ctx.stroke();
    ctx.beginPath(); ctx.arc(q[0], q[1], 2, 0, 7); ctx.fillStyle = css("--text"); ctx.fill();
  }
  const sent = sentPath();
  let secs = 0, prev = from;
  for (const p of sent) { secs += Math.max(Math.abs(p[0] - prev[0]) / cfg.theta_speed, Math.abs(p[1] - prev[1]) / cfg.r_speed); prev = p; }
  $("summary").textContent = sent.length ? `${sent.length} moves, at least ${(secs * 100 / feed()).toFixed(0)} s at ${feed()}%` : "";
}

// ---------- editing ----------
function setPts(list) {
  pts = list;
  $("pts").value = pts.map(p => `${round3(p[0])},${round3(p[1])}` + (p[2] === "j" ? " j" : "")).join("\n");
  draw();
}
function eventTR(e) { const b = cv.getBoundingClientRect(); return M.inv([e.clientX - b.left, e.clientY - b.top]); }

// θ-only / r-only: the next point keeps one coordinate of the last point (or
// of the arm, for the first point)
let hover = null;
function snapRef() { return pts.length ? pts[pts.length - 1] : armPos(); }
function snapAxis(p, ref) {
  if (!ref) return p;
  const a = [p[0], ref[1]], b = [ref[0], p[1]];   // θ only (same r), r only (same θ)
  if (tool === "theta") return a;
  if (tool === "r") return b;
  const q = M.fwd(p), qa = M.fwd(a), qb = M.fwd(b);
  return Math.hypot(qa[0] - q[0], qa[1] - q[1]) <= Math.hypot(qb[0] - q[0], qb[1] - q[1]) ? a : b;
}

let drawing = false, strokeStart = 0;
cv.addEventListener("pointerdown", e => {
  if (running()) return;
  let p = eventTR(e);
  if (["theta", "r", "axis"].includes(tool)) {
    p = snapAxis(p, snapRef());
    if (!inside(p)) return;
    setPts(pts.concat([[round3(p[0]), round3(p[1]), "j"]]));
    return;
  }
  if (!inside(p)) return;
  if (tool === "free") { drawing = true; strokeStart = pts.length; cv.setPointerCapture(e.pointerId); }
  setPts(pts.concat([p.map(round3)]));
});
cv.addEventListener("pointermove", e => {
  const p = eventTR(e);
  hover = p;
  const shown = ["theta", "r", "axis"].includes(tool) ? snapAxis(p, snapRef()) : p;
  $("coords").textContent = `θ ${shown[0].toFixed(2)}°  r ${shown[1].toFixed(2)} mm` + (inside(shown) ? "" : "  (out of reach)");
  if (!drawing) { if (["theta", "r", "axis"].includes(tool)) draw(); return; }
  if (!inside(p)) return;
  const last = toXY(pts[pts.length - 1]), now = toXY(p);
  if (Math.hypot(now[0] - last[0], now[1] - last[1]) >= 0.5) setPts(pts.concat([p.map(round3)]));
});
cv.addEventListener("pointerup", () => {
  if (drawing) setPts(pts.slice(0, strokeStart).concat(simplify(pts.slice(strokeStart), 0.3)));   // fewer points, fewer corners
  drawing = false;
});
cv.addEventListener("pointerleave", () => { hover = null; draw(); });

function shape(kind) {
  const size = parseFloat($("size").value) || 10;
  const mid = toXY([(cfg.theta_min + cfg.theta_max) / 2, (cfg.r_min + cfg.r_max) / 2]);
  const h = size / 2, xy = [];
  if (kind === "square") xy.push([-h, -h], [h, -h], [h, h], [-h, h], [-h, -h]);
  if (kind === "circle") for (let k = 0; k <= 72; k++) xy.push([h * Math.cos(k / 72 * 2 * Math.PI), h * Math.sin(k / 72 * 2 * Math.PI)]);
  if (kind === "zigzag") for (let k = 0; k <= 8; k++) xy.push([-h + k * size / 8, k % 2 ? h : -h]);
  if (kind === "spiral") for (let k = 0; k <= 160; k++) { const a = k / 160 * 6 * Math.PI, rr = h * k / 160; xy.push([rr * Math.cos(a), rr * Math.sin(a)]); }
  // shapes are drawn upright at the middle of the reachable zone
  const list = xy.map(([x, y]) => toTR([mid[0] + x, mid[1] + y]).map(round3));
  const bad = list.filter(p => !inside(p)).length;
  if (bad) { notice(`${kind} of ${size} mm does not fit (${bad} points out of reach); try a smaller size`); return; }
  setPts(list);
}

// ---------- moving between views ----------
function go(name) {
  screen_ = ["run", "arm", "turn", "camera", "results", "system"].includes(name) ? name : "run";
  document.querySelectorAll("[data-view]").forEach(v => { v.hidden = v.dataset.view !== screen_; });
  document.querySelectorAll("[data-go]").forEach(b => b.classList.toggle("on", b.dataset.go === screen_));
  if (location.hash.slice(1) !== screen_) history.replaceState(null, "", "#" + screen_);
  if (screen_ === "results") loadResults();
  if (screen_ === "arm") draw();
  if (screen_ === "turn") drawTurn();
  feedLive();
}
document.querySelectorAll("[data-go]").forEach(b => { b.onclick = () => go(b.dataset.go); });
window.addEventListener("hashchange", () => go(location.hash.slice(1)));

// ---------- arm buttons ----------
function pick(attr, set) {
  const all = document.querySelectorAll(`[data-${attr}]`);
  all.forEach(b => { b.onclick = () => { set(b.dataset[attr]); all.forEach(x => x.classList.toggle("on", x === b)); draw(); }; });
}
pick("plot", v => { view = v; });
pick("tool", v => { tool = v; });
document.querySelectorAll("[data-shape]").forEach(b => { b.onclick = () => shape(b.dataset.shape); });
$("undo").onclick = () => setPts(pts.slice(0, -1));
$("clear").onclick = () => setPts([]);
$("straight").onchange = draw;
$("r0").oninput = draw;
$("feed").oninput = () => { $("feedVal").textContent = feed() + "%"; draw(); };
$("apply").onclick = () => {
  const list = [];
  for (const [i, raw] of $("pts").value.split("\n").entries()) {
    let line = raw.split("#")[0].trim(); if (!line) continue;
    const joint = /\s+j$/i.test(line);
    if (joint) line = line.replace(/\s+j$/i, "");
    const nums = line.split(/[,\s]+/).map(Number);
    if (nums.length !== 2 || nums.some(isNaN)) return notice(`Line ${i + 1}: expected "theta,r" or "theta,r j"`);
    if (!inside(nums)) return notice(`Line ${i + 1} is out of reach`);
    list.push(joint ? nums.concat(["j"]) : nums);
  }
  setPts(list);
};
$("save").onclick = () => {
  const text = "# theta_deg,r_mm\n" + sentPath().map(p => p.join(",")).join("\n") + "\n";
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = "toolpath.csv"; a.click();
};
async function act(fn) { try { await fn(); } catch (e) { notice(e.message); } poll(); }
$("run").onclick = () => act(async () => { const path = sentPath(); await api("/api/run", { points: path, feed: feed() }); runPath = path; });
// t or r null: that axis stays where it is (and need not be homed)
function goTo(t, r) { return act(() => api("/api/goto", { theta: t, r, feed: feed() })); }
document.querySelectorAll("[data-jog]").forEach(b => { b.onclick = () => {
  const [axis, d] = b.dataset.jog.split(","), p = armPos();
  if (!p) return notice("No position from the Mega yet");
  goTo(axis === "T" ? p[0] + +d : null, axis === "R" ? p[1] + +d : null);   // one axis only
}; });
$("goto").onclick = () => {
  const t = $("gTOn").checked ? parseFloat($("gT").value) : null, r = $("gROn").checked ? parseFloat($("gR").value) : null;
  if (t === null && r === null) return notice("Tick θ, r or both to move");
  if ((t !== null && !isFinite(t)) || (r !== null && !isFinite(r))) return notice("Type a number for each ticked axis");
  goTo(t, r);
};
$("home").onclick = () => goTo(cfg.theta_min, cfg.r_min);
$("clearAlarm").onclick = () => act(() => api("/api/command", { line: "CLEAR" }));
function home(axes) { notice("Homing. The emergency stop aborts it."); return act(() => api("/api/home", { axes })); }
$("homeAll").onclick = () => home("all");
$("homeT").onclick = () => home("T");
$("homeR").onclick = () => home("R");
$("measure").onclick = () => { notice("Sweeping θ right to its switch. The emergency stop aborts it."); act(async () => { await api("/api/measure", {}); tmaxEdited = false; }); };
let tmaxEdited = false, ovEdited = false;
const tuneInputs = [...document.querySelectorAll("[data-tune]")];
tuneInputs.forEach(i => { i.oninput = () => { i.dataset.edited = "1"; }; });
$("tuneSave").onclick = () => {
  const values = {};
  for (const i of tuneInputs) if (i.dataset.edited) {
    const v = parseFloat(i.value);
    if (!(v > 0)) return notice(i.dataset.tune.replace("_", " ") + " must be above 0");
    values[i.dataset.tune] = v;
  }
  if (!Object.keys(values).length) return notice("Change a tuning value first");
  act(async () => { try { await api("/api/tune", { values }); notice("Tuning saved"); } finally { tuneInputs.forEach(i => delete i.dataset.edited); } });
};
$("tuneReset").onclick = () => act(async () => { await api("/api/tune", {}); tuneInputs.forEach(i => delete i.dataset.edited); notice("Tuning back to the code's values"); });
$("ovT").oninput = $("ovR").oninput = () => { ovEdited = true; };
twoPress($("setHomed"), "Press again: skip homing", () => {
  const t = $("ovTOn").checked ? parseFloat($("ovT").value) : null, r = $("ovROn").checked ? parseFloat($("ovR").value) : null;
  if (t === null && r === null) return notice("Tick θ, r or both to set as homed");
  if ((t !== null && !isFinite(t)) || (r !== null && !isFinite(r))) return notice("Type where each ticked axis is now first");
  const what = [t !== null ? `θ ${t}°` : "", r !== null ? `r ${r} mm` : ""].filter(Boolean).join(", ");
  act(async () => { await api("/api/set_homed", { theta: t, r }); ovEdited = false; notice(`Set as homed at ${what}`); });
});
const switchesOff = () => cfg && cfg.switches === "off";
// Motors: each button turns its driver on with one press, off with two
// (the second within 4 s).
let motorsNow = null;   // "theta,r", "theta", "r", "none", or null when the firmware doesn't say
const motorIsOn = a => !!motorsNow && motorsNow.split(",").includes(a);
[["motT", "T", "theta", "θ"], ["motR", "R", "r", "r"], ["motAll", "all", null, "Both"]].forEach(([id, axis, name, label]) => {
  const on = () => name ? motorIsOn(name) : motorsNow !== "none";   // Both: off is offered while any is on
  const b = $(id);
  let timer = null;
  const disarm = () => { clearTimeout(timer); delete b.dataset.armed; };
  b.addEventListener("click", () => {
    if (!on()) return act(() => api("/api/motors", { axis, on: true }));
    if (!b.dataset.armed) {   // off takes two presses
      b.dataset.armed = "1"; b.textContent = axis === "R" ? "Press again: r off" : "Press again: the arm can drop";
      timer = setTimeout(disarm, 4000);
      return;
    }
    disarm();
    act(async () => { await api("/api/motors", { axis, on: false }); notice(`${label} motor${name ? "" : "s"} off. Home again after turning on.`); });
  });
  b.dataset.label = label; b.dataset.axisName = name || "";
});
function renderMotors(st, connected) {
  motorsNow = connected && typeof st.motors === "string" ? st.motors : null;
  for (const id of ["motT", "motR", "motAll"]) {
    const b = $(id);
    if (b.dataset.armed) continue;
    const on = b.dataset.axisName ? motorIsOn(b.dataset.axisName) : motorsNow !== "none";
    b.textContent = `${b.dataset.label} ${on ? "off" : "on"}`;
  }
  $("motInfo").textContent = !connected ? "" : motorsNow === null ? "This firmware cannot turn its motors off."
    : `On now: ${{ "theta,r": "θ and r", theta: "θ only", r: "r only", none: "neither" }[motorsNow] || motorsNow}`;
  const stall = state.stall || {};
  if (document.activeElement !== $("stallOn")) $("stallOn").checked = !!stall.on;
  $("stallInfo").textContent = stall.recovering ? "Restarting after a θ stall…"
    : [stall.note, stall.count ? `Restarts so far: ${stall.count}.` : ""].filter(Boolean).join(" ");
}
// Switch test: one row per switch input the Mega reports. The pin comes from
// the Mega's config line; the connector is the shield's label for that port.
const SWITCHES = [["theta_min", "θ min", "J202"], ["theta_max", "θ max", "J203"], ["r_min", "r min", "J302"], ["touch", "Touch (boom)", "J303"]];
$("swReset").onclick = () => act(() => api("/api/switch_test/reset", {}));
let shownSw = "";
function renderSwitchTest(st, connected, m) {
  const seen = (m && m.switch_test) || {};
  const live = !connected || typeof st.inputs !== "string" ? null : st.inputs.split(",");
  const rows = SWITCHES.map(([key, label, conn]) => {
    const pin = cfg ? cfg["pin_" + key] : undefined;
    const c = seen[key] || { presses: 0, releases: 0 };
    const fitted = pin === undefined || pin >= 0;
    return { label, port: pin === undefined ? conn : fitted ? `${conn}, D${pin}` : "Not fitted",
      now: !fitted || !live ? "—" : live.includes(key) ? "Pressed" : "Released", down: !!live && live.includes(key),
      taps: c.presses, pass: c.presses > 0 && c.releases > 0 };
  });
  const key = JSON.stringify(rows);
  if (key === shownSw) return;
  shownSw = key;
  const box = $("swTest"); box.textContent = "";
  ["Switch", "Port", "Now", "Taps"].forEach(h => box.appendChild(el("span", "head", h)));
  rows.forEach(r => {
    box.appendChild(el("span", "", r.label)); box.appendChild(el("span", "dim", r.port));
    box.appendChild(el("span", r.down ? "down" : "", r.now));
    box.appendChild(el("span", r.pass ? "" : "dim", r.pass ? `${r.taps}, passed` : String(r.taps)));
  });
  const passed = rows.filter(r => r.pass).length;
  $("swSummary").textContent = !connected ? "Not connected." : !live ? "This firmware does not report its switch inputs." : `${passed} of ${rows.length} passed`;
}
$("switches").addEventListener("click", () => { if (switchesOff()) act(() => api("/api/switches", { on: true })); });
twoPress($("switches"), "Press again: switches off", () => {
  if (!switchesOff()) act(async () => { await api("/api/switches", { on: false }); notice("Limit switches off until the Mega resets"); });
});
$("tmax").oninput = () => { tmaxEdited = true; };
$("setTmax").onclick = () => {
  const v = parseFloat($("tmax").value);
  if (!isFinite(v)) return notice("Type a θ maximum first");
  act(async () => { await api("/api/theta_max", { theta_max: v }); tmaxEdited = false; });
};
$("resetTmax").onclick = () => act(async () => { await api("/api/theta_max", {}); tmaxEdited = false; });
$("send").onclick = () => { const v = $("cmd").value.trim(); if (v) act(() => api("/api/command", { line: v })); };
$("cmd").onkeydown = e => { if (e.key === "Enter") $("send").click(); };
twoPress($("connect"), "Press again: this resets the Mega", () => act(() => api("/api/connect", { port: $("port").value || null })));
twoPress($("disconnect"), "Press again to disconnect", () => act(() => api("/api/disconnect", {})));

// ---------- stop, session ----------
$("stop").onclick = () => act(() => api("/api/stop", {}));
twoPress($("release"), "Press again to release", () => act(() => api("/api/release", {})));
$("positionOk").onclick = () => act(() => api("/api/position_ok", {}));
$("consoleOn").onchange = e => act(() => api("/api/console", { on: e.target.checked }));
$("popout").onclick = () => window.open("/console", "console", "width=800,height=480");
$("theme").onclick = toggleTheme;
$("sessStart").onclick = () => act(() => {
  if (state.session.state === "paused") return api("/api/session/resume", { sheets: parseInt($("handSheets").value, 10) || 0 }).then(() => { $("handSheets").value = 0; });
  return api("/api/session/start", { name: $("sName").value.trim(), first: $("sFirst").value, last: $("sLast").value, interval: $("interval").value, sheets: $("sheets").value });
});
$("sessPause").onclick = () => act(() => api("/api/session/pause", {}));
$("sessNext").onclick = () => act(() => api("/api/session/next", {}));
$("turnPage").onclick = () => act(() => api("/api/turn_page", {}));
$("stallOn").onchange = e => act(() => api("/api/turn/params", { params: { restart_on_stall: e.target.checked } }));
$("turnsArm").onchange = e => act(() => api("/api/turn/params", { params: { use_in_session: e.target.checked } }));
$("sessFinish").onclick = () => act(async () => {
  const j = await api("/api/session/finish", {});
  notice(j.saved ? "Saved to " + j.saved : "Finished, but not saved: " + (j.save_error || "no PDF"));
});
$("savePdf").onclick = () => act(async () => { const j = await api("/api/save_pdf", { session: res.name }); notice("Saved to " + j.path); });
const saveSettings = () => act(() => api("/api/session/settings", { interval: $("interval").value, sheets: $("sheets").value, timer_on: $("timerOn").checked }));
$("interval").onchange = $("sheets").onchange = $("timerOn").onchange = saveSettings;

// ---------- live picture ----------
// /raw.jpg on Run: /view.jpg runs detection and would compete with a capture.
let liveBusy = false;
function feedLive() {
  if (liveBusy) return;
  const img = screen_ === "run" ? $("runLive") : screen_ === "camera" ? $("camLive") : null;
  const s = state && state.session;
  const reading = s && (s.phase === "capturing" || s.phase === "reading");
  if (!img || reading || document.hidden) return void setTimeout(feedLive, 1000);
  liveBusy = true;
  const url = screen_ === "camera" && $("overlay").checked ? "/cam/view.jpg" : "/cam/raw.jpg";
  const done = wait => () => { liveBusy = false; setTimeout(feedLive, wait); };
  img.onload = done(500); img.onerror = done(2000);
  img.src = url + "?" + Date.now();
}

// ---------- camera ----------
$("read").onclick = () => {
  $("readText").textContent = "Reading.";
  act(async () => {
    const j = await api("/cam/api/read", { expected: +$("xp").value || null });
    const r = j.reading || {};
    $("readNum").textContent = r.left != null ? `${r.left}, ${r.right}` : "—";
    $("readText").textContent = j.result;
  });
};
$("calBook").onclick = () => { $("calOut").textContent = "Calibrating."; act(async () => {
  const j = await api("/cam/api/calibrate_book", { width_mm: +$("wmm").value || null, flip: { auto: null, up: false, down: true }[$("fl").value] });
  $("calOut").textContent = `Calibrated. Orientation ${j.flip ? "upside down" : "upright"}, ${j.flip_how}.`;
}); };
$("calBg").onclick = () => act(async () => { await api("/cam/api/calibrate_background", {}); $("calOut").textContent = "Background saved."; });
$("tune").onclick = () => { $("tuneOut").textContent = "Running, about a minute."; act(async () => {
  const j = await api("/cam/api/tune", { full: $("tf").checked, apply: $("ta").checked, note: $("tn").value || null });
  $("tuneOut").textContent = (j.checks || []).join("; ");
}); };

// ---------- results ----------
let res = { list: [], name: null, data: null, sel: 0 };
const fileUrl = (name, sub) => "/cam/file/" + encodeURIComponent(name) + "/" + sub;
async function loadResults(name) {
  try {
    res.list = await api("/cam/api/sessions");
    res.name = name || res.name || (res.list[0] && res.list[0].name);
    res.data = res.name ? await api("/cam/api/session/" + encodeURIComponent(res.name)) : null;
    res.sel = Math.min(res.sel, Math.max(0, res.data ? res.data.pages.length - 1 : 0));
  } catch (e) { $("resHead").textContent = "Cannot reach the camera."; $("resSub").textContent = e.message; return; }
  drawResults();
}
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function drawResults() {
  const d = res.data, box = $("resSessions"), th = $("resThumbs");
  box.textContent = ""; th.textContent = "";
  res.list.forEach(s => { const b = el("button", "btn small" + (s.name === res.name ? " on" : ""), s.name + (s.pages ? "" : ", empty")); b.onclick = () => { res.sel = 0; loadResults(s.name); }; box.appendChild(b); });
  const any = d && d.pages.length;
  $("resDetail").hidden = !any; $("resLogBox").hidden = !d;
  if (!d) { $("resHead").textContent = "No scans yet."; $("resSub").textContent = "Finished sessions appear here."; return; }
  const flagged = d.pages.filter(p => !["start", "ok", "same"].includes(p.kind)).length;
  $("resHead").textContent = `Session ${d.name}, ${d.pages.length} page${d.pages.length === 1 ? "" : "s"} scanned.`;
  $("resSub").textContent = flagged ? `${flagged} page${flagged === 1 ? " has" : "s have"} something to review. Assumed numbers carry a question mark.` : d.pages.length ? "Every number was read or matched." : "This session has no pages.";
  d.pages.forEach((p, i) => {
    const b = el("button", "thumb" + (i === res.sel ? " on" : "")), img = el("img");
    img.src = fileUrl(d.name, p.rescan || p.file); img.alt = "Page " + p.label; b.appendChild(img);
    const c = el("span", "", "p. " + (p.value || p.label)); c.style.fontStyle = "italic"; b.appendChild(c);
    b.onclick = () => { res.sel = i; drawResults(); };
    th.appendChild(b);
  });
  const log = $("resLog"); log.textContent = "";
  d.log.forEach(r => { const row = el("div", "list-row" + (["start", "ok", "same"].includes(r.kind) ? "" : " flag")); row.appendChild(el("span", "", "Turn " + r.turn)); row.appendChild(el("span", "", r.kind)); row.appendChild(el("span", "", (r.note || "") + (r.seconds ? ` ${r.seconds} s` : ""))); log.appendChild(row); });
  $("resCaps").textContent = d.captures; $("resPages").textContent = d.pages.length;
  $("resReview").textContent = flagged || "Nothing"; $("resFixes").textContent = d.corrections ? d.corrections + " waiting for a rebuild" : "None";
  $("rebuild").disabled = !d.corrections;
  $("openPdf").href = fileUrl(d.name, "session.pdf"); $("openLog").href = fileUrl(d.name, "log.jsonl");
  $("openFixed").hidden = !d.files.includes("session_corrected.pdf"); $("openFixed").href = fileUrl(d.name, "session_corrected.pdf");
  if (!any) return;
  const p = d.pages[res.sel];
  $("selImg").src = fileUrl(d.name, p.rescan || p.file); $("selImg").alt = "Page " + p.label;
  $("selCap").textContent = `PDF page ${p.pdf}, turn ${p.turn}`;
  $("selTitle").textContent = "Page " + (p.value || p.label);
  $("selEvent").textContent = (p.kind || "-") + (p.note ? ": " + p.note : "");
  $("selSrc").textContent = p.source || "Assumed";
  $("selGuess").textContent = p.guesses.join(", ") || "None";
  $("selTime").textContent = `${p.seconds} s, ${p.time}`;
  $("rawLink").href = p.raw ? fileUrl(d.name, p.raw) : "#";
  $("fixText").textContent = p.value ? `Saved as ${p.value}. It takes effect in the next rebuild.` : p.rescan ? "Rescanned. It takes effect in the next rebuild." : "Corrections go in a separate file, keyed by PDF page.";
}
const selPage = () => res.data.pages[res.sel];
$("saveFix").onclick = () => act(async () => { await api("/cam/api/correct", { session: res.name, pdf_page: selPage().pdf, value: $("fix").value.trim() }); $("fix").value = ""; await loadResults(); });
$("rescan").onclick = () => { notice("Rescanning. The book must be open at this page."); act(async () => { await api("/cam/api/rescan", { session: res.name, pdf_page: selPage().pdf }); await loadResults(); }); };
$("rebuild").onclick = () => act(async () => { const j = await api("/cam/api/rebuild", { session: res.name }); notice(`Corrected PDF written, ${j.pages} pages`); await loadResults(); });
$("searchable").onclick = () => { notice("Making a searchable PDF. This takes a few seconds a page."); act(async () => { await api("/cam/api/searchable", { session: res.name }); notice("Searchable PDF written"); }); };

// ---------- drawing the state ----------
const fmt = (v, d) => typeof v === "number" ? v.toFixed(d) : "—";
function dur(s) { if (typeof s !== "number") return "—"; const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return h ? `${h} h ${m} min` : `${m} min ${Math.round(s % 60)} s`; }
let shownAtt = "", shownTurns = "", shownLog = "";
function renderRun(s, f, st, connected) {
  const w = words(state);
  $("head").textContent = w[0]; $("sub").textContent = w[1];
  const active = sessionActive(state);
  const phases = [["waiting", "Waiting"], ["turning", "Turning"], ["settling", "Settling"], ["capturing", "Capturing"], ["reading", "Reading number"]];
  const steps = $("steps");
  if (!steps.children.length) phases.forEach(p => { const e = el("span", "step", p[1]); e.dataset.p = p[0]; steps.appendChild(e); });
  [...steps.children].forEach(e => e.classList.toggle("on", active && s.phase === e.dataset.p));

  const a = s.attention, key = a ? a.kind + f.latched : "";
  $("attention").hidden = !a || f.latched;
  if (key !== shownAtt) {
    shownAtt = key;
    const box = $("attActions"); box.textContent = "";
    (a ? a.actions : []).forEach((x, i) => { const b = el("button", "btn" + (i ? "" : " primary"), x.label); b.onclick = () => act(() => api("/api/session/answer", { action: x.id })); box.appendChild(b); });
  }
  $("doubtRow").hidden = !f.doubt || f.latched;
  $("spread").textContent = spreadText(s); $("count").textContent = countText(s); $("countBar").style.width = countPct(s) + "%";
  $("runCaption").textContent = !state.camera_ok ? "The camera is not answering" : s.left === null ? "Live view" : `Live view, pages ${s.left} and ${s.left + 1}`;

  const paused = s.state === "paused";
  $("sessStart").hidden = active;
  $("sessStart").textContent = paused ? "Resume" : "Start";
  $("sessStart").disabled = f.latched || f.doubt || s.busy || s.state === "starting";
  if (s.state === "starting") $("sessStart").textContent = "Reading";
  $("sessPause").hidden = !active; $("sessPause").textContent = s.state === "pausing" ? "Pausing" : "Pause"; $("sessPause").disabled = s.state === "pausing";
  $("sessNext").disabled = !canNext(state);
  $("sessNext").title = s.mode === "hand" ? "Turn the page by hand first: this captures it" : "Turns the page with the arm, then captures it";
  const turning = !!(state.turn && (state.turn.running || state.turn.parking));
  // a question about the page numbers does not stop Turn page: it steps aside
  const turnClears = ["no_turn", "turn_failed", "extra", "backward", "short", "unsure"];
  const blocking = s.attention && !(active && turnClears.includes(s.attention.kind));
  $("turnPage").disabled = f.latched || f.doubt || s.busy || turning || paused || !!blocking || !connected || s.state === "starting";
  $("turnPage").textContent = turning && !active ? "Turning" : "Turn page";
  if (document.activeElement !== $("turnsArm")) $("turnsArm").checked = s.mode === "arm";
  $("sessFinish").disabled = s.busy || !(active || paused);
  $("handRow").hidden = !paused;
  for (const id of ["sName", "sFirst", "sLast"]) $(id).disabled = active || paused;
  if (s.first !== null && (active || paused)) { $("sName").value = s.name || ""; $("sFirst").value = s.first; if (s.last !== null) $("sLast").value = s.last; }
  const span = s.last > s.first ? Math.min(100, Math.max(0, (s.left - s.first) / (s.last - s.first) * 100)) : 0;
  $("doneText").textContent = s.left === null ? "No session yet." : `Page ${s.left}` + (s.last ? ` of ${s.first} to ${s.last}` : "") + `, turn ${Math.max(0, s.turn)}`;
  $("doneBar").style.width = span + "%";
  $("savedText").hidden = !s.saved;
  if (s.saved) $("savedText").textContent = "Saved to " + s.saved + ". Open it from Results, or copy it off the Jetson.";
  const tk = JSON.stringify(s.turns);
  if (tk !== shownTurns) {
    shownTurns = tk;
    const box = $("turns"); box.textContent = "";
    s.turns.forEach(t => { const r = el("div", "list-row" + (t.flag ? " flag" : "")); r.appendChild(el("span", "", "Turn " + t.n)); r.appendChild(el("span", "", "pp. " + t.pages)); r.appendChild(el("span", "", t.text)); box.appendChild(r); });
  }
  $("pMode").textContent = s.mode === "arm" ? "By the arm" : "By hand: tick Turn pages with the arm";
  $("pArm").textContent = !connected ? "Not connected" : f.latched ? "Stopped" : (st.homed === "theta,r" ? "Homed" : "Not homed") + ", " + (st.state || "—");
  $("pPos").textContent = typeof st.theta === "number" ? `θ ${st.theta.toFixed(1)}°, r ${st.r.toFixed(1)} mm` : "—";
  $("pCam").textContent = state.camera_ok ? "Answering" : "Not answering";
  $("pCon").textContent = f.console_on ? "On" : "Screen off";
  $("pDisk").textContent = state.jetson.disk_free_gb + " GB free";
}
function renderArm(s, f, st, connected, m) {
  const active = sessionActive(state);
  $("armHead").textContent = f.latched ? "Stopped. Moves are locked." : active ? "The session owns the arm." : !connected ? "The arm is not connected." : "The arm is yours.";
  $("armSub").textContent = f.latched ? "Release the stop before moving anything." : active ? "Pause the session to move by hand, change a setting or run a path." : switchesOff() ? "Limit switches are off, so only the soft limits protect θ, and they are right only if the position you set is right." : "";
  const stale = connected && (m.status_age_s === null || m.status_age_s > 1.5);
  $("megaState").textContent = !connected ? "Offline" : stale ? "No status" : st.state || "—";
  $("mHomed").textContent = !connected ? "—" : { "theta,r": "θ and r", theta: "θ only", r: "r only", none: "Not homed" }[st.homed] || "—";
  $("mPos").textContent = typeof st.theta === "number" ? `θ ${st.theta.toFixed(2)}°, r ${st.r.toFixed(2)} mm` : "—";
  const qmax = (cfg && cfg.queue) || 31;
  $("mQueue").textContent = connected ? `${st.queue || 0} of ${qmax} moves` : "—";
  $("mSpeed").textContent = typeof st.speed === "number" ? `${st.speed}% (feed ${st.feed}%)` : "—";
  $("mAlarm").textContent = connected ? (st.alarm && st.alarm !== "none" ? st.alarm : m.alarm || "None") : "—";
  $("mLimits").textContent = !connected ? "—" : switchesOff() ? "Off, ignored until reset" : st.limits === "off" ? "Not fitted" : st.limits || "—";
  $("mEvent").textContent = m ? m.last_event || "—" : "—";
  $("mCfg").textContent = cfg ? `θ ${cfg.theta_min} to ${cfg.theta_max}°, r ${cfg.r_min} to ${cfg.r_max} mm, top ${cfg.theta_speed}°/s, ${cfg.r_speed} mm/s` : "—";
  const micro = m ? m.firmware.find(l => l.startsWith("microstepping")) : null;
  $("mFw").textContent = !m ? "—" : micro ? micro.replace("microstepping: ", "") : m.config_from_mega ? "j_mega" : "Unknown sketch";
  $("mWarn").textContent = !connected ? "" : (st.alarm && st.alarm !== "none") ? "Limit switch alarm: clear it, then home that axis again."
    : st.state === "homing" ? "Homing. The emergency stop aborts it."
    : (switchesOff() && st.homed !== "theta,r") ? "Switches are off, so Home θ is refused. Place the arm, type its θ and r under By hand, and set as homed."
    : (st.homed && st.homed !== "theta,r") ? "Only the homed axis moves: untick the other under Move (jogs move one axis), or set it by hand." : "";
  if (!tmaxEdited && document.activeElement !== $("tmax") && cfg) $("tmax").value = cfg.theta_max;
  for (const i of tuneInputs) if (!i.dataset.edited && document.activeElement !== i && cfg) i.value = cfg[i.dataset.tune] !== undefined ? cfg[i.dataset.tune] : "";
  if (!ovEdited && ![$("ovT"), $("ovR")].includes(document.activeElement)) {
    $("ovT").value = typeof st.theta === "number" && st.homed && st.homed.includes("theta") ? st.theta.toFixed(2) : (cfg ? cfg.theta_min : "");
    $("ovR").value = typeof st.r === "number" && st.homed && st.homed.includes("r") ? st.r.toFixed(2) : (cfg ? cfg.r_min : "");
  }
  if (!$("switches").dataset.armed) $("switches").textContent = switchesOff() ? "Switches on" : "Switches off";
  if (!$("setHomed").dataset.armed) $("setHomed").textContent = "Set as homed";
  renderMotors(st, connected);
  renderSwitchTest(st, connected, m);
  const ms = m && m.measured;
  $("sweepInfo").textContent = !ms ? "" : `Swept at ${ms.time}: switch at ${ms.trip.toFixed(3)}°, ${ms.span.toFixed(3)}° apart, middle ${ms.middle.toFixed(3)}°` + (ms.theta_max !== undefined ? `, θ max ${ms.theta_max.toFixed(3)}°. In the code: #define TEMP_THETA_MAX_DEG ${ms.theta_max.toFixed(3)}f` : "");
  const r = state.runner;
  if (r && r.total) {
    $("progress").style.width = (100 * r.sent / r.total) + "%";
    $("progressText").textContent = r.running ? `Queued ${r.sent} of ${r.total}` : r.error ? `Failed: ${r.error}` : r.finished ? `Done in ${r.seconds} s` : `Stopped after ${r.sent} of ${r.total}`;
  }
  // Locked here for clarity; the server refuses these anyway.
  const locked = f.latched || active || s.busy || running() || !!(state.turn && (state.turn.running || state.turn.parking || state.turn.probing));
  document.querySelectorAll("[data-move]").forEach(b => { b.disabled = locked || (!connected && !["connect"].includes(b.id)); });
  document.querySelectorAll("[data-cam]").forEach(b => { b.disabled = active || s.busy || !state.camera_ok; });
}
function renderSystem(st, connected, m) {
  const j = state.jetson;
  $("sysHead").textContent = connected && state.camera_ok ? "Everything is talking." : !connected ? "The Mega is not connected." : "The camera is not answering.";
  $("jHost").textContent = j.host + (j.model ? ", " + j.model : "");
  $("jTemp").textContent = j.hottest_c !== null ? j.hottest_c + " °C" : "—";
  $("jCpu").textContent = (j.cpu_percent !== null ? j.cpu_percent + "%" : "—") + (j.load ? `, load ${j.load.join(" ")}` : "");
  $("jMem").textContent = j.memory ? `${j.memory.used_mb} of ${j.memory.total_mb} MB` : "—";
  $("jDisk").textContent = j.disk_free_gb + " GB";
  $("jUp").textContent = dur(j.uptime_s) + `, Python ${j.python}`;
  $("jAddr").textContent = (j.addresses || []).join(", ") || "—";
  const lst = m ? m.stats : null;
  $("lPort").textContent = m ? m.port + (m.alive ? "" : " (lost)") : "—";
  $("lLines").textContent = lst ? `${lst.sent} sent, ${lst.received} received` : "—";
  $("lReplies").textContent = lst ? `${lst.ok} ok, ${lst.err} err` : "—";
  $("lTime").textContent = lst && lst.last_reply_ms !== null ? `${lst.last_reply_ms} ms (max ${lst.max_reply_ms} ms)` : "No replies yet";
  $("lAge").textContent = m && m.status_age_s !== null ? m.status_age_s.toFixed(1) + " s" : "—";
  $("lBoots").textContent = m ? m.reboots : "—";
  const text = state.log.join("\n");
  if (text !== shownLog) { shownLog = text; const box = $("log"); box.textContent = ""; state.log.forEach(l => box.appendChild(el("div", "", l))); box.scrollTop = 1e9; }
  const ports = state.ports.slice();
  if (m && m.port && !ports.includes(m.port)) ports.unshift(m.port);
  if ($("port").dataset.list !== ports.join()) {
    $("port").dataset.list = ports.join(); $("port").textContent = "";
    ports.forEach(p => $("port").appendChild(el("option", "", p)));
    if (m && m.port) $("port").value = m.port;
  }
}
function render() {
  const s = state.session, f = state.safety, connected = state.connected, m = state.mega, st = (m && m.status) || {};
  cfg = state.config;
  $("stop").className = "stop" + (f.latched ? " latched" : "");
  $("stopText").textContent = f.latched ? "Stopped" : "Emergency stop";
  $("release").hidden = !f.latched;
  if (document.activeElement !== $("consoleOn")) $("consoleOn").checked = f.console_on;
  renderRun(s, f, st, connected);
  renderArm(s, f, st, connected, m);
  renderSystem(st, connected, m);
  renderTurn(s, f, st, connected);
  if (screen_ === "arm") draw();
}
async function poll() {
  try { state = await api("/api/state"); reloadIfNewWeb(state); }
  catch (e) { $("head").textContent = "The Jetson is not answering."; $("sub").textContent = "The stop cannot reach the arm from this screen. Keep clear."; return; }
  if ($("r0").value === "") $("r0").value = state.r0;
  render();
}
(async () => {
  loadTheme();
  await poll();
  setPts([]);
  go(location.hash.slice(1) || "run");
  setInterval(poll, 400);
  window.addEventListener("resize", () => { draw(); drawTurn(); });
})();
