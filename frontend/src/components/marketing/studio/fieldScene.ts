/**
 * The AYVID "market surface": a halftone field of points that reads as a live
 * price surface and follows the home page's story as you scroll.
 *
 *   progress 0 → hero     a calm surface that breathes like a quiet market
 *   progress 1 → shock    one company gives way: a crater, then ripples that
 *                         spread across everything that depends on it
 *   progress 2 → thesis   the surface stills and the exposure graph draws
 *                         itself one, two and three steps out from the shock
 *   progress 3 → release  the noise flattens and one rising line is left
 *
 * Custom shaders keep it to a few draw calls (surface points, graph lines,
 * graph nodes, the trend ribbon) plus a handful of label sprites, so it stays
 * smooth on laptop GPUs and phones.
 *
 * Three.js is loaded at runtime from a pinned CDN build instead of being
 * bundled, so the library never touches the rest of the site's JavaScript and
 * a failed load simply leaves the static gradient in place.
 */

const THREE_URL = "https://unpkg.com/three@0.160.0/build/three.module.js";

type Three = any;

let threePromise: Promise<Three> | null = null;
function loadThree(): Promise<Three> {
  if (!threePromise) {
    threePromise = import(/* webpackIgnore: true */ THREE_URL).catch((err: unknown) => {
      threePromise = null;
      throw err;
    });
  }
  return threePromise;
}

export interface FieldControl {
  /** Float "section index" driven by scroll: 0 hero, 1 shock, 2 thesis, 3 release. */
  progress: number;
  /** Flips true when the loader has finished; releases the rise-in. */
  started: boolean;
}

export interface FieldPointer {
  x: number;
  y: number;
  isDown: boolean;
}

export interface FieldHandle {
  dispose(): void;
}

/** Returns false when WebGL is not available, so callers can skip the scene. */
export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

// ── World layout ─────────────────────────────────────────────────────────
// The surface spans x ∈ [-W/2, W/2] and z ∈ [Z_FAR, Z_NEAR] on the y = 0 plane.
const W = 26;
const Z_FAR = -13;
const Z_NEAR = 4;
/** Where the shock lands: the crater, the ripples and the graph's root node. */
const ORIGIN = { x: -6.2, z: -2.4 };
/** Height of the exposure graph above the stilled surface. */
const GRAPH_Y = 0.34;
/** Seconds for one pulse to travel from the shock to the third tier. */
const CYCLE = 4.5;

const clamp01 = (x: number) => Math.min(1, Math.max(0, x));
const smooth = (a: number, b: number, x: number) => {
  const t = clamp01((x - a) / (b - a));
  return t * t * (3 - 2 * t);
};

/** Story weights for a given progress, shared by the loop and the first frame. */
function weights(p: number) {
  return {
    shock: smooth(0.45, 1.0, p) * (1 - smooth(1.5, 1.95, p)),
    graph: smooth(1.45, 2.0, p) * (1 - smooth(2.6, 3.0, p)),
    settle: smooth(2.6, 3.1, p),
    draw: smooth(2.75, 3.35, p),
  };
}

/** Deterministic PRNG so the graph is the same on every visit. */
function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** The settled "conviction" trend. Kept identical to trend() in the GLSL. */
const trend = (x: number) => 0.1 * x + 0.16 * Math.sin(x * 0.42 + 1.2);

const GLSL_COMMON = /* glsl */ `
  float sq(float x) { return x * x; }
  float trend(float x) { return 0.1 * x + 0.16 * sin(x * 0.42 + 1.2); }
  const vec3 C_LOW  = vec3(0.184, 0.412, 1.000); // #2F69FF
  const vec3 C_MID  = vec3(0.318, 0.459, 1.000); // #5175FF
  const vec3 C_HIGH = vec3(0.961, 0.969, 0.984); // #F5F7FB
  const vec3 C_ROSE = vec3(1.000, 0.302, 0.427); // #FF4D6D
  const vec3 C_LIME = vec3(0.843, 1.000, 0.353); // #D7FF5A
`;

