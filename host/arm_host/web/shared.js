"use strict";
// Shared by the main screen and the console: both draw from the same server
// state, so they can never disagree about what the machine is doing.
const $ = id => document.getElementById(id);

const CLIENT = document.documentElement.dataset.client || "main";

async function api(path, body) {
  const res = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Client": CLIENT }, body: JSON.stringify(body) });
  const type = res.headers.get("Content-Type") || "";
  const data = type.includes("json") ? await res.json() : {};
  if (!res.ok || data.error) throw new Error(data.error || res.statusText);
  return data;
}

// ----- theme: saved per screen, follows the system until chosen -----
function loadTheme() {
  let saved = null;
  try { saved = localStorage.getItem("theme"); } catch (e) { /* private window */ }
  const dark = window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches;
  setTheme(saved || (dark ? "dark" : "light"));
}
function setTheme(t) {
  document.body.dataset.theme = t;
  const b = $("theme");
  if (b) b.textContent = t === "dark" ? "☀" : "☾";
  try { localStorage.setItem("theme", t); } catch (e) { /* private window */ }
}
function toggleTheme() { setTheme(document.body.dataset.theme === "dark" ? "light" : "dark"); }

// A risky press takes two: the first arms the button for 4 s.
function twoPress(btn, armedText, action) {
  let timer = null;
  btn.addEventListener("click", () => {
    if (btn.dataset.armed) {
      clearTimeout(timer); disarm(); action();
    } else {
      btn.dataset.armed = "1"; btn.dataset.text = btn.textContent; btn.textContent = armedText;
      timer = setTimeout(disarm, 4000);
    }
  });
  function disarm() { delete btn.dataset.armed; if (btn.dataset.text) btn.textContent = btn.dataset.text; }
}

// The status sentence, in the order a person needs it.
function words(st) {
  const s = st.session, f = st.safety, l = s.left, r = l + 1;
  const hand = s.mode === "hand";
  if (f.latched) return ["Stopped.", f.stop_reached === false
    ? "The stop did not reach the Mega, so the arm may still move. Keep clear."
    : "The arm is holding where it stopped, weakly. Check that nothing is caught, then release."];
  if (f.doubt) return ["Check the position.", "A hard stop can lose steps. Compare the arm with its readout, and set it by hand if it is off."];
  if (s.attention) return [s.attention.title, s.attention.body];
  if (f.link === "lost" && !hand) return ["Lost contact with the arm.", "The stop cannot reach it. Up to 31 queued moves may still run, so keep clear."];
  if (s.state === "starting") return ["Reading the page number to start from.", "Hold the book still. This takes 5 to 15 seconds."];
  if (s.state === "idle") return ["Ready for a session.", "Open the book, set the starting page (or leave it to the camera) and press Start."];
  if (s.state === "finished") return ["Session finished.", s.saved ? "Saved to " + s.saved + "." : "The scan is under Results."];
  if (s.state === "paused") return [`Paused on pages ${l} and ${r}.`, "If you turn pages by hand, say how many sheets when you resume."];
  if (s.state === "pausing") return [`Pausing after this ${s.phase === "turning" ? "turn." : "capture."}`, "What is in progress finishes first."];
  if (s.phase === "turning") return [`Turning to page ${l + 2 * s.sheets}.`, "Keep hands clear of the book."];
  if (s.phase === "settling") return ["Letting the page settle.", "The page must be still for about a second."];
  if (s.phase === "capturing") return [`Capturing pages ${l} and ${r}.`, "Hold the book still for a moment."];
  if (s.phase === "reading") return ["Reading the page number.", "This takes 4 to 9 seconds. You can start on this page now."];
  if (hand) return [s.timer_on && s.count === 0 ? "Time to turn the page." : `On pages ${l} and ${r}.`, "Turn the page by hand, then press Next page."];
  return [`On pages ${l} and ${r}.`, s.timer_on ? "The arm is parked. The next page turns on its own." : "The timer is off. Press Next page when you are ready."];
}

const sessionActive = st => st.session.state === "running" || st.session.state === "pausing";
const spreadText = s => s.left === null ? "—" : `${s.left}, ${s.left + 1}`;
function countText(s) {
  if (s.state !== "running" && s.state !== "pausing") return s.state === "paused" ? "Held" : "—";
  if (!s.timer_on) return "Off";
  return s.count === null ? "—" : s.count + " s";
}
const countPct = s => s.timer_on && s.count !== null ? Math.min(100, s.count / s.interval * 100) : 0;
const canNext = st => st.session.state === "running" && !st.session.busy && !st.session.attention && !st.safety.latched && !st.safety.doubt;

// A deploy changes the app's web files: reload, so screens nobody touches
// (the HDMI display, the console) pick up the new pages by themselves.
let shownWeb = null;
function reloadIfNewWeb(st) {
  if (!st || !st.web) return;
  if (shownWeb === null) shownWeb = st.web;
  else if (st.web !== shownWeb) location.reload();
}
