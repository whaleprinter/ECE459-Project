"use strict";
// The Turn screen: the staged page turn that page_turn.py runs on the Jetson.
// The parameters on screen are a draft until Save, Run or Step sends them.
// Uses app.js's globals: state, cfg, $, api, act, notice, el, css, rad, r0.

let tp = null;            // the parameters on screen
let tpDirty = false;
let tpForm = false;       // the form is built
let tDrag = null;         // the handle being dragged

// One heading per stage, in the order the arm does them. The fields under
// each come from the server's list (page_turn.PARAMS).
const T_GROUPS = [
  ["rest", "Rest pose", "Where the arm waits between turns: low θ, r out, left of the book."],
  ["lift", "1. Lift to the middle", "Up to the middle of the sweep, r in."],
  ["approach", "2. Over to the search start", "Right, to just above the right page."],
  ["search", "3. Search down for the page", "On to the right and down until the roller's switch closes. No touch by the give-up angle: back to rest."],
  ["bulge", "4. Bulge the page", "From the touch point, r in and θ a little left so the page bulges up."],
  ["pump_on", "5. Pump on", "Then wait for the suction to hold."],
  ["sweep", "6. Sweep left with suction", "Slowly left with the pump on, to the pump-off angle."],
  ["spine", "6a. Sweep around the spine", "The page hinges at the spine, so the grip should stay the same distance from it. With this on, the sweep follows a circle around the spine (S on the drawing) instead of a straight θ-r line. Measure the pivot-to-roller distance, then find or place S; the r change above is then not used."],
  ["find_spine", "Find the spine", "The roller only reaches the right page, so Find spine touches it twice (at the two r values below, using the search angles above), draws a line along the page, and puts S on that line at the spine x you measured. That sets the spine's height for this book and stack. Set the pivot-to-roller distance and the spine x first."],
  ["pump_off", "7. Pump off", "Then wait for the page to let go."],
  ["out", "8. r out", "θ held."],
  ["rest_return", "9. Down to rest", "Back to the rest pose."],
];
const T_STAGE_GROUP = { lift: "lift", approach: "approach", search: "search", bulge: "bulge", pump_on: "pump_on", sweep: "sweep",
  pump_off: "pump_off", out: "out", rest_return: "rest_return", abort_out: "out", abort_rest: "rest_return" };

