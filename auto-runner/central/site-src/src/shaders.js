// Every shader is written here, with no #include (the build drops three's built-in shader library). Colours are
// display colours: ColorManagement is off and the renderer writes them as they are.

export const COMMON = /* glsl */`
uniform float uTime;
uniform float uFog;
uniform vec3 uFogColor;
float sm(float a, float b, float x){ float t = clamp((x - a) / (b - a), 0.0, 1.0); return t * t * (3.0 - 2.0 * t); }
float hash31(vec3 p){ p = fract(p * 0.1031); p += dot(p, p.zyx + 31.32); return fract((p.x + p.y) * p.z); }
float vnoise(vec3 x){
  vec3 i = floor(x); vec3 f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(hash31(i), hash31(i + vec3(1,0,0)), f.x), mix(hash31(i + vec3(0,1,0)), hash31(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(hash31(i + vec3(0,0,1)), hash31(i + vec3(1,0,1)), f.x), mix(hash31(i + vec3(0,1,1)), hash31(i + vec3(1,1,1)), f.x), f.y), f.z);
}
vec3 withFog(vec3 c, float dist){ float f = 1.0 - exp(-uFog * uFog * dist * dist); return mix(c, uFogColor, clamp(f, 0.0, 1.0)); }
// for light that is added on top (blending is additive): fade out with distance instead of turning fog-coloured
float fogLeft(float dist){ return exp(-uFog * uFog * dist * dist); }
// 1 inside one of the three worktree chambers (lanes at x = -9, 0, 9; z from -57 to -96)
float chamberMask(vec3 w){
  float lane = abs(mod(w.x + 13.5, 9.0) - 4.5);
  float inx = (1.0 - sm(3.0, 3.9, lane)) * (1.0 - sm(13.0, 14.0, abs(w.x)));
  float inz = (1.0 - sm(-57.0, -53.0, w.z)) * sm(-101.0, -96.0, w.z);
  return inx * inz;
}
`;

// terrainH(x, z) of terrain.js
const HEIGHT = /* glsl */`
float terrainH(float x, float z){
  float r = (z + 168.0) / 34.0;
  float ridge = 13.0 * exp(-r * r) * (0.75 + 0.25 * cos(x * 0.035));
  float mask = max(sm(-96.0, -124.0, z), sm(24.0, 46.0, abs(x)));
  float roll = (sin(x * 0.06 + z * 0.045) * sin(z * 0.037 - 1.0) * 1.1 + sin(x * 0.17) * 0.25) * mask;
  return ridge * sm(-80.0, -122.0, z) + roll;
}
`;

// ---------- stones: the queue field and the stones on their way to the cairn ----------
export const STONE_VERT = /* glsl */`
${COMMON}
attribute vec4 aData;            // seed, fall speed, roughness (1 rough .. 0 polished), amber (0..1)
uniform float uDrift;            // 1: the stone falls by itself (the queue field)
uniform vec3 uLantern;
varying vec3 vWorld;
varying vec3 vN;
varying vec3 vLocal;
varying vec4 vData;
mat3 rotAxis(vec3 a, float t){
  float s = sin(t); float c = cos(t); float o = 1.0 - c;
  return mat3(o*a.x*a.x + c,     o*a.x*a.y + a.z*s, o*a.z*a.x - a.y*s,
              o*a.x*a.y - a.z*s, o*a.y*a.y + c,     o*a.y*a.z + a.x*s,
              o*a.z*a.x + a.y*s, o*a.y*a.z - a.x*s, o*a.z*a.z + c);
}
void main(){
  mat3 R = mat3(instanceMatrix);
  vec3 center = instanceMatrix[3].xyz;
  float seed = aData.x;
  vec3 p = position;
  float lumps = vnoise(p * 1.25 + seed * 17.0) * 0.6 + vnoise(p * 2.9 + seed * 31.0) * 0.4;
  float disp = (lumps - 0.5) * 0.95 * aData.z + (vnoise(p * 0.8 + seed * 5.0) - 0.5) * 0.2;
  vec3 pd = p * (1.0 + disp);
  pd.y *= 0.72 + 0.2 * fract(seed * 7.3);
  if (uDrift > 0.5) {
    float H = 26.0;
    float y = mod(center.y - uTime * aData.y - seed * 13.0, H);
    float f = 1.0 - y / H;
    center.y = y + 0.5;
    center.z = mix(center.z, uLantern.z, 0.85 * f * f);
    center.x = center.x * mix(1.0, 0.5, f) + sin(uTime * 0.4 + seed * 40.0) * 0.5 * (1.0 - f);
    R = R * rotAxis(normalize(vec3(sin(seed * 91.0), 0.6, cos(seed * 53.0))), uTime * (0.2 + aData.y * 0.1) + seed * 6.28);
  }
  vec3 wp = center + R * pd;
  vWorld = wp;
  vN = normalize(R * normalize(p));
  vLocal = pd;
  vData = aData;
  gl_Position = projectionMatrix * viewMatrix * vec4(wp, 1.0);
}`;