// ── Surface ──────────────────────────────────────────────────────────────
const SURFACE_VERT = /* glsl */ `
  ${GLSL_COMMON}
  uniform float uTime;
  uniform float uIntro;
  uniform float uShock;
  uniform float uGraph;
  uniform float uSettle;
  uniform float uPixel;
  uniform float uSize;
  uniform vec2 uOrigin;
  uniform vec3 uPointer; // x, z on the plane; strength in .z
  varying vec3 vColor;
  varying float vAlpha;

  float terrain(vec2 p, float t) {
    float h = 0.42 * sin(p.x * 0.38 + t * 0.32) * cos(p.y * 0.52 - t * 0.21);
    h += 0.22 * sin((p.x + p.y) * 0.9 + t * 0.55);
    h += 0.09 * sin(p.x * 2.1 - t * 0.9) * sin(p.y * 1.7 + t * 0.6);
    return h;
  }

  void main() {
    vec2 p = position.xz;
    float t = uTime;
    float h = terrain(p, t);

    // The shock: a crater at the origin and two rings that keep spreading.
    float d = distance(p, uOrigin);
    float crater = exp(-d * d / 5.0);
    float r1 = mod(t * 3.4, 18.0);
    float r2 = mod(t * 3.4 + 9.0, 18.0);
    float ring = exp(-sq((d - r1) * 1.5)) * (1.0 - r1 / 18.0)
               + exp(-sq((d - r2) * 1.5)) * (1.0 - r2 / 18.0);
    float chop = 0.16 * sin(p.x * 3.7 + p.y * 2.3 + t * 5.0) * exp(-d * 0.22);
    h += uShock * (-1.9 * crater + 0.5 * ring + chop);

    // The thesis: the surface stills so the graph reads.
    h *= 1.0 - 0.82 * uGraph;

    // Release: the noise gives way to one rising trend.
    h = mix(h, trend(p.x) + 0.03 * sin(p.y * 1.3 + t * 0.4), uSettle);

    // A soft lens under the cursor.
    float dp = distance(p, uPointer.xy);
    float lens = exp(-dp * dp / 1.6) * uPointer.z;
    h += 0.5 * lens;

    // Rise-in after the loader, sweeping left to right.
    float k = clamp(uIntro * 1.8 - (p.x / ${W.toFixed(1)} + 0.5) * 0.8, 0.0, 1.0);
    k = k * k * (3.0 - 2.0 * k);

    vec4 mv = modelViewMatrix * vec4(p.x, mix(-2.2, h, k), p.y, 1.0);
    gl_Position = projectionMatrix * mv;

    float peak = smoothstep(-0.6, 0.7, h);
    gl_PointSize = uSize * uPixel * (0.55 + 1.05 * peak + 0.8 * lens) * (7.0 / -mv.z);

    vec3 col = mix(C_LOW, C_HIGH, peak);
    col = mix(col, C_ROSE, uShock * clamp(crater * 1.2 + ring * 0.8, 0.0, 1.0));
    col = mix(col, C_HIGH, lens * 0.6);
    vColor = col;

    float far = smoothstep(${Z_FAR.toFixed(1)}, -7.5, p.y);
    float near = 1.0 - smoothstep(2.6, ${Z_NEAR.toFixed(1)}, p.y);
    float side = 1.0 - smoothstep(9.0, 13.0, abs(p.x));
    vAlpha = far * near * side * k * (0.35 + 0.65 * peak) * (1.0 - 0.45 * uGraph);
  }
`;

const SURFACE_FRAG = /* glsl */ `
  varying vec3 vColor;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    float a = smoothstep(0.5, 0.32, d) * vAlpha;
    if (a < 0.01) discard;
    gl_FragColor = vec4(vColor, a);
  }
`;

// ── Exposure graph: edges ────────────────────────────────────────────────
const EDGE_VERT = /* glsl */ `
  attribute float aT;
  attribute float aStart;
  attribute float aKind;
  varying float vT;
  varying float vStart;
  varying float vKind;
  void main() {
    vT = aT;
    vStart = aStart;
    vKind = aKind;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const EDGE_FRAG = /* glsl */ `
  ${GLSL_COMMON}
  uniform float uTime;
  uniform float uGraph;
  varying float vT;
  varying float vStart;
  varying float vKind;
  void main() {
    float local = mod(uTime, ${CYCLE.toFixed(1)}) * 1.1;
    float s = local - vStart;
    float pulse = (1.0 - vKind) * exp(-sq((vT - s) * 6.0)) * step(-0.2, s) * step(s, 1.3);
    float reveal = clamp((uGraph * 3.4 - (vStart + vT)) * 8.0, 0.0, 1.0);
    float a = (mix(0.5, 0.2, vKind) + 0.9 * pulse) * reveal * min(1.0, uGraph * 1.5);
    if (a < 0.005) discard;
    gl_FragColor = vec4(mix(C_MID, C_LIME, pulse), a);
  }