// ---------- the plan, as page_turn.plan() makes it ----------
function tGuess(p) {
  const t = state && state.turn && state.turn.last_touch;
  return t && t[0] >= p.search_start_theta && t[0] <= p.search_end_theta ? t : [(p.search_start_theta + p.search_end_theta) / 2, p.search_r];
}
// page_turn.arc_points(): waypoints on the circle around the spine
function tArc(p, start) {
  const R0 = p.tool_r0, sx = p.spine_x, sy = p.spine_y;
  const xy = ([t, r]) => [-(R0 + r) * Math.cos(rad(t)), (R0 + r) * Math.sin(rad(t))];
  const tr = ([x, y]) => { let t = Math.atan2(y, -x) * 180 / Math.PI; if (t < -90) t += 360; return [t, Math.hypot(x, y) - R0]; };
  const [gx, gy] = xy(start), rho = Math.hypot(gx - sx, gy - sy) - p.arc_slack;
  if (rho < 5) return { error: `Spine arc: the bulge point is within ${(rho + p.arc_slack).toFixed(0)} mm of the spine` };
  const phi0 = Math.atan2(gy - sy, gx - sx) * 180 / Math.PI;
  const at = phi => tr([sx + rho * Math.cos(rad(phi)), sy + rho * Math.sin(rad(phi))]);
  const first = at(phi0);
  if (first[0] <= p.release_theta) return { error: "Spine arc: the bulge point is already left of the pump-off θ" };
  const pts = [first]; let phi = phi0, last = phi0;
  for (;;) {
    phi = Math.min(phi + p.arc_step, phi0 + 270);
    const q = at(phi);
    if (q[0] <= p.release_theta) {
      let lo = last, hi = phi;
      for (let i = 0; i < 40; i++) { const mid = (lo + hi) / 2; if (at(mid)[0] > p.release_theta) lo = mid; else hi = mid; }
      pts.push(at(hi)); break;
    }
    if (phi >= phi0 + 270) return { error: "Spine arc: the circle never reaches the pump-off θ" };
    pts.push(q); last = phi;
  }
  return { path: pts, rho };
}
function tPlan(p, touch) {
  touch = touch || tGuess(p);
  const bulge = [touch[0] + p.bulge_dtheta, touch[1] + p.bulge_dr];
  const st = (key, kind, to, feed, extra) => Object.assign({ key, kind, to, feed }, extra || {});
  return [
    st("lift", "move", [p.lift_theta, p.lift_r], p.lift_speed),
    st("approach", "move", [p.search_start_theta, p.search_r], p.approach_speed),
    st("search", "touch", [p.search_end_theta, p.search_r], p.search_speed, { touch }),
    st("bulge", "move", bulge, p.bulge_speed),
    st("pump_on", "pump", null, null, { wait: p.pump_wait_s }),
    tSweep(p, bulge),
    st("pump_off", "pump", null, null, { wait: p.release_wait_s }),
    st("out", "move", [p.release_theta, p.out_r], p.out_speed),
    st("rest_return", "move", tRest(p), p.return_speed),
  ];
}
function tSweep(p, bulge) {
  const s = { key: "sweep", kind: "move", to: [p.release_theta, bulge[1] + p.sweep_dr], feed: p.sweep_speed };
  if (!p.arc_sweep) return s;
  const a = tArc(p, bulge);
  if (a.error) return Object.assign(s, { arc_error: a.error });
  return Object.assign(s, { kind: "path", path: a.path, to: a.path[a.path.length - 1], rho: a.rho });
}
function tSeconds(a, b, feed, capped) {
  let ts = cfg.theta_speed * feed / 100, rs = cfg.r_speed * feed / 100;
  if (capped) { ts = Math.min(ts, cfg.theta_start); rs = Math.min(rs, cfg.r_start); }
  return Math.max(Math.abs(b[0] - a[0]) / Math.max(ts, 1e-6), Math.abs(b[1] - a[1]) / Math.max(rs, 1e-6));
}
// The same checks as page_turn.problems(), so a bad draft shows at once
function tProblems(p) {
  if (!cfg) return [];
  const out = [];
  const inside = (name, t, r) => {
    if (t < cfg.theta_min - 0.01 || t > cfg.theta_max + 0.01) out.push(`${name}: θ ${t.toFixed(1)}° is outside ${cfg.theta_min} to ${cfg.theta_max}°`);
    if (r < cfg.r_min - 0.01 || r > cfg.r_max + 0.01) out.push(`${name}: r ${r.toFixed(1)} mm is outside ${cfg.r_min} to ${cfg.r_max} mm`);
  };
  inside(p.rest_right ? "Right rest" : "Left rest", ...tRest(p));
  inside("Lift", p.lift_theta, p.lift_r);
  inside("Search start", p.search_start_theta, p.search_r);
  inside("Search give-up", p.search_end_theta, p.search_r);
  inside("r out", p.release_theta, p.out_r);
  if (p.search_end_theta <= p.search_start_theta) out.push("The search goes right: give up at a larger θ than it starts from");
  for (const [name, t] of [["search start", p.search_start_theta], ["give-up angle", p.search_end_theta]]) {
    const s = tPlan(p, [t, p.search_r]);
    inside(`Bulge after a touch at the ${name}`, ...s[3].to);
    const sw = s[5];
    if (sw.arc_error) out.push(`${sw.arc_error} (touch at the ${name})`);
    else if (sw.path) {
      const bad = sw.path.find(q => q[0] < cfg.theta_min - 0.01 || q[0] > cfg.theta_max + 0.01 || q[1] < cfg.r_min - 0.01 || q[1] > cfg.r_max + 0.01);
      if (bad) out.push(`Spine arc after a touch at the ${name}: θ ${bad[0].toFixed(1)}°, r ${bad[1].toFixed(1)} mm is out of reach (move the spine or set the pivot distance)`);
    } else inside(`Sweep end after a touch at the ${name}`, ...sw.to);
  }
  if (p.search_start_theta + p.bulge_dtheta <= p.release_theta) out.push("The bulge must stay right of the pump-off θ, or there is nothing to sweep");
  return out;
}

// the rest a turn starts from and returns to (page_turn.rest_pose)
const tRest = p => p.rest_right ? [p.right_rest_theta, p.right_rest_r] : [p.rest_theta, p.rest_r];

