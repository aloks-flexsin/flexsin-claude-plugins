// The production line as a three.js scene: tasks wait in a queue, each is built in its own bay, all pass one test gate,
// one waits for a person's answer, and finished work is stacked at the end. Everything is procedural: rounded boxes,
// soft shadow quads and a floor. `update(u, t)` is a pure function of the scroll position `u` (0..1, stop k sits at k/6)
// and the clock `t`, so a still frame at a stop is the same every time.
import {
  CatmullRomCurve3, InstancedBufferAttribute, InstancedMesh, Matrix4, Mesh, PerspectiveCamera, PlaneGeometry,
  Quaternion, Scene, ShaderMaterial, Vector3,
} from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { clamp, lerp, smooth } from "./util.js";
import * as S from "./shaders.js";

export const STOPS = 6;                                  // keyframes 0..6: hero, five steps, the whole line
const LANES = [-4.4, 0, 4.4];
const BLOCK = [2.2, 0.8, 1.6];
const TRAY = 0.3;                                        // height of a bay's and the stack's base
const BAY_X = -4, GATE_X = 7.5, STACK_X = 20, QUEUE_X = -17, QUEUE_STEP = 3.1;
const FLOOR = [0.969, 0.976, 0.988];                     // #F7F9FC, the page's background (site.css --ground)
const IDLE = [0.855, 0.894, 0.933], DONE = [0.090, 0.420, 0.604], WAIT = [0.976, 0.451, 0.086];
const NAVY = [0.063, 0.165, 0.263], WHITE = [1, 1, 1];

// camera position and the point it looks at, per keyframe
const KEYS = [
  { p: [34, 22, 42], t: [10.5, 0, 0] },                    // 0 hero: bays, gate and stack at work
  { p: [-9, 12, 25], t: [-20, 0, 0] },                   // 1 queue
  { p: [7, 14, 24], t: [-4, 0, 0] },                     // 2 worktree: three bays
  { p: [22, 9.5, 20], t: [7.5, 1, 0] },                  // 3 tests: the gate
  { p: [5, 9, 20], t: [-4, 0.4, 3.4] },                  // 4 question: the bay that waits
  { p: [32, 10, 20], t: [19, 1, 0] },                    // 5 merge: the stack
  { p: [35, 26, 42], t: [11, 0, 0] },                    // 6 the whole line, done
];
const camCurve = new CatmullRomCurve3(KEYS.map(k => new Vector3(...k.p)), false, "centripetal");
const lookCurve = new CatmullRomCurve3(KEYS.map(k => new Vector3(...k.t)), false, "centripetal");

// When each task moves: [leaves the queue, in its bay, leaves the bay, at the gate, over the stack, set down].
// Row = wave, column = lane. The first task of the last lane stops at WAIT_FROM and goes on at WAIT_TO; the other lanes
// keep working meanwhile.
const WAIT_FROM = 0.57, WAIT_TO = 0.735;
const TIMES = [
  [[0.185, 0.27, 0.43, 0.49, 0.57, 0.60], [0.20, 0.285, 0.455, 0.515, 0.59, 0.62], [0.215, 0.30, 0.745, 0.79, 0.845, 0.865]],
  [[0.50, 0.58, 0.68, 0.72, 0.765, 0.785], [0.52, 0.60, 0.70, 0.74, 0.785, 0.805], [0.80, 0.84, 0.875, 0.90, 0.93, 0.945]],
  [[0.72, 0.775, 0.84, 0.865, 0.895, 0.91], [0.74, 0.795, 0.86, 0.885, 0.91, 0.925], [0.88, 0.91, 0.925, 0.94, 0.965, 0.98]],
];

// What the hero shows before the journey starts: work already in the bays, at the gate and on the stack. It fades while
// the camera turns to the queue. [x, layer or -1 on the floor, z, done]
const EARLIER = [[BAY_X, 0, 0, 0], [BAY_X, 0, 1, 0], [BAY_X, 0, 2, 0], [GATE_X + 4.2, -1, 0, 1], [GATE_X - 4.2, -1, 2, 0],
  [STACK_X, 0, 3, 1], [STACK_X, 0, 4, 1], [STACK_X, 0, 5, 1], [STACK_X, 1, 3, 1]];
const EARLIER_GONE = 0.15;

const mixed = (a, b, t) => [lerp(a[0], b[0], t), lerp(a[1], b[1], t), lerp(a[2], b[2], t)];

