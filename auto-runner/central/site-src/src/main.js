// Boots the scene: finds out whether the page may and can draw the scene, then ties the scene to scrolling.
//
// - Decorative only: the canvas is aria-hidden and every word on the page is real HTML. The page works without this
//   script (the drawn fallback shows) and without WebGL (this script adds `no-webgl` to <html>, or `webgl` once a
//   context exists).
// - One requestAnimationFrame loop, only while the tab is visible and the scene is on screen. With
//   prefers-reduced-motion there is no loop at all: one still frame per step.
// - No WebGL context is made when the visitor asked to save data.
import { ColorManagement, LinearSRGBColorSpace, WebGLRenderer } from "three";
import { createWorld, STOPS } from "./world.js";
import { clamp, damp } from "./util.js";

ColorManagement.enabled = false;                 // shaders write display colours as they are

const root = document.documentElement;
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
const STILL_T = 3.4;                             // the clock of a still frame
let live = null;                                 // the running instance, or null

function setMode(ok) {
  root.classList.toggle("webgl", ok);
  root.classList.toggle("no-webgl", !ok);
}

function wantsLess() {
  const c = navigator.connection;
  return !!(c && c.saveData);
}

function boot() {
  const canvas = document.getElementById("scene-canvas");
  const sceneEl = document.querySelector("[data-scene]");
  if (!canvas || !sceneEl) return;
  if (wantsLess()) return setMode(false);

  const narrow = window.innerWidth <= 700;
  const lite = narrow || (navigator.hardwareConcurrency || 4) <= 4;
  let gl = null;
  try {
    gl = canvas.getContext("webgl2", { antialias: !narrow, alpha: false, powerPreference: "default" });
  } catch (err) {
    gl = null;
  }
  if (!gl) return setMode(false);

  let renderer, world;
  let pr = Math.min(window.devicePixelRatio || 1, narrow ? 1.5 : 2);
  try {
    renderer = new WebGLRenderer({ canvas, context: gl, antialias: !narrow, alpha: false });
    renderer.outputColorSpace = LinearSRGBColorSpace;
    renderer.setClearColor(0xf7f9fc, 1);
    world = createWorld({ lite });
  } catch (err) {
    if (renderer) renderer.dispose();
    return setMode(false);
  }
  setMode(true);

  const stops = Array.from(document.querySelectorAll("[data-stop]"));
  const railLinks = Array.from(document.querySelectorAll("[data-rail]"));
  world.setSides([0, 1, 2, 3, 4, 5, 6].map(k => {
    const el = stops[k];
    return el && el.getAttribute("data-side") === "right" ? -1 : 1;
  }));

  let width = 0, height = 0;
  let centers = [];
  let targetU = 0, curU = 0, lastK = -1, shownK = -1;
  let clock = 0, last = 0, raf = 0;
  let visible = true, lost = false, alive = true;
  const pointer = { x: 0, y: 0, tx: 0, ty: 0 };
  let frames = 0, slow = 0, adapted = 0;

  function measure() {
    centers = stops.map(el => {
      const r = el.getBoundingClientRect();
      return window.scrollY + r.top + r.height / 2;
    });
  }
  function size(force) {
    const w = window.innerWidth, h = window.innerHeight;
    if (!force && w === width && Math.abs(h - height) < 120) return;
    width = w; height = h;
    renderer.setPixelRatio(pr);
    renderer.setSize(w, h, false);
    world.resize(w, h);
    measure();
  }
  function scrollU() {
    const y = window.scrollY + window.innerHeight / 2;
    if (!centers.length || y <= centers[0]) return 0;
    for (let i = 1; i < centers.length; i++) {
      if (y <= centers[i]) return (i - 1 + (y - centers[i - 1]) / (centers[i] - centers[i - 1])) / STOPS;
    }
    return 1;
  }
  function markRail() {
    const k = clamp(Math.round(targetU * STOPS), 0, STOPS);
    if (k === lastK) return;
    lastK = k;
    railLinks.forEach(a => {
      if (Number(a.getAttribute("data-rail")) === k) a.setAttribute("aria-current", "step");
      else a.removeAttribute("aria-current");
    });
  }

  function draw(u, t, withPointer) {
    world.update(u, t, withPointer ? pointer : null);
    renderer.render(world.scene, world.camera);
  }
  function still() {
    const k = clamp(Math.round(targetU * STOPS), 0, STOPS);
    if (k === shownK) return;
    shownK = k;
    draw(k / STOPS, STILL_T, false);
  }
  function running() {
    return alive && !lost && !document.hidden && visible && !reduced.matches;
  }
  function frame(now) {
    raf = 0;
    if (!running()) return;
    const dt = Math.min(0.1, last ? (now - last) / 1000 : 0.016);
    last = now;
    clock += dt;
    curU = damp(curU, targetU, 4.5, dt);
    pointer.x = damp(pointer.x, pointer.tx, 3, dt);
    pointer.y = damp(pointer.y, pointer.ty, 3, dt);
    draw(curU, clock, true);
    // a weak GPU: take a quarter off the pixel ratio, twice at most
    frames++; if (dt > 0.032) slow++;
    if (frames === 90) {
      if (slow > 45 && pr > 1 && adapted < 2) { pr = Math.max(1, pr * 0.75); adapted++; size(true); }
      frames = 0; slow = 0;
    }
    raf = requestAnimationFrame(frame);
  }
  function kick() {
    if (reduced.matches) { size(false); still(); return; }
    if (!raf && running()) { last = 0; raf = requestAnimationFrame(frame); }
  }

  const onScroll = () => { targetU = scrollU(); markRail(); if (reduced.matches) still(); else kick(); };
  const onResize = () => { size(false); targetU = scrollU(); shownK = -1; if (reduced.matches) still(); else kick(); };
  const onVis = () => { if (document.hidden) { if (raf) { cancelAnimationFrame(raf); raf = 0; } } else kick(); };
  const onPointer = e => {
    if (e.pointerType !== "mouse") return;
    pointer.tx = (e.clientX / window.innerWidth - 0.5) * 2;
    pointer.ty = -(e.clientY / window.innerHeight - 0.5) * 2;
  };
  const onMotion = () => {
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    shownK = -1; targetU = scrollU(); curU = targetU;
    if (reduced.matches) still(); else kick();
  };
  const io = new IntersectionObserver(entries => {
    visible = entries.some(e => e.isIntersecting);
    root.classList.toggle("past", !visible);      // below the steps the rail has nothing to mark
    if (visible) kick(); else if (raf) { cancelAnimationFrame(raf); raf = 0; }
  });
  io.observe(sceneEl);

  function stop(release) {
    alive = false;
    if (raf) cancelAnimationFrame(raf);
    raf = 0;
    io.disconnect();
    window.removeEventListener("scroll", onScroll);
    window.removeEventListener("resize", onResize);
    window.removeEventListener("pointermove", onPointer);
    document.removeEventListener("visibilitychange", onVis);
    reduced.removeEventListener("change", onMotion);
    canvas.removeEventListener("webglcontextlost", onLost);
    canvas.removeEventListener("webglcontextrestored", onRestored);
    world.dispose();
    renderer.dispose();
    if (release) renderer.forceContextLoss();
    live = null;
  }
  function onLost(e) {
    e.preventDefault();                         // lets the browser give the context back
    lost = true;
    if (raf) { cancelAnimationFrame(raf); raf = 0; }
    setMode(false);
  }
  function onRestored() { stop(false); boot(); }

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize);
  window.addEventListener("pointermove", onPointer, { passive: true });
  document.addEventListener("visibilitychange", onVis);
  reduced.addEventListener("change", onMotion);
  canvas.addEventListener("webglcontextlost", onLost);
  canvas.addEventListener("webglcontextrestored", onRestored);
  live = { stop };

  size(true);
  targetU = scrollU(); curU = targetU;
  markRail();
  if (reduced.matches) still(); else { draw(curU, 0, false); kick(); }
  window.addEventListener("load", () => { if (alive) { measure(); targetU = scrollU(); onScroll(); } }, { once: true });
}

window.addEventListener("pagehide", e => { if (live) live.stop(true); if (!e.persisted) root.classList.remove("webgl"); });
window.addEventListener("pageshow", e => { if (e.persisted && !live) boot(); });
boot();