// ---------- the form ----------
const fmt1 = v => (Math.round(v * 10) / 10).toString();
function tSpeedNote(key, v) {
  if (!cfg || !isFinite(v)) return "%";
  const th = v * cfg.theta_speed / 100, rr = v * cfg.r_speed / 100;
  if (key === "search_speed") return `% = ${fmt1(th)} °/s; the slow part ${fmt1(Math.min(th, cfg.theta_touch || cfg.theta_start))} °/s`;
  return `% = ${fmt1(th)} °/s, ${fmt1(rr)} mm/s`;
}
function buildTurnForm(T) {
  const box = $("turnForm"); box.textContent = "";
  for (const [g, title, help] of T_GROUPS) {
    const sec = el("div", "pgroup"); sec.dataset.group = g;
    sec.appendChild(el("h3", "h-sub", title));
    sec.appendChild(el("p", "note", help));
    const grid = el("div", "pgrid");
    T.schema.filter(f => f.group === g).forEach(f => {
      const id = "tp_" + f.key;
      const lab = el("label", "", f.label); lab.htmlFor = id;
      let inp;
      if (f.bool) {
        inp = el("input"); inp.type = "checkbox"; inp.id = id; inp.dataset.key = f.key; inp.dataset.bool = "1";
        inp.onchange = () => { tp[f.key] = inp.checked; tpDirty = true; tAfterEdit(); };
      } else {
        inp = el("input", "input"); inp.type = "number"; inp.id = id; inp.step = f.unit === "s" ? "0.1" : f.unit === "%" ? "1" : "0.5";
        inp.min = f.low; inp.max = f.high; inp.dataset.key = f.key;
        inp.oninput = () => { const v = parseFloat(inp.value); if (isFinite(v)) { tp[f.key] = v; tpDirty = true; tAfterEdit(); } };
      }
      const unit = el("span", "unit", f.unit); unit.dataset.unitFor = f.key;
      grid.appendChild(lab); grid.appendChild(inp); grid.appendChild(unit);
    });
    sec.appendChild(grid);
    if (g === "find_spine") {
      const row = el("div", "row"); row.style.gap = "8px"; row.style.marginTop = "8px";
      const b = el("button", "btn small", "Find spine"); b.id = "turnFindSpine"; b.dataset.move = "";
      b.onclick = () => {
        if (!confirm("Find the spine? The arm lifts, then searches down onto the right page twice. Keep hands clear of the book.")) return;
        tSend("/api/turn/find_spine", { params: tp }, () => { tpDirty = false; });
      };
      const info = el("span", "note"); info.id = "spineInfo";
      row.appendChild(b); row.appendChild(info); sec.appendChild(row);
    }
    box.appendChild(sec);
  }
  tpForm = true;
}
function fillTurnForm() {
  document.querySelectorAll("#turnForm input[data-key]").forEach(i => {
    if (document.activeElement === i) return;
    if (i.dataset.bool) i.checked = !!tp[i.dataset.key]; else i.value = tp[i.dataset.key];
  });
  document.querySelectorAll("#turnForm [data-unit-for]").forEach(u => {
    const k = u.dataset.unitFor;
    if (/_speed$/.test(k)) u.textContent = tSpeedNote(k, tp[k]);
  });
}
function tAfterEdit() { fillTurnForm(); renderTurnText(); drawTurn(); }

