// The ground the trail crosses: one analytic height function, written twice (here for placing stones, in
// shaders.js for the mesh), and the trail's centre line.
import { smooth } from "./util.js";

export const RIDGE_Z = -168;
export const X_MIN = -120, X_MAX = 120, Z_MIN = -275, Z_MAX = 55;

// The path (and the middle chamber) lie flat at the trail's centre; hills and the ridge rise away from it.
export function terrainH(x, z) {
  const r = (z - RIDGE_Z) / 34;
  const ridge = 13 * Math.exp(-r * r) * (0.75 + 0.25 * Math.cos(x * 0.035));
  const mask = Math.max(smooth(-96, -124, z), smooth(24, 46, Math.abs(x)));
  const roll = (Math.sin(x * 0.06 + z * 0.045) * Math.sin(z * 0.037 - 1.0) * 1.1 + Math.sin(x * 0.17) * 0.25) * mask;
  return ridge * smooth(-80, -122, z) + roll;
}

// x of the trail's centre line at depth z: straight through the chambers, a gentle S elsewhere.
export function trailX(z) {
  const outside = z > -45 ? z + 45 : z < -100 ? -100 - z : 0;
  return 8 * Math.sin(z * 0.035) * smooth(0, 25, outside);
}

export const CAIRN = { x: trailX(-168), z: -168 };
CAIRN.y = terrainH(CAIRN.x, CAIRN.z);
