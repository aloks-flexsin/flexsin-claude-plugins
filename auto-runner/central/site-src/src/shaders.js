// Every shader is written here, with no #include (the build drops three's built-in shader library). Colours are
// display colours: ColorManagement is off and the renderer writes them as they are.

// ---------- solid things: task blocks, trays, the gate ----------
export const SOLID_VERT = /* glsl */`
attribute vec3 aColor;
attribute vec4 aMark;            // what is drawn on the top face: text lines, pause bars, check mark (0..1 each); opacity
varying vec3 vN;
varying vec3 vColor;
varying vec4 vMark;
varying vec3 vLocal;
void main(){
  vec4 wp = instanceMatrix * vec4(position, 1.0);
  vec3 scale = vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
  vN = normalize(mat3(instanceMatrix) * (normal / (scale * scale)));
  vColor = aColor;
  vMark = aMark;
  vLocal = position;
  gl_Position = projectionMatrix * viewMatrix * wp;
}`;

export const SOLID_FRAG = /* glsl */`
uniform vec3 uFloor;
varying vec3 vN;
varying vec3 vColor;
varying vec4 vMark;
varying vec3 vLocal;
float seg(vec2 p, vec2 a, vec2 b){ vec2 pa = p - a; vec2 ba = b - a; return length(pa - ba * clamp(dot(pa, ba) / dot(ba, ba), 0.0, 1.0)); }
float ink(float d, float w){ float e = fwidth(d) + 0.0001; return 1.0 - smoothstep(w - e, w + e, d); }
void main(){
  vec3 N = normalize(vN);
  float key = max(dot(N, normalize(vec3(0.35, 0.86, 0.38))), 0.0);
  float light = 0.64 + 0.16 * (N.y * 0.5 + 0.5) + 0.25 * key;
  vec3 col = vColor * min(light, 1.04);
  float top = smoothstep(0.9, 0.99, N.y);
  vec2 p = vec2(vLocal.x, vLocal.z);
  float lines = max(ink(seg(p, vec2(-0.62, -0.28), vec2(0.5, -0.28)), 0.075), ink(seg(p, vec2(-0.62, 0.16), vec2(0.08, 0.16)), 0.075));
  float bars = max(ink(seg(p, vec2(-0.2, -0.3), vec2(-0.2, 0.3)), 0.1), ink(seg(p, vec2(0.2, -0.3), vec2(0.2, 0.3)), 0.1));
  float check = ink(min(seg(p, vec2(-0.38, 0.02), vec2(-0.1, 0.3)), seg(p, vec2(-0.1, 0.3), vec2(0.42, -0.3))), 0.095);
  col = mix(col, vec3(0.45, 0.55, 0.65), lines * vMark.x * top * 0.75);
  col = mix(col, vec3(0.063, 0.165, 0.263), bars * vMark.y * top);
  col = mix(col, vec3(1.0), check * vMark.z * top);
  gl_FragColor = vec4(mix(uFloor, col, vMark.w), 1.0);
}`;

// ---------- soft shadows: one flat quad per thing, a blurred box drawn in the shader ----------
export const SHADOW_VERT = /* glsl */`
attribute vec4 aShadow;          // half width, half depth, blur, strength
varying vec2 vP;
varying vec4 vS;
void main(){
  vec3 c = instanceMatrix[3].xyz;
  vec2 ext = aShadow.xy + aShadow.z * 1.5;
  vP = position.xz * 2.0 * ext;
  vS = aShadow;
  gl_Position = projectionMatrix * viewMatrix * vec4(c.x + vP.x, c.y, c.z + vP.y, 1.0);
}`;

export const SHADOW_FRAG = /* glsl */`
varying vec2 vP;
varying vec4 vS;
void main(){
  vec2 q = abs(vP) - vS.xy + vS.z * 0.4;
  float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0);
  float a = 1.0 - smoothstep(-vS.z * 0.6, vS.z * 1.3, d);
  gl_FragColor = vec4(0.063, 0.165, 0.263, a * a * vS.w);
}`;

// ---------- the floor: the page's own colour, three lanes and a ring around a task that waits ----------
export const FLOOR_VERT = /* glsl */`
varying vec3 vW;
void main(){ vW = (modelMatrix * vec4(position, 1.0)).xyz; gl_Position = projectionMatrix * viewMatrix * vec4(vW, 1.0); }`;

export const FLOOR_FRAG = /* glsl */`
uniform vec3 uFloor;
uniform vec3 uLanes;             // z of each lane
uniform vec2 uEnds;              // x where the lanes start and end
varying vec3 vW;
void main(){
  float lane = min(min(abs(vW.z - uLanes.x), abs(vW.z - uLanes.y)), abs(vW.z - uLanes.z));
  float fw = fwidth(vW.z) + 0.001;
  float along = smoothstep(uEnds.x, uEnds.x + 16.0, vW.x) * (1.0 - smoothstep(uEnds.y - 1.0, uEnds.y, vW.x));
  float strip = 1.0 - smoothstep(1.35 - fw, 1.35 + fw, lane);
  float edge = 1.0 - smoothstep(0.035, 0.035 + fw, abs(lane - 1.35));
  vec3 col = mix(uFloor, vec3(0.918, 0.941, 0.965), strip * along);
  col = mix(col, vec3(0.78, 0.84, 0.90), edge * along * 0.8);
  gl_FragColor = vec4(col, 1.0);
}`;

export const RING_FRAG = /* glsl */`
uniform float uAmount;
uniform float uTime;
varying vec3 vL;
void main(){
  vec2 q = abs(vL.xz) - vec2(1.35, 1.0);
  float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - 0.22;
  float w = fwidth(d) + 0.001;
  float line = 1.0 - smoothstep(0.05, 0.05 + w, abs(d));
  float breathe = 0.5 + 0.5 * sin(uTime * 1.4);
  float halo = (1.0 - smoothstep(0.0, 0.6, abs(d))) * (0.10 + 0.14 * breathe);
  gl_FragColor = vec4(0.976, 0.451, 0.086, max(line, halo) * uAmount);
}`;

export const LOCAL_VERT = /* glsl */`
varying vec3 vL;
void main(){ vL = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`;

// ---------- the test gate's light: a thin sheet, a little stronger while a task passes ----------
export const SHEET_FRAG = /* glsl */`
uniform float uAmount;
varying vec3 vL;
void main(){
  float y = clamp(vL.y + 0.5, 0.0, 1.0);
  gl_FragColor = vec4(0.09, 0.42, 0.604, (0.07 + 0.17 * uAmount) * mix(1.0, 0.45, y));
}`;