// ---------- the drawing ----------
const tcv = $("turnCv"), tctx = tcv.getContext("2d");
let TW = 0, TH = 0, TM = null;
const tR0 = () => (tp && isFinite(tp.tool_r0) ? tp.tool_r0 : r0());
const tXY = ([t, r]) => [-(tR0() + r) * Math.cos(rad(t)), (tR0() + r) * Math.sin(rad(t))];
function tTR([x, y]) { let t = Math.atan2(y, -x) * 180 / Math.PI; if (t < -90) t += 360; return [t, Math.hypot(x, y) - tR0()]; }
function turnLayout() {
  if (!tcv.clientWidth || !cfg) return false;
  const dpr = window.devicePixelRatio || 1;
  TW = tcv.clientWidth; TH = Math.round(Math.min(TW * 0.62, window.innerHeight * 0.65));
  tcv.style.height = TH + "px"; tcv.width = TW * dpr; tcv.height = TH * dpr;
  tctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const xs = [0], ys = [0], pad = 30;
  for (let t = cfg.theta_min; t <= cfg.theta_max + 1e-9; t += (cfg.theta_max - cfg.theta_min) / 60)
    for (const r of [cfg.r_min, cfg.r_max]) { const [x, y] = tXY([t, r]); xs.push(x); ys.push(y); }
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
  const s = Math.min((TW - 2 * pad) / (maxX - minX || 1), (TH - 2 * pad) / (maxY - minY || 1));
  const ox = (TW - (maxX - minX) * s) / 2 - minX * s, oy = (TH + (maxY - minY) * s) / 2 + minY * s;
  TM = { fwd: p => { const [x, y] = tXY(p); return [ox + x * s, oy - y * s]; }, inv: ([px, py]) => tTR([(px - ox) / s, (oy - py) / s]), ox, oy };
}
function tTrace(a, b, first) {
  const n = Math.max(1, Math.ceil(Math.abs(b[0] - a[0]) / 0.5));
  for (let k = first ? 0 : 1; k <= n; k++) {
    const q = TM.fwd([a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n]);
    k === 0 ? tctx.moveTo(q[0], q[1]) : tctx.lineTo(q[0], q[1]);
  }
}
function tLine(a, b, color, width, dash, alpha) {
  tctx.save(); tctx.globalAlpha = alpha; tctx.strokeStyle = color; tctx.lineWidth = width; tctx.setLineDash(dash || []);
  tctx.beginPath(); tTrace(a, b, true); tctx.stroke(); tctx.restore();
}
const clampT = v => Math.min(cfg.theta_max, Math.max(cfg.theta_min, Math.round(v * 10) / 10));
const clampR = v => Math.min(cfg.r_max, Math.max(cfg.r_min, Math.round(v * 10) / 10));
// The points you can drag, and what dragging each one changes
function tHandles(p, plan) {
  return [
    { n: "R", at: tRest(p), set: ([t, r]) => { if (p.rest_right) { p.right_rest_theta = clampT(t); p.right_rest_r = clampR(r); } else { p.rest_theta = clampT(t); p.rest_r = clampR(r); } } },
    { n: "1", at: [p.lift_theta, p.lift_r], set: ([t, r]) => { p.lift_theta = clampT(t); p.lift_r = clampR(r); } },
    { n: "2", at: [p.search_start_theta, p.search_r], set: ([t, r]) => { p.search_start_theta = clampT(t); p.search_r = clampR(r); } },
    { n: "3", at: [p.search_end_theta, p.search_r], set: ([t, r]) => { p.search_end_theta = clampT(t); p.search_r = clampR(r); } },
    { n: "6", at: plan[5].to, set: ([t]) => { p.release_theta = clampT(t); } },
    ...(p.arc_sweep ? [{ n: "S", at: tTR([p.spine_x, p.spine_y]), set: tr => { const [, y] = tXY(tr); p.spine_y = Math.round(y * 10) / 10; } }] : []),
    { n: "8", at: [p.release_theta, p.out_r], set: ([, r]) => { p.out_r = clampR(r); } },
  ];
}
function tStageIndex() {
  const T = state && state.turn;
  if (!T || !T.running || !T.stage) return -1;
  const order = ["lift", "approach", "search", "bulge", "pump_on", "sweep", "pump_off", "out", "rest_return"];
  return order.indexOf(T_STAGE_GROUP[T.stage] || T.stage);
}
function drawTurn() {
  if (!tp || screen_ !== "turn" || turnLayout() === false) return;
  const T = state.turn, ctx = tctx, muted = css("--muted"), accent = css("--accent"), text = css("--text");
  ctx.clearRect(0, 0, TW, TH);
  // reach
  const c = [[cfg.theta_min, cfg.r_min], [cfg.theta_max, cfg.r_min], [cfg.theta_max, cfg.r_max], [cfg.theta_min, cfg.r_max]];
  ctx.beginPath(); for (let i = 0; i < 4; i++) tTrace(c[i], c[(i + 1) % 4], i === 0); ctx.closePath();
  ctx.fillStyle = css("--background"); ctx.fill(); ctx.strokeStyle = css("--line"); ctx.lineWidth = 1; ctx.stroke();
  ctx.font = "14px 'Instrument Serif', serif"; ctx.fillStyle = muted;
  for (let t = 0; t <= 180; t += 30) {
    if (t < cfg.theta_min || t > cfg.theta_max) continue;
    tLine([t, cfg.r_min], [t, cfg.r_max], css("--line"), 1, [], 1);
    const q = TM.fwd([t, cfg.r_max + 6]); ctx.fillText(t + "°", q[0] - 10, q[1]);
  }
  ctx.beginPath(); ctx.arc(TM.ox, TM.oy, 3, 0, 7); ctx.fill(); ctx.fillText("pivot", TM.ox + 6, TM.oy + 14);
  // pump-off line
  tLine([tp.release_theta, cfg.r_min], [tp.release_theta, cfg.r_max], text, 1.5, [2, 4], 0.9);
  const qo = TM.fwd([tp.release_theta, cfg.r_max * 0.92]); ctx.fillStyle = text; ctx.fillText("pump off", qo[0] - 58, qo[1]);

  // the path, from rest
  const running = T && T.running, now = tStageIndex();
  const touch = running && T.touch ? T.touch : tGuess(tp);
  const plan = tPlan(tp, touch);
  let from = tRest(tp);
  plan.forEach((s, i) => {
    if (s.kind === "pump") return;
    const alpha = running && i < now ? 0.3 : 1, width = running && i === now ? 3 : 2;
    if (s.kind === "touch") {
      tLine(from, s.to, accent, width, [6, 5], alpha);   // the whole search range
      from = touch;
      return;
    }
    const sweep = s.key === "sweep";
    const color = ["bulge", "sweep"].includes(s.key) ? accent : muted;
    if (s.path) {   // the spine arc: straight θ-r segments between waypoints, as the Mega moves
      let a = from;
      for (const q of s.path) { tLine(a, q, color, 5, [], alpha); a = q; }
    } else tLine(from, s.to, color, sweep ? 5 : width, [], alpha);
    from = s.to;
  });
  // the touch: real (filled) or expected (hollow)
  const known = (running && T.touch) || (T && T.last_touch && touch === T.last_touch);
  const qt = TM.fwd(touch);
  ctx.beginPath(); ctx.arc(qt[0], qt[1], 6, 0, 7); ctx.strokeStyle = accent; ctx.lineWidth = 2; ctx.setLineDash(known ? [] : [2, 2]); ctx.stroke(); ctx.setLineDash([]);
  ctx.fillStyle = accent; ctx.fillText(known ? "touch" : "touch?", qt[0] + 8, qt[1] + 4);
  // the spine and the page's circle around it
  if (tp.arc_sweep) {
    const S = tTR([tp.spine_x, tp.spine_y]), qs = TM.fwd(S), sw = plan[5];
    if (sw.rho) {
      const qa = TM.fwd(tTR([tp.spine_x + sw.rho, tp.spine_y])), rpx = Math.hypot(qa[0] - qs[0], qa[1] - qs[1]);
      ctx.save(); ctx.strokeStyle = accent; ctx.globalAlpha = 0.75; ctx.setLineDash([4, 4]); ctx.lineWidth = 1.25;
      ctx.beginPath(); ctx.arc(qs[0], qs[1], rpx, 0, 7); ctx.stroke(); ctx.restore();
    }
    if (sw.arc_error) { ctx.fillStyle = css("--stop"); ctx.fillText(sw.arc_error, 12, TH - 12); }
    for (const r of [tp.probe_r1, tp.probe_r2])     // where Find spine searches
      tLine([tp.search_start_theta, r], [tp.search_end_theta, r], muted, 1, [2, 4], 0.6);
    {   // the measured spine x: S stays on this upright line
      const top = TM.fwd(tTR([tp.spine_x, tp.spine_y + 60])), bot = TM.fwd(tTR([tp.spine_x, tp.spine_y - 60]));
      ctx.save(); ctx.strokeStyle = muted; ctx.globalAlpha = 0.6; ctx.setLineDash([1, 4]); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(top[0], top[1]); ctx.lineTo(bot[0], bot[1]); ctx.stroke(); ctx.restore();
    }
    const sr = T && T.spine_result;
    if (sr && sr.touches && sr.touches.length) {
      const q = sr.touches.map(t => TM.fwd(t));
      ctx.save(); ctx.strokeStyle = accent; ctx.lineWidth = 1; ctx.setLineDash([6, 3]);
      for (const [a, b] of [[0, 1]]) {              // the page's line, on to the spine
        if (!q[b]) continue;
        const end = sr.spine ? TM.fwd(tTR(sr.spine)) : q[b];
        ctx.beginPath(); ctx.moveTo(q[a][0], q[a][1]);
        const far = Math.hypot(end[0] - q[a][0], end[1] - q[a][1]) > Math.hypot(q[b][0] - q[a][0], q[b][1] - q[a][1]) ? end : q[b];
        ctx.lineTo(far[0], far[1]); ctx.stroke();
      }
      ctx.restore();
      ctx.fillStyle = accent;
      for (const p of q) { ctx.fillRect(p[0] - 3, p[1] - 3, 6, 6); }
    }
  }
  // bulge point (moves with the touch, set by numbers)
  const qb = TM.fwd(plan[3].to); ctx.beginPath(); ctx.arc(qb[0], qb[1], 3, 0, 7); ctx.fill(); ctx.fillText("4", qb[0] + 5, qb[1] + 14);
  // handles
  for (const h of tHandles(tp, plan)) {
    const q = TM.fwd(h.at);
    ctx.beginPath(); ctx.arc(q[0], q[1], 10, 0, 7);
    ctx.fillStyle = tDrag && tDrag.n === h.n ? accent : css("--background"); ctx.fill();
    ctx.strokeStyle = accent; ctx.lineWidth = 1.5; ctx.stroke();
    ctx.fillStyle = tDrag && tDrag.n === h.n ? css("--background") : accent;
    ctx.font = "15px 'Instrument Serif', serif"; ctx.fillText(h.n, q[0] - 4, q[1] + 5);
  }
  // the arm now
  const st = state.mega && state.mega.status;
  if (st && typeof st.theta === "number") {
    tLine([st.theta, cfg.r_min], [st.theta, st.r], text, 1, [], 0.5);
    const q = TM.fwd([st.theta, st.r]);
    ctx.beginPath(); ctx.arc(q[0], q[1], 7, 0, 7); ctx.strokeStyle = text; ctx.lineWidth = 2.5; ctx.stroke();
    if (st.pump === "on") { ctx.fillStyle = accent; ctx.beginPath(); ctx.arc(q[0], q[1], 4, 0, 7); ctx.fill(); }
  }
}
function tEventTR(e) { const b = tcv.getBoundingClientRect(); return TM.inv([e.clientX - b.left, e.clientY - b.top]); }
tcv.addEventListener("pointerdown", e => {
  if (!TM || !tp || (state.turn && state.turn.running)) return;
  const b = tcv.getBoundingClientRect(), px = [e.clientX - b.left, e.clientY - b.top];
  let best = null, dist = 18;
  for (const h of tHandles(tp, tPlan(tp))) {
    const q = TM.fwd(h.at), d = Math.hypot(q[0] - px[0], q[1] - px[1]);
    if (d < dist) { best = h; dist = d; }
  }
  if (!best) return;
  tDrag = best; tcv.setPointerCapture(e.pointerId); drawTurn();
});
tcv.addEventListener("pointermove", e => {
  if (!TM) return;
  const p = tEventTR(e);
  $("turnCoords").textContent = `θ ${p[0].toFixed(1)}°  r ${p[1].toFixed(1)} mm`;
  if (!tDrag) return;
  const h = tHandles(tp, tPlan(tp)).find(x => x.n === tDrag.n);
  h.set(p); tpDirty = true; tAfterEdit();
});
tcv.addEventListener("pointerup", () => { if (tDrag) { tDrag = null; drawTurn(); } });