export const STONE_FRAG = /* glsl */`
${COMMON}
uniform vec3 uMoon;
uniform vec3 uLantern;
uniform float uPulse;
varying vec3 vWorld;
varying vec3 vN;
varying vec3 vLocal;
varying vec4 vData;
void main(){
  vec3 V = normalize(cameraPosition - vWorld);
  vec3 Nf = normalize(cross(dFdx(vWorld), dFdy(vWorld)));
  if (dot(Nf, V) < 0.0) Nf = -Nf;
  vec3 Ns = normalize(vN);
  float rough = vData.z;
  vec3 N = normalize(mix(Ns, Nf, rough * 0.9));
  float speck = vnoise(vLocal * 7.0 + vData.x * 11.0);
  float vein = vnoise(vLocal * vec3(2.0, 9.0, 2.0) + vData.x * 3.0);
  vec3 dark = vec3(0.30, 0.29, 0.28);
  vec3 bone = vec3(0.93, 0.89, 0.79);
  vec3 base = mix(dark, bone, (1.0 - rough) * 0.92) * (0.78 + 0.34 * speck) * (0.9 + 0.2 * vein);
  vec3 moonCol = vec3(0.58, 0.64, 0.92);
  float diff = max(dot(N, uMoon), 0.0);
  vec3 light = vec3(0.17, 0.165, 0.21) * (0.7 + 0.3 * N.y) + moonCol * diff * 0.85;
  vec3 lp = vec3(clamp(vWorld.x, -16.0, 16.0), 0.6, uLantern.z);
  vec3 Lv = lp - vWorld;
  float ld = length(Lv);
  float att = 1.0 / (1.0 + ld * ld * 0.012);
  vec3 warm = vec3(1.0, 0.86, 0.62);
  light += warm * max(dot(N, Lv / ld), 0.0) * att * 1.9;
  float ch = chamberMask(vWorld);
  vec3 blue = vec3(0.36, 0.62, 1.0);
  light += blue * ch * (0.16 + 0.22 * max(N.y, 0.0));
  float fres = pow(1.0 - max(dot(N, V), 0.0), 3.0);
  vec3 H = normalize(uMoon + V);
  float gloss = 1.0 - rough;
  float spec = pow(max(dot(N, H), 0.0), mix(6.0, 70.0, gloss)) * mix(0.03, 0.6, gloss);
  vec3 col = base * light;
  col += moonCol * spec + warm * pow(max(dot(N, normalize(Lv / ld + V)), 0.0), mix(6.0, 60.0, gloss)) * gloss * att * 0.8;
  col += (warm * att * 0.5 + blue * ch * 0.7 + moonCol * 0.25) * fres;
  float amber = vData.w * (0.62 + 0.38 * uPulse);
  col += vec3(1.0, 0.69, 0.18) * amber * (0.5 + fres * 1.4 + speck * 0.3);
  gl_FragColor = vec4(withFog(col, length(cameraPosition - vWorld)), 1.0);
}`;

// ---------- the sky: gradient, a moon glow and a far ridge silhouette; it follows the camera ----------
export const SKY_VERT = /* glsl */`
varying vec3 vDir;
void main(){ vDir = position; gl_Position = projectionMatrix * viewMatrix * vec4(position + cameraPosition, 1.0); }`;

export const SKY_FRAG = /* glsl */`
${COMMON}
uniform vec3 uMoon;
uniform vec3 uMoonSky;
varying vec3 vDir;
void main(){
  vec3 d = normalize(vDir);
  float h = clamp(d.y, -0.2, 1.0);
  vec3 top = vec3(0.016, 0.02, 0.07);
  vec3 mid = vec3(0.05, 0.065, 0.19);
  vec3 hor = vec3(0.13, 0.15, 0.36);
  vec3 col = mix(hor, mid, sm(0.0, 0.22, h));
  col = mix(col, top, sm(0.18, 0.8, h));
  float m = max(dot(d, uMoonSky), 0.0);
  col += vec3(0.55, 0.62, 0.9) * (pow(m, 900.0) * 1.2 + pow(m, 40.0) * 0.1 + pow(m, 6.0) * 0.04);
  float far = 0.045 + 0.05 * vnoise(vec3(d.x * 5.0 + d.z * 3.0, 3.0, 0.0)) + 0.035 * vnoise(vec3(d.x * 14.0 + d.z * 9.0, 8.0, 1.0));
  float ridge = 1.0 - sm(far - 0.004, far + 0.004, d.y);
  col = mix(col, vec3(0.025, 0.03, 0.085), ridge * 0.95);
  gl_FragColor = vec4(col, 1.0);
}`;

