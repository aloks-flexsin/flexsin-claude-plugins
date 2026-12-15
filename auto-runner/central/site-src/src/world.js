// The trail as a three.js scene. Everything is procedural: instanced stones, a few thousand star points, line
// frames, one 2D-canvas texture for the ground. `update(u, t)` is a pure function of the scroll position `u`
// (0..1, station k sits at k/6) and the clock `t`, so a still frame at a station is the same every time.
import {
  AdditiveBlending, BackSide, BoxGeometry, BufferGeometry, CanvasTexture, CatmullRomCurve3, ConeGeometry, DoubleSide,
  Euler, Float32BufferAttribute, IcosahedronGeometry, InstancedBufferAttribute, InstancedMesh, LineSegments,
  LinearFilter, Matrix4, Mesh, Object3D, PerspectiveCamera, PlaneGeometry, Points, Quaternion, Scene, ShaderMaterial,
  SphereGeometry, Vector3,
} from "three";
import { clamp, lerp, rng, smooth } from "./util.js";
import { CAIRN, RIDGE_Z, X_MAX, X_MIN, Z_MAX, Z_MIN, terrainH, trailX } from "./terrain.js";
import * as S from "./shaders.js";

export const STOPS = 6;                                  // keyframes 0..6: hero, five stations, the wide shot
const LANES = [-9, 0, 9];
const LANTERN_Z = -48;
const CHAMBER_Z0 = -57, CHAMBER_Z1 = -96;

// camera position and the point it looks at, per keyframe
const KEYS = [
  { p: [7, 7.5, 20], t: [-3, 6.5, -30] },                // 0 hero: the field above the lantern line
  { p: [9, 6.0, -10], t: [0, 4.0, -44] },                // 1 queue
  { p: [-20, 7.5, -48], t: [0, 1.6, -78] },              // 2 worktree: three chambers from above and aside
  { p: [-17, 3.1, -64], t: [-9, 1.8, -75] },             // 3 tests: lane 0 close
  { p: [22, 4.4, -57], t: [9, 1.9, -72] },               // 4 blocker: lane 2
  { p: [-10, CAIRN.y + 3.4, -139], t: [CAIRN.x, CAIRN.y + 4.2, CAIRN.z] },   // 5 cairn
  { p: [36, 21, -108], t: [CAIRN.x - 4, CAIRN.y + 8, CAIRN.z - 6] },   // 6 the wide shot
];
const camCurve = new CatmullRomCurve3(KEYS.map(k => new Vector3(...k.p)), false, "centripetal");
const lookCurve = new CatmullRomCurve3(KEYS.map(k => new Vector3(...k.t)), false, "centripetal");

const V3 = (x, y, z) => new Vector3(x, y, z);
const MAP_W = 1024, MAP_H = 1408;

function groundTexture() {
  const canvas = document.createElement("canvas");
  canvas.width = MAP_W; canvas.height = MAP_H;
  const g = canvas.getContext("2d");
  const rnd = rng(7);
  const px = x => ((x - X_MIN) / (X_MAX - X_MIN)) * MAP_W;
  const py = z => ((Z_MAX - z) / (Z_MAX - Z_MIN)) * MAP_H;
  g.fillStyle = "#0b0d26"; g.fillRect(0, 0, MAP_W, MAP_H);
  for (let i = 0; i < 36000; i++) {                      // fine grit
    const a = 0.04 + rnd() * 0.08, l = rnd();           // one lightness per speck: the hue stays that of the ground
    g.fillStyle = "rgba(" + (90 + l * 70 | 0) + "," + (96 + l * 70 | 0) + "," + (140 + l * 70 | 0) + "," + a + ")";
    g.fillRect(rnd() * MAP_W, rnd() * MAP_H, 1 + rnd() * 2.4, 1 + rnd() * 2);
  }
  const trail = [];
  for (let z = Z_MAX; z >= Z_MIN; z -= 2) trail.push([px(trailX(z)), py(z)]);
  const stroke = (w, a) => {
    g.strokeStyle = "rgba(196,188,168," + a + ")"; g.lineWidth = w; g.lineCap = "round"; g.lineJoin = "round";
    g.beginPath(); trail.forEach((p, i) => (i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]))); g.stroke();
  };
  stroke(26, 0.05); stroke(16, 0.08); stroke(8, 0.14);     // worn limestone path, soft edges
  for (let i = 0; i < 2600; i++) {                         // pebbles along it, all the same warm bone, only lightness varies
    const p = trail[rnd() * trail.length | 0];
    const x = p[0] + (rnd() - 0.5) * 40, y = p[1] + (rnd() - 0.5) * 10;
    const l = 0.55 + rnd() * 0.45;
    g.fillStyle = "rgba(" + (190 * l | 0) + "," + (180 * l | 0) + "," + (155 * l | 0) + "," + (0.1 + rnd() * 0.16) + ")";
    g.beginPath(); g.ellipse(x, y, 0.8 + rnd() * 1.5, 0.6 + rnd() * 0.9, rnd() * 3, 0, 6.3); g.fill();
  }
  const tex = new CanvasTexture(canvas);
  tex.minFilter = LinearFilter; tex.magFilter = LinearFilter; tex.generateMipmaps = false;
  return tex;
}