`;

// ── Exposure graph: nodes ────────────────────────────────────────────────
const NODE_VERT = /* glsl */ `
  ${GLSL_COMMON}
  attribute float aTier;
  attribute float aRoot;
  uniform float uTime;
  uniform float uGraph;
  uniform float uPixel;
  varying float vFlash;
  varying float vRoot;
  varying float vAlpha;
  void main() {
    float local = mod(uTime, ${CYCLE.toFixed(1)}) * 1.1;
    vFlash = exp(-sq((local - aTier) * 3.0));
    vRoot = aRoot;
    vAlpha = clamp((uGraph * 3.4 - aTier) * 6.0, 0.0, 1.0) * min(1.0, uGraph * 1.5);
    vec4 mv = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mv;
    gl_PointSize = uPixel * mix(15.0, 26.0, aRoot) * (1.0 + 0.35 * vFlash) * (7.0 / -mv.z);
  }
`;

const NODE_FRAG = /* glsl */ `
  ${GLSL_COMMON}
  varying float vFlash;
  varying float vRoot;
  varying float vAlpha;
  void main() {
    float d = length(gl_PointCoord - 0.5);
    float core = smoothstep(0.2, 0.14, d);
    float ring = smoothstep(0.5, 0.44, d) * smoothstep(0.34, 0.4, d);
    vec3 col = mix(mix(C_HIGH, C_LIME, vFlash), C_ROSE, vRoot);
    float a = (core + ring * (0.45 + 0.55 * max(vFlash, vRoot))) * vAlpha;
    if (a < 0.01) discard;
    gl_FragColor = vec4(col, a);
  }