// ---------- the ground ----------
export const TERRAIN_VERT = /* glsl */`
${COMMON}
${HEIGHT}
varying vec3 vWorld;
varying vec3 vN;
void main(){
  vec3 p = position;
  float h = terrainH(p.x, p.z);
  float e = 0.8;
  vec3 n = normalize(vec3(terrainH(p.x - e, p.z) - terrainH(p.x + e, p.z), 2.0 * e, terrainH(p.x, p.z - e) - terrainH(p.x, p.z + e)));
  vec3 w = vec3(p.x, h, p.z);
  vWorld = w; vN = n;
  gl_Position = projectionMatrix * viewMatrix * vec4(w, 1.0);
}`;

export const TERRAIN_FRAG = /* glsl */`
${COMMON}
uniform sampler2D uMap;
uniform vec3 uMoon;
uniform vec3 uLantern;
uniform float uGlow;
varying vec3 vWorld;
varying vec3 vN;
void main(){
  vec2 uv = vec2((vWorld.x + 120.0) / 240.0, (vWorld.z + 275.0) / 330.0);
  vec3 tex = texture2D(uMap, uv).rgb;
  float dist = length(cameraPosition - vWorld);
  // fine grit from the world position, so close ground stays sharp where the texture would blur
  float g1 = vnoise(vec3(vWorld.x * 9.0, vWorld.z * 9.0, 1.0));
  float g2 = vnoise(vec3(vWorld.x * 31.0, vWorld.z * 31.0, 5.0));
  float grit = 0.72 + 0.5 * g1 * 0.6 + 0.5 * g2 * 0.7;
  tex *= mix(grit, 1.0, sm(18.0, 60.0, dist));
  vec3 N = normalize(vN);
  float diff = max(dot(N, uMoon), 0.0);
  vec3 col = tex * (0.62 + diff * 1.2);
  vec3 lp = vec3(clamp(vWorld.x, -16.0, 16.0), 0.0, uLantern.z);
  float ld = length(lp - vWorld);
  col += vec3(1.0, 0.82, 0.55) * 0.11 * exp(-ld * ld * 0.012) * (0.5 + 0.5 * N.y);
  float ch = chamberMask(vec3(vWorld.x, 0.0, vWorld.z));
  float lane = abs(mod(vWorld.x + 13.5, 9.0) - 4.5);
  col += vec3(0.03, 0.07, 0.17) * ch * (0.5 + uGlow * 0.9) * (0.35 + 0.65 * exp(-pow(lane / 3.4, 6.0) * 1.5));
  col += vec3(0.25, 0.3, 0.55) * pow(1.0 - N.y, 2.0) * 0.25 * diff;
  gl_FragColor = vec4(withFog(col, length(cameraPosition - vWorld)), 1.0);
}`;

// ---------- chambers: thin cold-blue light on the edges, faint glass on the walls ----------
export const EDGE_VERT = /* glsl */`
varying float vZ;
varying vec3 vWorld;
void main(){ vec4 w = modelMatrix * vec4(position, 1.0); vWorld = w.xyz; vZ = w.z; gl_Position = projectionMatrix * viewMatrix * w; }`;

export const EDGE_FRAG = /* glsl */`
${COMMON}
uniform float uGlow;       // how awake the chambers are (0..1)
uniform float uHot;        // this lane is the one being looked at (0..1)
varying float vZ;
varying vec3 vWorld;
void main(){
  float run = pow(0.5 + 0.5 * sin(vZ * 0.16 - uTime * 1.3), 4.0);
  float a = (0.28 + 0.55 * uGlow) * (0.55 + 0.45 * run) + uHot * 0.35;
  vec3 col = vec3(0.34, 0.63, 1.0) * a;
  gl_FragColor = vec4(col * fogLeft(length(cameraPosition - vWorld)), 1.0);
}`;

export const GLASS_VERT = /* glsl */`
varying vec2 vUv;
varying vec3 vWorld;
void main(){ vUv = uv; vec4 w = modelMatrix * vec4(position, 1.0); vWorld = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }`;