// segments of a chamber's light frame: four long edges and a rib every few metres
function frameSegments(w, h, len, ribs) {
  const a = [];
  const seg = (x0, y0, z0, x1, y1, z1) => a.push(x0, y0, z0, x1, y1, z1);
  const hw = w / 2, hl = len / 2;
  for (const x of [-hw, hw]) for (const y of [0, h]) seg(x, y, -hl, x, y, hl);
  for (let i = 0; i <= ribs; i++) {
    const z = -hl + (len * i) / ribs;
    seg(-hw, 0, z, hw, 0, z); seg(hw, 0, z, hw, h, z); seg(hw, h, z, -hw, h, z); seg(-hw, h, z, -hw, 0, z);
  }
  return new Float32BufferAttribute(a, 3);
}

// piecewise smooth progress along a stone's path: anchors [[u, param], ...]
function along(anchors, u) {
  if (u <= anchors[0][0]) return anchors[0][1];
  for (let i = 1; i < anchors.length; i++) {
    const [u1, p1] = anchors[i], [u0, p0] = anchors[i - 1];
    if (u <= u1) {
      const t = clamp((u - u0) / (u1 - u0));
      return lerp(p0, p1, lerp(t, t * t * (3 - 2 * t), 0.55));
    }
  }
  return anchors[anchors.length - 1][1];
}