// position along [[u, x, y, z], ...]: eased between the points
function along(points, u, out) {
  const last = points[points.length - 1];
  if (u >= last[0]) return out.set(last[1], last[2], last[3]);
  let i = 1;
  while (i < points.length && u > points[i][0]) i++;
  const a = points[i - 1], b = points[i], t = clamp((u - a[0]) / (b[0] - a[0])), e = lerp(t, t * t * (3 - 2 * t), 0.7);
  return out.set(lerp(a[1], b[1], e), lerp(a[2], b[2], e), lerp(a[3], b[3], e));
}

export function createWorld({ lite }) {
  const disposables = [];
  const own = o => (disposables.push(o), o);
  const scene = new Scene();
  const camera = new PerspectiveCamera(30, 1, 1, 300);
  const U = { uFloor: { value: new Vector3(...FLOOR) }, uTime: { value: 0 } };
  const mat = (vertexShader, fragmentShader, uniforms = {}, extra = {}) =>
    own(new ShaderMaterial({ vertexShader, fragmentShader, uniforms: { ...U, ...uniforms }, ...extra }));
  const glass = { transparent: true, depthWrite: false };
  const m4 = new Matrix4(), q = new Quaternion(), pos = new Vector3(), scl = new Vector3(), one = new Vector3(1, 1, 1);

  // ---- the floor and its three lanes
  const fg = own(new PlaneGeometry(400, 300)); fg.rotateX(-Math.PI / 2);
  const floor = new Mesh(fg, mat(S.FLOOR_VERT, S.FLOOR_FRAG,
    { uLanes: { value: new Vector3(...LANES) }, uEnds: { value: { x: -54, y: STACK_X - 4 } } }));
  floor.renderOrder = -3;
  scene.add(floor);

  // ---- solid boxes, one instanced mesh per shape: `set` places one and gives it a colour and a mark
  const solids = (geometry, n) => {
    own(geometry);
    const color = new InstancedBufferAttribute(new Float32Array(n * 3), 3);
    const mark = new InstancedBufferAttribute(new Float32Array(n * 4), 4);
    geometry.setAttribute("aColor", color); geometry.setAttribute("aMark", mark);
    const mesh = own(new InstancedMesh(geometry, solidMat, n));
    mesh.frustumCulled = false;
    scene.add(mesh);
    return {
      set(i, p, c, marks, alpha = 1, s = one) {
        mesh.setMatrixAt(i, m4.compose(p, q, s));
        color.setXYZ(i, ...c); mark.setXYZW(i, ...marks, alpha);
      },
      flush() { mesh.instanceMatrix.needsUpdate = true; color.needsUpdate = true; mark.needsUpdate = true; },
    };
  };
  const solidMat = mat(S.SOLID_VERT, S.SOLID_FRAG);
  const round = lite ? 2 : 4;

  // ---- soft shadows
  const WAITING = lite ? 9 : 18, TASKS = 9;
  const E0 = TASKS + WAITING, shadowN = E0 + EARLIER.length + 7;
  const sg = own(new PlaneGeometry(1, 1)); sg.rotateX(-Math.PI / 2);
  const shadowData = new InstancedBufferAttribute(new Float32Array(shadowN * 4), 4);
  sg.setAttribute("aShadow", shadowData);
  const shadows = own(new InstancedMesh(sg, mat(S.SHADOW_VERT, S.SHADOW_FRAG, {}, glass), shadowN));
  shadows.frustumCulled = false; shadows.renderOrder = 1;
  scene.add(shadows);
  const shadow = (i, x, y, z, hw, hd, blur, strength) => {
    shadows.setMatrixAt(i, m4.makeTranslation(x, y, z)); shadowData.setXYZW(i, hw, hd, blur, strength);
  };

  // ---- the three bays, the base of the stack and the gate
  const noMark = [0, 0, 0];
  const bays = solids(new RoundedBoxGeometry(6.4, TRAY, 3.3, round, 0.14), 3);
  const rims = solids(new RoundedBoxGeometry(6.4, 0.62, 0.16, 2, 0.07), 6);
  LANES.forEach((z, i) => {
    bays.set(i, pos.set(BAY_X, TRAY / 2, z), WHITE, noMark);
    rims.set(i * 2, pos.set(BAY_X, 0.31, z - 1.6), [0.63, 0.78, 0.87], noMark);
    rims.set(i * 2 + 1, pos.set(BAY_X, 0.31, z + 1.6), [0.63, 0.78, 0.87], noMark);
    shadow(E0 + EARLIER.length + i, BAY_X + 0.2, 0.02, z + 0.2, 3.2, 1.65, 0.7, 0.2);
  });
  bays.flush(); rims.flush();
  const base = solids(new RoundedBoxGeometry(4.6, TRAY, 7.4, round, 0.14), 1);
  base.set(0, pos.set(STACK_X, TRAY / 2, 0), WHITE, noMark); base.flush();
  shadow(E0 + EARLIER.length + 3, STACK_X + 0.2, 0.02, 0.2, 2.3, 3.7, 0.9, 0.22);
  const posts = solids(new RoundedBoxGeometry(0.5, 3.6, 0.5, round, 0.1), 2);
  posts.set(0, pos.set(GATE_X, 1.8, -6.9), NAVY, noMark); posts.set(1, pos.set(GATE_X, 1.8, 6.9), NAVY, noMark); posts.flush();
  shadow(E0 + EARLIER.length + 4, GATE_X + 0.1, 0.02, -6.8, 0.25, 0.25, 0.5, 0.3);
  shadow(E0 + EARLIER.length + 5, GATE_X + 0.1, 0.02, 7.0, 0.25, 0.25, 0.5, 0.3);
  const beam = solids(new RoundedBoxGeometry(0.5, 0.5, 14.3, round, 0.1), 1);
  beam.set(0, pos.set(GATE_X, 3.6, 0), NAVY, noMark); beam.flush();
  const sheetAmount = { value: 0 };
  const sheetGeo = own(new PlaneGeometry(1, 1)); sheetGeo.rotateY(Math.PI / 2);
  const sheet = new Mesh(sheetGeo, mat(S.LOCAL_VERT, S.SHEET_FRAG, { uAmount: sheetAmount }, { ...glass, side: 2 }));
  sheet.position.set(GATE_X, 1.7, 0); sheet.scale.set(1, 3.4, 13.4); sheet.renderOrder = 3;
  scene.add(sheet);

  // ---- the tasks: nine that make the journey, and more that wait behind them
  const tasks = solids(new RoundedBoxGeometry(...BLOCK, round, 0.13), E0 + EARLIER.length);
  const onFloor = BLOCK[1] / 2 + 0.02, onTray = TRAY + BLOCK[1] / 2 + 0.01;
  for (let i = 0; i < WAITING; i++) {
    const row = 3 + Math.floor(i / 3), x = QUEUE_X - row * QUEUE_STEP, fade = 1 - smooth(4, 10, row);
    tasks.set(TASKS + i, pos.set(x, onFloor, LANES[i % 3]), IDLE, [1, 0, 0], fade);
    shadow(TASKS + i, x + 0.12, 0.03, LANES[i % 3] + 0.12, 1.1, 0.8, 0.5, 0.22 * fade);
  }
  const line = [];
  for (let w = 0; w < 3; w++) for (let L = 0; L < 3; L++) line.push({ i: w * 3 + L, L, w, at: TIMES[w][L] });
  line.slice().sort((a, b) => a.at[5] - b.at[5]).forEach((s, rank) => {       // the stack fills from the bottom
    const z = LANES[s.L], sx = STACK_X, sy = onTray + Math.floor(rank / 3) * (BLOCK[1] + 0.04), sz = ((rank % 3) - 1) * (BLOCK[2] + 0.14);
    const x0 = QUEUE_X - s.w * QUEUE_STEP, [out, bay, leave, gate, over, down] = s.at;
    s.layer = Math.floor(rank / 3);
    s.points = [[0, x0, onFloor, z], [out, x0, onFloor, z], [lerp(out, bay, 0.55), BAY_X - 4.8, onTray + 0.1, z], [bay, BAY_X, onTray, z],
      [leave, BAY_X, onTray, z], [lerp(leave, gate, 0.5), BAY_X + 5, onTray + 0.1, z], [gate, GATE_X, onFloor + 0.05, z],
      [lerp(gate, over, 0.5), GATE_X + 5.5, onFloor + 1.1, lerp(z, sz, 0.45)], [over, sx, sy + 1.5, sz], [down, sx, sy, sz]];
  });
  const WAITER = 2;                                          // wave 0, last lane

  // the ring around the task that waits, and the answer: a small navy tile with a check that comes to it
  const rg = own(new PlaneGeometry(6, 5)); rg.rotateX(-Math.PI / 2);
  const ringAmount = { value: 0 };
  const ring = new Mesh(rg, mat(S.LOCAL_VERT, S.RING_FRAG, { uAmount: ringAmount }, glass));
  ring.position.set(BAY_X, TRAY + 0.02, LANES[2]); ring.renderOrder = 2;
  scene.add(ring);
  const answer = solids(new RoundedBoxGeometry(1.3, 0.34, 1.1, round, 0.1), 1);

  let sides = new Array(STOPS + 1).fill(1);
  let aspect = 1, width = 1, height = 1;
  const at = new Vector3(), look = new Vector3(), eye = new Vector3(), right = new Vector3(), up = new Vector3();

  function update(u, t, pointer) {
    U.uTime.value = t;
    let passing = 0;
    const waiting = smooth(WAIT_FROM - 0.03, WAIT_FROM + 0.02, u) * (1 - smooth(WAIT_TO - 0.02, WAIT_TO + 0.005, u));
    for (const s of line) {
      along(s.points, u, at);
      const gate = s.at[3], done = smooth(GATE_X - 1.1, GATE_X + 1.1, at.x), held = s.i === WAITER ? waiting : 0;
      passing = Math.max(passing, 1 - smooth(0, 0.035, Math.abs(u - gate)));
      const color = mixed(mixed(IDLE, DONE, done), WAIT, held);
      tasks.set(s.i, at, color, [(1 - done) * (1 - held), held, done]);
      const ground = at.x > STACK_X - 2.6 || Math.abs(at.x - BAY_X) < 3.4 ? TRAY + 0.015 : 0.03;
      const lift = Math.max(0, at.y - BLOCK[1] / 2 - ground);
      const buried = s.layer ? 1 - smooth(s.at[4], s.at[5], u) : 1;
      shadow(s.i, at.x + 0.12 + lift * 0.2, ground, at.z + 0.12 + lift * 0.2, 1.1, 0.8, 0.5 + lift * 0.5, (0.24 / (1 + lift * 1.2)) * buried);
    }
    const early = 1 - smooth(0.05, EARLIER_GONE, u);
    EARLIER.forEach(([x, layer, lane, done], i) => {
      const z = lane < 3 ? LANES[lane] : (lane - 4) * (BLOCK[2] + 0.14), y = layer < 0 ? onFloor : onTray + layer * (BLOCK[1] + 0.04);
      tasks.set(E0 + i, at.set(x, y, z), done ? DONE : IDLE, [1 - done, 0, done], 1, scl.setScalar(Math.max(0.0001, early)));
      shadow(E0 + i, x + 0.12, layer < 0 ? 0.03 : TRAY + 0.015, z + 0.12, 1.1 * early, 0.8 * early, 0.5, layer > 0 ? 0 : 0.24 * early);
    });
    sheetAmount.value = passing;
    ringAmount.value = waiting;
    // the answer arrives while the task waits and is gone once it goes on
    const come = smooth(WAIT_FROM + 0.02, WAIT_FROM + 0.10, u), gone = smooth(WAIT_TO - 0.015, WAIT_TO + 0.01, u);
    const size = Math.max(0.0001, smooth(WAIT_FROM + 0.02, WAIT_FROM + 0.05, u) * (1 - gone));
    at.set(BAY_X + lerp(5.2, 2.35, come), TRAY + 0.5, LANES[2] + lerp(4.6, 0.1, come));
    answer.set(0, at, NAVY, [0, 0, 1], 1, scl.setScalar(size));
    shadow(shadowN - 1, at.x + 0.15, TRAY + 0.016, at.z + 0.15, 0.65 * size, 0.55 * size, 0.45, 0.2 * size);
    tasks.flush(); answer.flush();
    shadows.instanceMatrix.needsUpdate = true; shadowData.needsUpdate = true;

    // camera along the curve, a little parallax, the scene nudged to the side the text is not on (up, on a phone)
    const kk = u * STOPS, k0 = Math.floor(clamp(kk, 0, STOPS - 1e-6)), kf = kk - k0;
    camCurve.getPoint(u, eye); lookCurve.getPoint(u, look);
    camera.position.copy(eye);
    camera.lookAt(look);
    if (pointer) {
      right.setFromMatrixColumn(camera.matrixWorld, 0); up.setFromMatrixColumn(camera.matrixWorld, 1);
      camera.position.addScaledVector(right, pointer.x * 0.5).addScaledVector(up, pointer.y * 0.3);
      camera.lookAt(look);
    }
    const shift = aspect > 1.2 ? 0.2 * lerp(sides[k0], sides[Math.min(STOPS, k0 + 1)], smooth(0, 1, kf)) : 0;
    const rise = aspect < 0.8 ? 0.24 : 0;
    if (shift || rise) camera.setViewOffset(width, height, -shift * width, rise * height, width, height); else camera.clearViewOffset();
  }

  function resize(w, h) {
    width = w; height = h; aspect = w / h;
    camera.aspect = aspect;
    camera.fov = aspect < 0.8 ? 52 : aspect < 1.2 ? 40 : 30;
    camera.updateProjectionMatrix();
  }

  function dispose() { for (const o of disposables) o.dispose(); }

  return { scene, camera, update, resize, dispose, setSides: s => { sides = s; } };
}