export const GLASS_FRAG = /* glsl */`
${COMMON}
uniform float uGlow;
uniform float uHot;
varying vec2 vUv;
varying vec3 vWorld;
void main(){
  float e = min(min(vUv.x, 1.0 - vUv.x), min(vUv.y, 1.0 - vUv.y));
  float a = (0.02 + 0.09 * exp(-e * 22.0)) * (0.5 + uGlow) + uHot * 0.03;
  a *= 0.7 + 0.3 * sin(vWorld.z * 0.4 - uTime * 0.8);
  vec3 col = vec3(0.30, 0.58, 1.0);
  gl_FragColor = vec4(col * a * fogLeft(length(cameraPosition - vWorld)), a);
}`;

// the frame of light that sweeps across a stone while it is tested
export const SWEEP_FRAG = /* glsl */`
${COMMON}
uniform float uAlpha;
varying vec2 vUv;
varying vec3 vWorld;
void main(){
  vec2 q = abs(vUv - 0.5) * 2.0;
  float edge = max(q.x, q.y);
  float a = (0.05 + 0.75 * exp(-(1.0 - edge) * 12.0)) * uAlpha;
  vec3 col = vec3(0.62, 0.82, 1.0);
  gl_FragColor = vec4(col * a * fogLeft(length(cameraPosition - vWorld)), a);
}`;

// ---------- light points: lanterns, stars, glows ----------
export const POINTS_VERT = /* glsl */`
attribute float aSize;
attribute float aSeed;
uniform float uPx;           // pixels per world unit at distance 1 (lanterns) or the pixel ratio (stars)
uniform float uStar;         // 1: a star (screen-sized, twinkles, sits on the sky)
uniform float uTime;
varying float vSeed;
varying float vAlpha;
void main(){
  vSeed = aSeed;
  vec4 mv;
  if (uStar > 0.5) {
    mv = viewMatrix * vec4(position + cameraPosition, 1.0);
    gl_PointSize = aSize * uPx;
    vAlpha = 0.55 + 0.45 * sin(uTime * (0.6 + aSeed * 1.6) + aSeed * 40.0);
  } else {
    mv = viewMatrix * vec4(position, 1.0);
    gl_PointSize = aSize * uPx / max(-mv.z, 0.5);
    vAlpha = 0.9 + 0.1 * sin(uTime * 1.7 + aSeed * 30.0);
  }
  gl_Position = projectionMatrix * mv;
}`;

export const POINTS_FRAG = /* glsl */`
${COMMON}
uniform vec3 uColor;
uniform float uStar;
uniform float uAmount;
varying float vSeed;
varying float vAlpha;
void main(){
  vec2 c = gl_PointCoord - 0.5;
  float r2 = dot(c, c) * 4.0;
  float core = exp(-r2 * (uStar > 0.5 ? 9.0 : 22.0));
  float halo = exp(-r2 * 3.2) * (uStar > 0.5 ? 0.0 : 0.38);
  float a = (core + halo) * vAlpha * uAmount;
  if (a < 0.004) discard;
  vec3 tint = uStar > 0.5 ? mix(uColor, vec3(0.75, 0.82, 1.0), vSeed) : uColor;
  gl_FragColor = vec4(tint * a, a);
}`;

// the strip of warm light along the lantern line on the ground
export const POOL_VERT = /* glsl */`
varying vec2 vUv;
void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }`;

export const POOL_FRAG = /* glsl */`
${COMMON}
uniform float uAmount;
varying vec2 vUv;
void main(){
  vec2 q = (vUv - 0.5) * 2.0;
  float a = exp(-q.y * q.y * 7.0) * (1.0 - sm(0.55, 1.0, abs(q.x))) * 0.34 * uAmount;
  gl_FragColor = vec4(vec3(1.0, 0.82, 0.5) * a, a);
}`;

// the person who answers a blocker: dark bone, a rim of moonlight, and the lantern in their hand
export const FIGURE_FRAG = /* glsl */`
${COMMON}
uniform vec3 uColor;
uniform float uGlowAmount;
uniform float uMoonLit;
varying vec3 vWorld;
varying vec3 vN;
void main(){
  vec3 V = normalize(cameraPosition - vWorld);
  vec3 N = normalize(vN);
  float fres = pow(1.0 - max(dot(N, V), 0.0), 2.5);
  vec3 col = uColor * (0.25 + 0.5 * max(N.y, 0.0)) + vec3(0.5, 0.6, 1.0) * fres * 0.5 * uMoonLit;
  col += vec3(1.0, 0.85, 0.6) * uGlowAmount;
  gl_FragColor = vec4(withFog(col, length(cameraPosition - vWorld)), 1.0);
}`;

export const FIGURE_VERT = /* glsl */`
varying vec3 vWorld;
varying vec3 vN;
void main(){ vec4 w = modelMatrix * vec4(position, 1.0); vWorld = w.xyz; vN = normalize(mat3(modelMatrix) * normal); gl_Position = projectionMatrix * viewMatrix * w; }`;