export function createWorld({ lite, narrow, dpr }) {
  const disposables = [];
  const own = o => (disposables.push(o), o);
  const scene = new Scene();
  const camera = new PerspectiveCamera(50, 1, 0.3, 700);

  // uniforms every material shares (one object each, so one assignment updates them all)
  const U = {
    uTime: { value: 0 }, uFog: { value: 0.0105 }, uFogColor: { value: V3(0.07, 0.085, 0.225) },
    uMoon: { value: V3(-0.4, 0.7, 0.5).normalize() }, uMoonSky: { value: V3(-0.5, 0.42, -0.75).normalize() },
    uLantern: { value: V3(0, 0.6, LANTERN_Z) }, uPulse: { value: 0.8 }, uGlow: { value: 0 },
  };
  const mat = (vertexShader, fragmentShader, uniforms = {}, extra = {}) =>
    own(new ShaderMaterial({ vertexShader, fragmentShader, uniforms: { ...U, ...uniforms }, ...extra }));
  const additive = { transparent: true, depthWrite: false, blending: AdditiveBlending, premultipliedAlpha: true };

  // ---- sky and stars
  const sky = new Mesh(own(new SphereGeometry(400, 32, 16)), mat(S.SKY_VERT, S.SKY_FRAG, {}, { side: BackSide, depthWrite: false }));
  sky.renderOrder = -10; sky.frustumCulled = false;
  scene.add(sky);

  const starCount = lite ? 650 : 1700;
  const rs = rng(99), sp = [], ss = [], sd = [];
  for (let i = 0; i < starCount; i++) {
    const y = Math.pow(rs(), 0.7), a = rs() * 6.2832, r = Math.sqrt(1 - y * y);
    sp.push(Math.cos(a) * r * 330, y * 330 - 8, Math.sin(a) * r * 330);
    ss.push(0.9 + Math.pow(rs(), 3) * 2.4); sd.push(rs());
  }
  const starGeo = own(new BufferGeometry());
  starGeo.setAttribute("position", new Float32BufferAttribute(sp, 3));
  starGeo.setAttribute("aSize", new Float32BufferAttribute(ss, 1));
  starGeo.setAttribute("aSeed", new Float32BufferAttribute(sd, 1));
  const starAmount = { value: 0.4 };
  const stars = new Points(starGeo, mat(S.POINTS_VERT, S.POINTS_FRAG, { uPx: { value: dpr }, uStar: { value: 1 }, uColor: { value: V3(0.95, 0.96, 1) }, uAmount: starAmount }, additive));
  stars.frustumCulled = false; stars.renderOrder = -9;
  scene.add(stars);

  // ---- the ground
  const groundMap = own(groundTexture());
  const tg = own(new PlaneGeometry(X_MAX - X_MIN, Z_MAX - Z_MIN, lite ? 60 : 110, lite ? 90 : 160));
  tg.rotateX(-Math.PI / 2); tg.translate(0, 0, (Z_MIN + Z_MAX) / 2);
  const terrain = new Mesh(tg, mat(S.TERRAIN_VERT, S.TERRAIN_FRAG, { uMap: { value: groundMap } }));
  terrain.frustumCulled = false;
  scene.add(terrain);

  // ---- the lantern line
  const lanternXs = [];
  for (let x = -16; x <= 16.01; x += 2.2) lanternXs.push(x);
  const lg = own(new BufferGeometry());
  lg.setAttribute("position", new Float32BufferAttribute(lanternXs.flatMap(x => [x, 0.55, LANTERN_Z]), 3));
  lg.setAttribute("aSize", new Float32BufferAttribute(lanternXs.map(() => 2.1), 1));
  lg.setAttribute("aSeed", new Float32BufferAttribute(lanternXs.map((_, i) => i * 0.37), 1));
  const pointScale = { value: 600 };
  const lanterns = new Points(lg, mat(S.POINTS_VERT, S.POINTS_FRAG, { uPx: pointScale, uStar: { value: 0 }, uColor: { value: V3(1, 0.86, 0.6) }, uAmount: { value: 1 } }, additive));
  lanterns.frustumCulled = false;
  scene.add(lanterns);
  const pg = own(new PlaneGeometry(38, 6)); pg.rotateX(-Math.PI / 2);
  const pool = new Mesh(pg, mat(S.POOL_VERT, S.POOL_FRAG, { uAmount: { value: 1 } }, additive));
  pool.position.set(0, 0.1, LANTERN_Z); pool.renderOrder = 1;
  scene.add(pool);

  // ---- the queue: rough stones falling toward the lantern line
  const fieldN = lite ? 190 : 470;
  const stoneGeo = own(new IcosahedronGeometry(1, lite ? 1 : 2));
  const heroGeo = own(new IcosahedronGeometry(1, lite ? 2 : 3));
  const fieldMat = mat(S.STONE_VERT, S.STONE_FRAG, { uDrift: { value: 1 } });
  const field = new InstancedMesh(stoneGeo, fieldMat, fieldN);
  field.frustumCulled = false;
  {
    const r = rng(2024), m = new Matrix4(), q = new Quaternion(), e = new Euler(), pos = new Vector3(), sc = new Vector3();
    const data = new Float32Array(fieldN * 4);
    for (let i = 0; i < fieldN; i++) {
      const s = 0.22 + Math.pow(r(), 2.2) * 0.85;
      pos.set((r() - 0.5) * 64, r() * 26, -8 - r() * 56);
      e.set(r() * 6, r() * 6, r() * 6); q.setFromEuler(e); sc.setScalar(s);
      m.compose(pos, q, sc); field.setMatrixAt(i, m);
      data.set([r() * 10, 0.35 + r() * 0.8, 0.82 + r() * 0.18, 0], i * 4);
    }
    stoneGeo.setAttribute("aData", new InstancedBufferAttribute(data, 4));
  }
  scene.add(field);

  // ---- three chambers, each its own lane
  const chambers = LANES.map((x, lane) => {
    const g = new Object3D();
    const len = CHAMBER_Z0 - CHAMBER_Z1, midZ = (CHAMBER_Z0 + CHAMBER_Z1) / 2;
    g.position.set(x, 0, midZ);
    const hot = { value: 0 };
    const eg = own(new BufferGeometry()); eg.setAttribute("position", frameSegments(7, 5, len, 6));
    const edges = new LineSegments(eg, mat(S.EDGE_VERT, S.EDGE_FRAG, { uHot: hot }, additive));
    edges.frustumCulled = false;
    const bg = own(new BoxGeometry(7, 5, len)); bg.translate(0, 2.5, 0);
    bg.setIndex(Array.from(bg.index.array).slice(0, 18));      // two walls and the roof: the ends stay open
    const glass = new Mesh(bg, mat(S.GLASS_VERT, S.GLASS_FRAG, { uHot: hot }, { ...additive, side: DoubleSide }));
    glass.frustumCulled = false; glass.renderOrder = 2;
    const sg = own(new PlaneGeometry(6.8, 4.9));
    const sweepAlpha = { value: 0 };
    const sweep = new Mesh(sg, mat(S.GLASS_VERT, S.SWEEP_FRAG, { uAlpha: sweepAlpha }, { ...additive, side: DoubleSide }));
    sweep.position.set(x, 2.5, midZ); sweep.renderOrder = 3; sweep.visible = false;
    g.add(edges, glass);
    scene.add(g, sweep);
    return { hot, sweep, sweepAlpha };
  });

  // ---- the stones that make the journey: lane L, wave w; their paths and timings
  const HERO_N = 9;
  const heroMat = mat(S.STONE_VERT, S.STONE_FRAG, { uDrift: { value: 0 } });
  const heroes = new InstancedMesh(heroGeo, heroMat, HERO_N);
  heroes.frustumCulled = false;
  const heroData = new Float32Array(HERO_N * 4);
  const dataAttr = new InstancedBufferAttribute(heroData, 4);
  heroGeo.setAttribute("aData", dataAttr);
  scene.add(heroes);

  const P_T = 2 / 6;                                         // the curve parameter of the test zone
  const BLOCKED = 2;                                         // lane 2, wave 0 is the stone that stops
  const U_HOLD = 0.585, U_RESUME = 0.755;
  const stones = [];
  for (let w = 0; w < 3; w++) for (let L = 0; L < 3; L++) {
    const i = w * 3 + L, x = LANES[L];
    const start = 0.26 + 0.012 * L + 0.045 * w;
    const mx = lerp(x, trailX(-130), 0.7);
    const pts = [V3(x + (w - 1) * 2.2, 0.8, LANTERN_Z + 0.6), V3(x, 1.4, -59), V3(x, 1.5, -74), V3(x, 1.4, -95),
      V3(mx, terrainH(mx, -130) + 1.2, -130), null, null];
    let anchors = [[start, 0], [start + 0.08, 1 / 6], [start + 0.24, P_T], [start + 0.30, 3 / 6], [start + 0.36, 4 / 6], [start + 0.40, 5 / 6], [start + 0.44, 1]];
    let hold = null;
    if (L === 2) {                                           // the blocked lane: the first stone stops, the others queue behind it
      const pH = 1 / 6 + (1 / 6) * [0.72, 0.42, 0.12][w];
      const reach = U_HOLD + 0.015 * w, resume = U_RESUME + 0.014 * w;
      hold = { p: pH };
      anchors = [[start, 0], [start + 0.08, 1 / 6], [reach, pH], [resume, pH], [resume + 0.05, P_T], [resume + 0.10, 3 / 6],
        [resume + 0.14, 4 / 6], [resume + 0.17, 5 / 6], [resume + 0.21, 1]];
    }
    stones.push({ i, L, w, pts, anchors, hold, seed: 0.13 + i * 0.173, curve: null, slot: null });
  }
  // the cairn: stones sorted by the time they arrive; the first to arrive is the biggest and lowest
  const order = stones.slice().sort((a, b) => b.anchors[b.anchors.length - 1][0] - a.anchors[a.anchors.length - 1][0]).reverse();
  let stackY = 0;
  const slots = order.map((s, rank) => {
    const r = 1.25 * Math.pow(0.88, rank), hh = r * 0.8;
    const slot = { r, x: CAIRN.x + (rank % 2 ? 0.1 : -0.12) * r, y: CAIRN.y + stackY + hh + 0.05, z: CAIRN.z + ((rank % 3) - 1) * 0.07 * r };
    stackY += hh * 1.85;
    s.slot = slot;
    return slot;
  });
  stones.forEach(s => {
    s.pts[5] = V3(s.slot.x, s.slot.y + 3.4 + s.slot.r, s.slot.z + 2.2);
    s.pts[6] = V3(s.slot.x, s.slot.y, s.slot.z);
    s.pts[4].y = terrainH(s.pts[4].x, s.pts[4].z) + 1.2;
    s.curve = new CatmullRomCurve3(s.pts, false, "centripetal");
    heroData.set([s.seed, 0, 1, 0], s.i * 4);
  });
  const holdAt = stones[BLOCKED].curve.getPoint(stones[BLOCKED].hold.p);

  // an amber glow behind the blocked stone, and the ember it leaves on the cairn
  const gg = own(new BufferGeometry());
  gg.setAttribute("position", new Float32BufferAttribute([0, 0, 0], 3));
  gg.setAttribute("aSize", new Float32BufferAttribute([7], 1));
  gg.setAttribute("aSeed", new Float32BufferAttribute([0.2], 1));
  const glowAmount = { value: 0 };
  const amberGlow = new Points(gg, mat(S.POINTS_VERT, S.POINTS_FRAG, { uPx: pointScale, uStar: { value: 0 }, uColor: { value: V3(1, 0.62, 0.14) }, uAmount: glowAmount }, additive));
  amberGlow.frustumCulled = false; amberGlow.renderOrder = 4;
  scene.add(amberGlow);

  // ---- the person who answers a blocker: a small figure with a lantern
  const figure = new Object3D();
  const figMat = mat(S.FIGURE_VERT, S.FIGURE_FRAG, { uColor: { value: V3(0.42, 0.44, 0.58) }, uGlowAmount: { value: 0 }, uMoonLit: { value: 1 } });
  const lampMat = mat(S.FIGURE_VERT, S.FIGURE_FRAG, { uColor: { value: V3(1, 0.9, 0.7) }, uGlowAmount: { value: 0.9 }, uMoonLit: { value: 0 } });
  const body = new Mesh(own(new ConeGeometry(0.5, 1.75, 10)), figMat); body.position.y = 0.88;
  const head = new Mesh(own(new SphereGeometry(0.2, 12, 8)), figMat); head.position.y = 1.95;
  const lamp = new Mesh(own(new SphereGeometry(0.11, 10, 8)), lampMat); lamp.position.set(0.62, 1.1, 0.12);
  const lg2 = own(new BufferGeometry());
  lg2.setAttribute("position", new Float32BufferAttribute([0.62, 1.1, 0.12], 3));
  lg2.setAttribute("aSize", new Float32BufferAttribute([2.2], 1));
  lg2.setAttribute("aSeed", new Float32BufferAttribute([0.5], 1));
  const lampGlow = { value: 0.8 };
  const lampPoint = new Points(lg2, mat(S.POINTS_VERT, S.POINTS_FRAG, { uPx: pointScale, uStar: { value: 0 }, uColor: { value: V3(1, 0.86, 0.6) }, uAmount: lampGlow }, additive));
  lampPoint.frustumCulled = false;
  figure.add(body, head, lamp, lampPoint);
  figure.visible = false;
  scene.add(figure);

  // ---- per-frame state
  const m4 = new Matrix4(), qt = new Quaternion(), eu = new Euler(), ps = new Vector3(), sc = new Vector3();
  const look = new Vector3(), pos = new Vector3(), right = new Vector3(), upv = new Vector3();
  let sides = new Array(STOPS + 1).fill(1);
  let aspect = 1, width = 1, height = 1;

  function updateStones(u, t) {
    const tmp = new Vector3();
    let ember = 0, emberPos = null;
    for (const s of stones) {
      const p = along(s.anchors, u);
      s.curve.getPoint(clamp(p), tmp);
      const settle = smooth(0.82, 1, p);
      const bob = (1 - smooth(0, 0.02, p)) * Math.sin(t * 1.1 + s.i * 1.7) * 0.1;
      ps.set(tmp.x, tmp.y + bob, tmp.z);
      const r = s.slot.r;
      eu.set(0.2 + s.seed * 2, s.seed * 6.2 + p * 3.2 * (1 - settle), 0.1 * s.seed * 4);
      qt.setFromEuler(eu); sc.setScalar(lerp(0.78 + 0.18 * s.seed, r, smooth(0.4, 1, p)));
      m4.compose(ps, qt, sc); heroes.setMatrixAt(s.i, m4);
      const rough = 1 - smooth(P_T - 0.03, P_T + 0.03, p);
      let amber = 0;
      if (s.i === BLOCKED) {
        amber = smooth(U_HOLD - 0.035, U_HOLD + 0.02, u) * (1 - smooth(U_RESUME, U_RESUME + 0.03, u));
        ember = smooth(U_RESUME, U_RESUME + 0.05, u) * 0.3;
        amber = Math.max(amber, ember);
        emberPos = ps.clone();
      }
      heroData[s.i * 4 + 2] = rough; heroData[s.i * 4 + 3] = amber;
      // the frame of light that sweeps the stone as it is tested
      const sw = smooth(P_T - 0.045, P_T + 0.045, p);
      const ch = chambers[s.L];
      if (sw > 0 && sw < 1) {
        ch.sweep.visible = true;
        ch.sweep.position.z = tmp.z + 4.2 - 8.4 * sw;
        ch.sweepAlpha.value = Math.sin(Math.PI * sw);
      }
    }
    heroes.instanceMatrix.needsUpdate = true;
    dataAttr.needsUpdate = true;
    return { emberPos, amberNow: heroData[BLOCKED * 4 + 3] };
  }

  function update(u, t, pointer) {
    U.uTime.value = t;
    const kk = u * STOPS, k0 = Math.floor(clamp(kk, 0, STOPS - 1e-6)), kf = kk - k0;
    // fog thins and stars come out toward the wide shot
    U.uFog.value = lerp(0.0105, 0.0058, smooth(0.8, 1, u));
    starAmount.value = lerp(0.35, 1, smooth(0.45, 1, u));
    U.uGlow.value = Math.min(1, smooth(0.1, 0.34, u) + 0.08) * (1 - 0.45 * smooth(0.8, 0.95, u));
    chambers[0].hot.value = Math.exp(-Math.pow((u - 0.5) / 0.07, 2));
    chambers[1].hot.value = Math.exp(-Math.pow((u - 0.58) / 0.07, 2)) * 0.6;
    chambers[2].hot.value = Math.exp(-Math.pow((u - 0.665) / 0.07, 2));
    for (const ch of chambers) { ch.sweep.visible = false; ch.sweepAlpha.value = 0; }

    const { emberPos, amberNow } = updateStones(u, t);
    const pulse = 0.5 + 0.5 * Math.sin(t * 1.55);
    U.uPulse.value = pulse;
    // the amber glow follows the blocked stone
    if (emberPos) amberGlow.position.copy(emberPos);
    glowAmount.value = amberNow * (0.35 + 0.65 * pulse) * 0.9;
    lanterns.material.uniforms.uAmount.value = 1 - 0.35 * smooth(0.3, 0.6, u);
    pool.material.uniforms.uAmount.value = 1 - 0.5 * smooth(0.3, 0.6, u);

    // the answer: someone walks up with a lantern, the stone's amber goes out, they leave
    const arrive = smooth(U_HOLD + 0.005, U_HOLD + 0.09, u), leave = smooth(U_RESUME + 0.02, U_RESUME + 0.09, u);
    const presence = smooth(U_HOLD, U_HOLD + 0.03, u) * (1 - smooth(U_RESUME + 0.06, U_RESUME + 0.1, u));
    figure.visible = presence > 0.01;
    figure.position.set(holdAt.x + lerp(15, 3.3, arrive) + leave * 12, 0, holdAt.z + 0.7);
    figure.scale.setScalar(Math.max(0.001, presence));
    figure.rotation.y = -1.2;
    lampMat.uniforms.uGlowAmount.value = 0.8 + 0.8 * Math.exp(-Math.pow((u - U_RESUME) / 0.012, 2));
    lampGlow.value = 0.7 + 0.8 * Math.exp(-Math.pow((u - U_RESUME) / 0.015, 2));

    // camera along the curve, a little parallax, the scene nudged to the side the text is not on
    camCurve.getPoint(u, pos); lookCurve.getPoint(u, look);
    camera.position.copy(pos);
    camera.lookAt(look);
    if (pointer) {
      right.setFromMatrixColumn(camera.matrixWorld, 0); upv.setFromMatrixColumn(camera.matrixWorld, 1);
      camera.position.addScaledVector(right, pointer.x * 0.9).addScaledVector(upv, pointer.y * 0.5);
      camera.lookAt(look);
    }
    const shift = aspect > 1.2 ? 0.17 * lerp(sides[k0], sides[Math.min(STOPS, k0 + 1)], smooth(0, 1, kf)) : 0;
    if (shift) camera.setViewOffset(width, height, -shift * width, 0, width, height); else camera.clearViewOffset();
    sky.position.copy(camera.position);
  }

  function resize(w, h, pixelRatio) {
    width = w; height = h; aspect = w / h;
    camera.aspect = aspect;
    camera.fov = aspect < 0.8 ? 66 : 50;
    camera.updateProjectionMatrix();
    pointScale.value = (h * pixelRatio) / (2 * Math.tan((camera.fov * Math.PI) / 360));
    stars.material.uniforms.uPx.value = pixelRatio;
  }

  function dispose() {
    for (const o of disposables) o.dispose();
    for (const m of [field, heroes]) m.dispose();
  }

  return { scene, camera, update, resize, dispose, setSides: s => { sides = s; } };
}