`;

// ── Conviction line ──────────────────────────────────────────────────────
const LINE_VERT = /* glsl */ `
  attribute float aT;
  varying float vT;
  void main() {
    vT = aT;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const LINE_FRAG = /* glsl */ `
  ${GLSL_COMMON}
  uniform float uDraw;
  varying float vT;
  void main() {
    float vis = 1.0 - smoothstep(uDraw - 0.004, uDraw, vT);
    float head = exp(-sq((vT - uDraw) * 40.0));
    float a = (vis * (0.55 + 0.45 * vT) + head * 0.6) * step(0.001, uDraw);
    if (a < 0.01) discard;
    gl_FragColor = vec4(mix(C_HIGH, C_LIME, 0.35 + 0.65 * vT), a);
  }
`;

const TIER1_LABELS = ["GOOGL", "AMZN", "DDOG", "CRWD", "NET"];

interface GraphNode {
  x: number;
  z: number;
  tier: number;
  label?: string;
}

function buildGraph() {
  const rand = mulberry32(2026);
  const nodes: GraphNode[] = [{ x: ORIGIN.x, z: ORIGIN.z, tier: 0, label: "MSFT" }];
  const tiers = [
    { n: 5, x: -2.3, z0: -6.4, z1: 1.6 },
    { n: 8, x: 1.7, z0: -8.6, z1: 2.4 },
    { n: 11, x: 5.8, z0: -10.4, z1: 2.8 },
  ];
  const byTier: GraphNode[][] = [[nodes[0]]];
  tiers.forEach((tier, ti) => {
    const row: GraphNode[] = [];
    for (let i = 0; i < tier.n; i++) {
      const f = tier.n === 1 ? 0.5 : i / (tier.n - 1);
      const node: GraphNode = {
        x: tier.x + (rand() - 0.5) * 1.6,
        z: tier.z0 + (tier.z1 - tier.z0) * f + (rand() - 0.5) * 0.7,
        tier: ti + 1,
        label: ti === 0 ? TIER1_LABELS[i] : undefined,
      };
      row.push(node);
      nodes.push(node);
    }
    byTier.push(row);
  });

  // Each company links to the nearest one or two in the tier before it
  // (supplier or customer, kind 0); neighbours in tier 1 compete (kind 1).
  const edges: { a: GraphNode; b: GraphNode; kind: number }[] = [];
  for (let t = 1; t < byTier.length; t++) {
    for (const b of byTier[t]) {
      const ranked = [...byTier[t - 1]].sort((p, q) => Math.abs(p.z - b.z) - Math.abs(q.z - b.z));
      edges.push({ a: ranked[0], b, kind: 0 });
      if (ranked[1] && rand() < 0.45) edges.push({ a: ranked[1], b, kind: 0 });
    }
  }
  const t1 = byTier[1];
  for (let i = 0; i + 1 < t1.length; i += 2) edges.push({ a: t1[i], b: t1[i + 1], kind: 1 });
  return { nodes, edges };
}

/** A small monospaced ticker label, drawn once to a canvas. */
function makeLabel(THREE: Three, text: string, root: boolean) {
  const cvs = document.createElement("canvas");
  const scale = 2;
  cvs.width = 160 * scale;
  cvs.height = 48 * scale;
  const ctx = cvs.getContext("2d");
  if (ctx) {
    ctx.scale(scale, scale);
    ctx.font = `600 20px ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillStyle = root ? "#FF8DA1" : "rgba(245,247,251,0.92)";
    ctx.fillText(text, 80, 24);
  }
  const tex = new THREE.CanvasTexture(cvs);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 4;
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false, depthTest: false, opacity: 0 });
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(1.25, 0.375, 1);
  return { sprite, mat, tex };
}

/** A soft lime glow for the head of the conviction line. */
function makeGlow(THREE: Three) {
  const cvs = document.createElement("canvas");
  cvs.width = cvs.height = 64;
  const ctx = cvs.getContext("2d");
  if (ctx) {
    const g = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
    g.addColorStop(0, "rgba(239,255,190,1)");
    g.addColorStop(0.25, "rgba(215,255,90,0.85)");
    g.addColorStop(1, "rgba(215,255,90,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 64, 64);
  }
  const tex = new THREE.CanvasTexture(cvs);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mat = new THREE.SpriteMaterial({
    map: tex,
    transparent: true,
    depthWrite: false,
    depthTest: false,
    blending: THREE.AdditiveBlending,
    opacity: 0,
  });
  const sprite = new THREE.Sprite(mat);
  sprite.scale.set(0.55, 0.55, 1);
  return { sprite, mat, tex };
}

export async function createField(opts: {
  canvas: HTMLCanvasElement;
  container: HTMLElement;
  control: FieldControl;
  pointer: FieldPointer;
  onReady: () => void;
  onStatus?: (status: string) => void;
}): Promise<FieldHandle> {
  const THREE = await loadThree();
  const { canvas, container, control, pointer, onReady } = opts;
  const report = opts.onStatus ?? (() => {});

  const small = Math.min(window.innerWidth, window.innerHeight) < 700;
  const maxDpr = small ? 1.5 : 2;

  // ── Renderer / camera ───────────────────────────────────────────────
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(35, container.clientWidth / Math.max(1, container.clientHeight), 0.1, 80);
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, maxDpr));
  renderer.setSize(container.clientWidth, container.clientHeight, false);
  renderer.debug.onShaderError = (gl: any, program: any, vs: any, fs: any) => {
    const log = (sh: any) => (gl.getShaderInfoLog(sh) || "").trim().slice(0, 300);
    report(`shader-error vs=[${log(vs)}] fs=[${log(fs)}] prog=[${(gl.getProgramInfoLog(program) || "").trim().slice(0, 200)}]`);
  };

  const disposables: { dispose(): void }[] = [];

  // ── Surface ─────────────────────────────────────────────────────────
  const COLS = small ? 150 : 240;
  const ROWS = small ? 110 : 150;
  const positions = new Float32Array(COLS * ROWS * 3);
  let i3 = 0;
  // Far rows first, so points draw back to front without sorting.
  for (let r = 0; r < ROWS; r++) {
    const z = Z_FAR + ((Z_NEAR - Z_FAR) * r) / (ROWS - 1);
    for (let c = 0; c < COLS; c++) {
      positions[i3++] = -W / 2 + (W * c) / (COLS - 1);
      positions[i3++] = 0;
      positions[i3++] = z;
    }
  }
  const surfaceGeo = new THREE.BufferGeometry();
  surfaceGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  surfaceGeo.boundingSphere = new THREE.Sphere(new THREE.Vector3(0, 0, -4), 40);
  const surfaceUniforms = {
    uTime: { value: 0 },
    uIntro: { value: 0 },
    uShock: { value: 0 },
    uGraph: { value: 0 },
    uSettle: { value: 0 },
    uPixel: { value: renderer.getPixelRatio() },
    uSize: { value: small ? 2.8 : 2.5 },
    uOrigin: { value: new THREE.Vector2(ORIGIN.x, ORIGIN.z) },
    uPointer: { value: new THREE.Vector3(99, 99, 0) },
  };
  const surfaceMat = new THREE.ShaderMaterial({
    vertexShader: SURFACE_VERT,
    fragmentShader: SURFACE_FRAG,
    uniforms: surfaceUniforms,
    transparent: true,
    depthWrite: false,
    depthTest: false,
  });
  const surface = new THREE.Points(surfaceGeo, surfaceMat);
  surface.renderOrder = 0;
  surface.frustumCulled = false;
  scene.add(surface);
  disposables.push(surfaceGeo, surfaceMat);

  // ── Exposure graph ──────────────────────────────────────────────────
  const { nodes, edges } = buildGraph();
  const edgePos = new Float32Array(edges.length * 6);
  const edgeT = new Float32Array(edges.length * 2);
  const edgeStart = new Float32Array(edges.length * 2);
  const edgeKind = new Float32Array(edges.length * 2);
  edges.forEach((e, k) => {
    edgePos.set([e.a.x, GRAPH_Y, e.a.z, e.b.x, GRAPH_Y, e.b.z], k * 6);
    edgeT.set([0, 1], k * 2);
    const start = e.kind === 1 ? 1 : e.a.tier;
    edgeStart.set([start, start], k * 2);
    edgeKind.set([e.kind, e.kind], k * 2);
  });
  const edgeGeo = new THREE.BufferGeometry();
  edgeGeo.setAttribute("position", new THREE.BufferAttribute(edgePos, 3));
  edgeGeo.setAttribute("aT", new THREE.BufferAttribute(edgeT, 1));
  edgeGeo.setAttribute("aStart", new THREE.BufferAttribute(edgeStart, 1));
  edgeGeo.setAttribute("aKind", new THREE.BufferAttribute(edgeKind, 1));
  const graphUniforms = { uTime: surfaceUniforms.uTime, uGraph: surfaceUniforms.uGraph, uPixel: surfaceUniforms.uPixel };
  const edgeMat = new THREE.ShaderMaterial({
    vertexShader: EDGE_VERT,
    fragmentShader: EDGE_FRAG,
    uniforms: graphUniforms,
    transparent: true,
    depthWrite: false,
    depthTest: false,
    blending: THREE.AdditiveBlending,
  });
  const edgeLines = new THREE.LineSegments(edgeGeo, edgeMat);
  edgeLines.renderOrder = 1;
  scene.add(edgeLines);
  disposables.push(edgeGeo, edgeMat);

  const nodePos = new Float32Array(nodes.length * 3);
  const nodeTier = new Float32Array(nodes.length);
  const nodeRoot = new Float32Array(nodes.length);
  nodes.forEach((n, k) => {
    nodePos.set([n.x, GRAPH_Y, n.z], k * 3);
    nodeTier[k] = n.tier;
    nodeRoot[k] = n.tier === 0 ? 1 : 0;
  });
  const nodeGeo = new THREE.BufferGeometry();
  nodeGeo.setAttribute("position", new THREE.BufferAttribute(nodePos, 3));
  nodeGeo.setAttribute("aTier", new THREE.BufferAttribute(nodeTier, 1));
  nodeGeo.setAttribute("aRoot", new THREE.BufferAttribute(nodeRoot, 1));
  const nodeMat = new THREE.ShaderMaterial({
    vertexShader: NODE_VERT,
    fragmentShader: NODE_FRAG,
    uniforms: graphUniforms,
    transparent: true,
    depthWrite: false,
    depthTest: false,
    blending: THREE.AdditiveBlending,
  });
  const nodePoints = new THREE.Points(nodeGeo, nodeMat);
  nodePoints.renderOrder = 2;
  scene.add(nodePoints);
  disposables.push(nodeGeo, nodeMat);

  const labels = nodes
    .filter((n) => n.label)
    .map((n) => {
      const l = makeLabel(THREE, n.label as string, n.tier === 0);
      l.sprite.position.set(n.x, GRAPH_Y + 0.42, n.z);
      l.sprite.renderOrder = 3;
      scene.add(l.sprite);
      disposables.push(l.mat, l.tex);
      return { ...l, tier: n.tier };
    });

  // ── Conviction line: a thin ribbon that draws itself left to right ─────
  const LINE_N = 220;
  const LINE_Z = -1.4;
  const HALF = 0.013;
  const X0 = -11;
  const X1 = 11;
  const lineY = (x: number) => trend(x) + 0.12 + 0.05 * Math.sin(x * 2.7) + 0.025 * Math.sin(x * 6.1 + 0.8);
  const linePos = new Float32Array(LINE_N * 2 * 3);
  const lineT = new Float32Array(LINE_N * 2);
  const lineIdx: number[] = [];
  for (let k = 0; k < LINE_N; k++) {
    const t = k / (LINE_N - 1);
    const x = X0 + (X1 - X0) * t;
    const y = lineY(x);
    linePos.set([x, y + HALF, LINE_Z, x, y - HALF, LINE_Z], k * 6);
    lineT.set([t, t], k * 2);
    if (k < LINE_N - 1) {
      const a = k * 2;
      lineIdx.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
    }
  }
  const lineGeo = new THREE.BufferGeometry();
  lineGeo.setAttribute("position", new THREE.BufferAttribute(linePos, 3));
  lineGeo.setAttribute("aT", new THREE.BufferAttribute(lineT, 1));
  lineGeo.setIndex(lineIdx);
  const lineUniforms = { uDraw: { value: 0 } };
  const lineMat = new THREE.ShaderMaterial({
    vertexShader: LINE_VERT,
    fragmentShader: LINE_FRAG,
    uniforms: lineUniforms,
    transparent: true,
    depthWrite: false,
    depthTest: false,
    side: THREE.DoubleSide,
    blending: THREE.AdditiveBlending,
  });
  const line = new THREE.Mesh(lineGeo, lineMat);
  line.renderOrder = 4;
  scene.add(line);
  disposables.push(lineGeo, lineMat);

  const glow = makeGlow(THREE);
  glow.sprite.renderOrder = 5;
  scene.add(glow.sprite);
  disposables.push(glow.mat, glow.tex);

  // ── Camera path ─────────────────────────────────────────────────────
  const V = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);
  const SHOTS = {
    base: { pos: V(0, 2.5, 9.2), look: V(0, 0.2, -2.5) },
    shock: { pos: V(-1.4, 1.8, 8.3), look: V(-3.6, -0.5, -2.6) },
    graph: { pos: V(0, 7.4, 6.2), look: V(-0.3, 0, -2.8) },
    settle: { pos: V(0, 2.3, 9.4), look: V(0, 0.7, -2) },
  };
  let distanceScale = 1;
  const shot = (w: ReturnType<typeof weights>, pos: Three, look: Three) => {
    look.copy(SHOTS.base.look).lerp(SHOTS.shock.look, w.shock).lerp(SHOTS.graph.look, w.graph).lerp(SHOTS.settle.look, w.settle);
    pos
      .copy(SHOTS.base.pos)
      .lerp(SHOTS.shock.pos, w.shock)
      .lerp(SHOTS.graph.pos, w.graph)
      .lerp(SHOTS.settle.pos, w.settle)
      .sub(look)
      .multiplyScalar(distanceScale)
      .add(look);
  };
  const camPos = new THREE.Vector3();
  const camLook = new THREE.Vector3();
  const tmpPos = new THREE.Vector3();
  const tmpLook = new THREE.Vector3();
  const parallax = new THREE.Vector2(0, 0);

  // ── Pointer → a point on the surface plane ──────────────────────────
  const raycaster = new THREE.Raycaster();
  const plane = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0);
  const hit = new THREE.Vector3();
  const ndc = new THREE.Vector2();
  const pointerXZ = new THREE.Vector2(99, 99);
  let pointerStrength = 0;

  // ── Resize ──────────────────────────────────────────────────────────
  const handleResize = () => {
    const w = container.clientWidth;
    const h = Math.max(1, container.clientHeight);
    const aspect = w / h;
    camera.aspect = aspect;
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, maxDpr));
    renderer.setSize(w, h, false);
    surfaceUniforms.uPixel.value = renderer.getPixelRatio();
    // Pull back on tall screens so the surface still fills the width.
    distanceScale = aspect < 0.8 ? 1.55 : aspect < 1.25 ? 1.25 : 1;
  };
  handleResize();
  const ro = new ResizeObserver(handleResize);
  ro.observe(container);

  // ── Loop ────────────────────────────────────────────────────────────
  let disposed = false;
  let raf = 0;
  let last = performance.now();
  let time = 0;
  let intro = 0;
  let p = control.progress;
  let asleep = false;
  let readySent = false;

  // Start the camera where the page already is (e.g. a reload mid-scroll).
  shot(weights(p), camPos, camLook);
  camera.position.copy(camPos);
  camera.lookAt(camLook);

  const frame = (now: number) => {
    if (disposed) return;
    raf = requestAnimationFrame(frame);
    const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;

    p += (control.progress - p) * (1 - Math.exp(-dt * 5));

    // Past the story the light page covers the canvas: stop drawing.
    if (p > 4.05 && readySent) {
      if (!asleep) {
        renderer.clear();
        asleep = true;
      }
      return;
    }
    asleep = false;

    time += dt;
    if (control.started) intro = Math.min(1, intro + dt / 2.4);

    const w = weights(p);
    surfaceUniforms.uTime.value = time;
    surfaceUniforms.uIntro.value = intro;
    surfaceUniforms.uShock.value = w.shock;
    surfaceUniforms.uGraph.value = w.graph;
    surfaceUniforms.uSettle.value = w.settle;
    lineUniforms.uDraw.value = w.draw;

    // Labels follow their tier's reveal, like the nodes they name.
    for (const l of labels) {
      l.mat.opacity = clamp01((w.graph * 3.4 - l.tier - 0.3) * 4) * Math.min(1, w.graph * 1.5);
    }

    // Head of the conviction line.
    const hx = X0 + (X1 - X0) * w.draw;
    glow.sprite.position.set(hx, lineY(hx), LINE_Z);
    glow.mat.opacity = w.draw <= 0.002 ? 0 : w.draw >= 0.999 ? 0.75 : 1;

    // Pointer: a lens follows the cursor across the surface.
    let target = 0;
    if (Math.abs(pointer.x) <= 1.5 && Math.abs(pointer.y) <= 1.5) {
      ndc.set(pointer.x, pointer.y);
      raycaster.setFromCamera(ndc, camera);
      if (raycaster.ray.intersectPlane(plane, hit)) {
        if (pointerStrength < 0.02) pointerXZ.set(hit.x, hit.z);
        const f = 1 - Math.exp(-dt * 10);
        pointerXZ.x += (hit.x - pointerXZ.x) * f;
        pointerXZ.y += (hit.z - pointerXZ.y) * f;
        target = 1 - 0.7 * w.settle;
      }
    }
    pointerStrength += (target - pointerStrength) * (1 - Math.exp(-dt * 4));
    surfaceUniforms.uPointer.value.set(pointerXZ.x, pointerXZ.y, pointerStrength);

    // Camera: blend the shots in story order, then add a little parallax.
    shot(w, tmpPos, tmpLook);
    const px = Math.abs(pointer.x) <= 1.5 ? pointer.x : 0;
    const py = Math.abs(pointer.y) <= 1.5 ? pointer.y : 0;
    const pf = 1 - Math.exp(-dt * 2);
    parallax.x += (px - parallax.x) * pf;
    parallax.y += (py - parallax.y) * pf;
    tmpPos.x += parallax.x * 0.45;
    tmpPos.y += parallax.y * 0.25;
    const ease = 1 - Math.exp(-dt * 6);
    camPos.lerp(tmpPos, ease);
    camLook.lerp(tmpLook, ease);
    camera.position.copy(camPos);
    camera.lookAt(camLook);

    renderer.render(scene, camera);

    if (!readySent) {
      readySent = true;
      onReady();
      const r = renderer.info.render;
      report(`ready calls=${r.calls} points=${r.points} lines=${r.lines} tris=${r.triangles} size=${canvas.width}x${canvas.height} started=${control.started}`);
    }
  };

  try {
    renderer.compile(scene, camera);
  } catch {
    /* compile is an optimisation; the first render compiles anyway */
  }
  raf = requestAnimationFrame(frame);

  return {
    dispose() {
      disposed = true;
      cancelAnimationFrame(raf);
      ro.disconnect();
      for (const d of disposables) d.dispose();
      renderer.dispose();
    },
  };
}