// ---------- buttons ----------
function tSend(path, body, after) { return act(async () => { await api(path, body); if (after) after(); }); }
$("turnRun").onclick = () => tSend("/api/turn/run", { step: false, params: tp }, () => { tpDirty = false; });
$("turnStep").onclick = () => tSend("/api/turn/run", { step: true, params: tp }, () => { tpDirty = false; });
$("turnNext").onclick = () => tSend("/api/turn/step", {});
$("turnRestAll").onclick = () => tSend("/api/turn/continue", {});
$("turnAbort").onclick = () => tSend("/api/turn/abort", {});
$("turnRest").onclick = () => tSend("/api/turn/rest", {});
$("turnSave").onclick = () => tSend("/api/turn/params", { params: tp }, () => { tpDirty = false; notice("Turn settings saved"); });
$("turnUndo").onclick = () => { tp = Object.assign({}, state.turn.params); tpDirty = false; tAfterEdit(); };
$("turnDefaults").onclick = () => { tp = Object.assign({}, state.turn.defaults, { use_in_session: tp.use_in_session, restart_on_stall: tp.restart_on_stall }); tpDirty = true; tAfterEdit(); };
// ---------- profiles: named sets of turn settings ----------
const tProfileName = () => $("turnProfile").value;
$("turnProfileLoad").onclick = () => {
  const name = tProfileName();
  if (!name) return notice("No profile saved yet: set the values, then Save as profile.");
  if (tpDirty && !confirm(`Load "${name}"? Your unsaved changes on screen are lost.`)) return;
  return act(async () => {
    const res = await api("/api/turn/profile/load", { name });
    tp = Object.assign({}, res.params); tpDirty = false; tAfterEdit();
    notice(`Loaded profile "${name}"`);
  });
};
$("turnProfileSaveAs").onclick = () => {
  const T = state.turn || {};
  const raw = prompt("Save the settings on screen as a profile named:", T.profile || "");
  if (raw === null) return;
  const name = raw.trim().replace(/\s+/g, " ");
  if (!name) return notice("Give the profile a name.");
  if ((T.profiles || []).includes(name) && !confirm(`Replace the profile "${name}"?`)) return;
  return act(async () => {
    await api("/api/turn/params", { params: tp });          // the screen's values become the current settings too
    await api("/api/turn/profile/save", { name, params: tp });
    tpDirty = false; tProfilesShown = null;
    notice(`Saved profile "${name}"`);
  });
};
$("turnProfileDelete").onclick = () => {
  const name = tProfileName();
  if (!name) return;
  if (!confirm(`Delete the profile "${name}"? The current settings stay as they are.`)) return;
  return tSend("/api/turn/profile/delete", { name }, () => { tProfilesShown = null; notice(`Deleted profile "${name}"`); });
};
let tProfilesShown = null;
function renderProfiles(T) {
  const sel = $("turnProfile"), list = T.profiles || [];
  const key = JSON.stringify([list, T.profile]);
  if (key === tProfilesShown || document.activeElement === sel) return;
  tProfilesShown = key;
  const keep = sel.value;
  sel.innerHTML = "";
  if (!list.length) sel.appendChild(el("option", "", "(none saved)")).value = "";
  list.forEach(n => { const o = el("option", "", n); o.value = n; sel.appendChild(o); });
  sel.value = list.includes(T.profile) ? T.profile : list.includes(keep) ? keep : (list[0] || "");
  $("turnProfileLoad").disabled = $("turnProfileDelete").disabled = !list.length;
}
$("turnUse").onchange = e => tSend("/api/turn/params", { params: { use_in_session: e.target.checked } });
document.querySelectorAll("[data-park]").forEach(b => {
  b.onclick = () => {
    if (isParked()) {   // wake: motors on, then home (homing moves θ off the max switch first)
      notice("Motors on, then homing. The emergency stop aborts it.");
      return act(() => api("/api/wake", {}));
    }
    if (!confirm("Park the machine? r goes out to its max, θ over to its max, then both motors turn off and the arm loses its homing.")) return;
    tSend("/api/park", {});
  };
});
document.querySelectorAll("[data-pump]").forEach(b => {
  b.onclick = () => tSend("/api/pump", { on: !(state.mega && state.mega.status && state.mega.status.pump === "on") });
});

// ---------- drawing the state ----------
const PARK_LABEL = { park_r: "Parking: r to the out position", park_theta: "Parking: θ over to its max", park_r_out: "Parking: r out to its max", park_off: "Parking: motors off" };
// parked: the last park finished and both motors are still off
function isParked() {
  const T = state && state.turn, st = state && state.mega && state.mega.status;
  return !!(T && T.parked && !T.parking && st && st.motors === "none");
}
function parkText(T, motors) {
  if (!T) return "";
  if (T.parking) return PARK_LABEL[T.parking] || "Parking";
  if (T.park_error) return "Park did not finish: " + T.park_error + ".";
  if (T.parked && motors === "none") return "Parked, motors off. Wake and home turns them on and homes.";
  return "";
}
const T_LABEL = { abort_out: "Aborting: r out", abort_rest: "Aborting: down to rest" };
function renderTurnText() {
  const T = state.turn;
  const probs = tProblems(tp);
  $("turnProblems").textContent = probs.join(". ") + (probs.length ? "." : "");
  $("turnDirty").textContent = tpDirty ? "Unsaved changes" : "Saved";
  // stage list
  const plan = tPlan(tp, T.running && T.touch ? T.touch : null), now = tStageIndex();
  const box = $("turnStages"); box.textContent = "";
  let from = tRest(tp), secs = 0;
  plan.forEach((s, i) => {
    const label = (T.stages.find(x => x.key === s.key) || {}).label || s.key;
    const li = el("li", T.running && i < now ? "done" : T.running && i === now ? "now" : "");
    li.appendChild(el("span", "n", String(i + 1)));
    li.appendChild(el("span", "", label));
    let what;
    if (s.kind === "pump") { what = s.wait ? `wait ${s.wait} s` : ""; secs += s.wait; }
    else {
      what = `θ ${s.to[0].toFixed(1)}°, r ${s.to[1].toFixed(1)} mm, ${s.feed}%`;
      if (cfg) secs += tSeconds(s.kind === "touch" ? from : from, s.kind === "touch" ? s.touch : s.to, s.feed, s.kind === "touch");
      from = s.kind === "touch" ? s.touch : s.to;
    }
    li.appendChild(el("span", "", what));
    box.appendChild(li);
  });
  $("turnEst").textContent = cfg ? `About ${Math.round(secs)} s from rest to rest, if the touch comes where it is drawn.` : "";
  document.querySelectorAll("#turnForm .pgroup").forEach(g => {
    g.classList.toggle("now", T.running && (T_STAGE_GROUP[T.stage] || T.stage) === g.dataset.group);
  });
}
let shownHist = "";
function renderTurn(s, f, st, connected) {
  const T = state.turn;
  if (!T) return;
  const editing = document.activeElement && document.activeElement.closest && document.activeElement.closest("#turnForm");
  if (!tp || (!tpDirty && !editing && !tDrag)) tp = Object.assign({}, T.params);
  if (!tpForm) buildTurnForm(T);
  fillTurnForm();
  if (document.activeElement !== $("turnUse")) $("turnUse").checked = !!T.params.use_in_session;
  renderProfiles(T);

  const stageName = T.stage ? (T_LABEL[T.stage] || (T.stages.find(x => x.key === T.stage) || {}).label || T.stage) : "";
  const w = f.latched ? ["Stopped.", "Release the stop before running a turn. The pump went off with the stop."]
    : T.parking ? [PARK_LABEL[T.parking] || "Parking.", "The motors turn off at the end."]
    : T.probing ? [`Finding the spine: ${T.probing}.`, "Keep hands clear of the book."]
    : T.running && T.waiting ? [`Next: ${stageName}.`, "Stepping. Press Next step to run it, Run the rest to finish, or Abort to go back to rest."]
    : T.running ? [`${stageName}.`, T.touch ? `Touched at θ ${T.touch[0].toFixed(2)}°, r ${T.touch[1].toFixed(2)} mm.` : "Keep hands clear of the book."]
    : !connected ? ["The arm is not connected.", ""]
    : st.homed !== "theta,r" ? ["Home the arm first.", "Under Arm. The turn needs both axes homed."]
    : T.error ? ["The last turn did not finish.", T.error + (T.aborted ? ". The arm went back to rest with the pump off." : ".")]
    : T.finished ? [`Last turn done in ${T.seconds} s.`, T.touch ? `Touched at θ ${T.touch[0].toFixed(2)}°, r ${T.touch[1].toFixed(2)} mm.` : ""]
    : ["The page turn.", "Set each stage here or by dragging its point. Step through it once before letting a session use it."];
  $("turnHead").textContent = w[0]; $("turnSub").textContent = w[1];

  $("turnStepRow").hidden = !T.running;
  $("turnNext").disabled = !T.waiting || f.latched;
  $("turnNext").textContent = T.waiting ? "Next step" : "Moving";
  $("turnRestAll").disabled = !T.stepping || f.latched || T.stage === "abort_out" || T.stage === "abort_rest";
  $("turnAbort").disabled = f.latched || T.stage === "abort_out" || T.stage === "abort_rest";
  for (const id of ["turnSave", "turnDefaults", "turnUse"]) $(id).disabled = T.running;
  $("turnUndo").disabled = T.running || !tpDirty;
  renderTurnText();

  const hk = JSON.stringify(T.history);
  if (hk !== shownHist) {
    shownHist = hk;
    const box = $("turnHist"); box.textContent = "";
    if (!T.history.length) box.appendChild(el("p", "note", "None yet."));
    T.history.forEach(h => {
      const r = el("div", "list-row" + (h.result === "done" ? "" : " flag"));
      r.appendChild(el("span", "", h.time));
      r.appendChild(el("span", "", h.touch ? `θ ${h.touch[0].toFixed(1)}°, r ${h.touch[1].toFixed(1)}` : "No touch"));
      r.appendChild(el("span", "", `${h.result}, ${h.seconds} s`));
      box.appendChild(r);
    });
  }
  // pump, on both screens
  const pump = connected ? st.pump : undefined;
  document.querySelectorAll("[data-pump]").forEach(b => {
    b.textContent = pump === "on" ? "Pump off" : "Pump on";
    b.disabled = !connected || pump === undefined || (pump !== "on" && (f.latched || T.running || T.parking || T.probing || sessionActive(state) || s.busy));
  });
  document.querySelectorAll("[data-pump-state]").forEach(e => {
    e.textContent = !connected ? "—" : pump === undefined ? "This firmware has no pump control: flash the current j_mega" : pump === "on" ? "On" : "Off";
  });
  document.querySelectorAll("[data-park]").forEach(b => { b.textContent = isParked() ? "Wake and home" : "Park machine"; });
  const sr = T.spine_result, si = $("spineInfo");
  if (si) si.textContent = T.probing ? (/page/.test(T.probing) ? `Touching the ${T.probing}…` : `Moving: ${T.probing}…`) : !sr ? ""
    : sr.error ? `Did not finish: ${sr.error}.` : sr.spine ? `Found at x ${sr.spine[0]} mm, y ${sr.spine[1]} mm. Saved.` : "";
  document.querySelectorAll("[data-park-state]").forEach(e => { e.textContent = parkText(T, connected ? st.motors : null); });
  if (screen_ === "turn") drawTurn();
}
