/**
 * The AYVID "market surface": a halftone field of dots that reads as a live
 * price surface and follows the home page's story as you scroll.
 *
 *   progress 0 → hero     a calm surface that breathes like a quiet market
 *   progress 1 → shock    one company gives way: a crater, then ripples that
 *                         spread across everything that depends on it
 *   progress 2 → thesis   the surface stills and the exposure graph draws
 *                         itself one, two and three steps out from the shock
 *   progress 3 → release  the noise flattens and one rising line is left
 *
 * Drawn with the 2D canvas, projected by hand from a small 3D world. It needs
 * no WebGL and no third-party library, so it renders on every browser,
 * including the ones where WebGL is switched off or blocked.
 */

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

/** True when the browser can draw on a 2D canvas (practically always). */
export function canvasAvailable(): boolean {
  try {
    return !!document.createElement("canvas").getContext("2d");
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


// ── Conviction line ──────────────────────────────────────────────────────
const LINE_Z = -1.4;
const LINE_X0 = -11;
const LINE_X1 = 11;
const lineY = (x: number) => trend(x) + 0.12 + 0.05 * Math.sin(x * 2.7) + 0.025 * Math.sin(x * 6.1 + 0.8);
/** Default case for the graph: the companies one step out from the root. */
const DEFAULT_ROOT = "NVDA";
const DEFAULT_LABELS = ["TSM", "SMCI", "AMD", "AVGO", "MSFT"];

interface GraphNode {
  x: number;
  z: number;
  tier: number;
  label?: string;
}

function buildGraph(root: string, labels: string[]) {
  const rand = mulberry32(2026);
  const nodes: GraphNode[] = [{ x: ORIGIN.x, z: ORIGIN.z, tier: 0, label: root }];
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
        label: ti === 0 ? labels[i] : undefined,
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


// ── Palette ──────────────────────────────────────────────────────────────
type RGB = [number, number, number];
const C_LOW: RGB = [47, 105, 255]; // #2F69FF
const C_HIGH: RGB = [245, 247, 251]; // #F5F7FB
const C_ROSE: RGB = [255, 77, 109]; // #FF4D6D
const LIME = "#D7FF5A";
const PEAK_STEPS = 16;
const ROSE_STEPS = 8;
const mixc = (a: RGB, b: RGB, t: number): RGB => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const css = (c: RGB) => `rgb(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])})`;
/** palette[peak][rose]: dot colours, built once so the loop never makes strings. */
const PALETTE: string[][] = Array.from({ length: PEAK_STEPS }, (_, i) =>
  Array.from({ length: ROSE_STEPS }, (_, j) =>
    css(mixc(mixc(C_LOW, C_HIGH, i / (PEAK_STEPS - 1)), C_ROSE, j / (ROSE_STEPS - 1))),
  ),
);

const sq = (x: number) => x * x;
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

function terrain(x: number, z: number, t: number) {
  let h = 0.42 * Math.sin(x * 0.38 + t * 0.32) * Math.cos(z * 0.52 - t * 0.21);
  h += 0.22 * Math.sin((x + z) * 0.9 + t * 0.55);
  h += 0.09 * Math.sin(x * 2.1 - t * 0.9) * Math.sin(z * 1.7 + t * 0.6);
  return h;
}

type V3 = { x: number; y: number; z: number };
const v3 = (x: number, y: number, z: number): V3 => ({ x, y, z });
const SHOTS = {
  base: { pos: v3(0, 2.5, 9.2), look: v3(0, 0.2, -2.5) },
  shock: { pos: v3(-1.4, 1.8, 8.3), look: v3(-3.6, -0.5, -2.6) },
  graph: { pos: v3(0, 7.4, 6.2), look: v3(-0.3, 0, -2.8) },
  settle: { pos: v3(0, 2.3, 9.4), look: v3(0, 0.7, -2) },
};
const lerp3 = (out: V3, b: V3, t: number) => {
  out.x += (b.x - out.x) * t;
  out.y += (b.y - out.y) * t;
  out.z += (b.z - out.z) * t;
};

export async function createField(opts: {
  canvas: HTMLCanvasElement;
  container: HTMLElement;
  control: FieldControl;
  pointer: FieldPointer;
  onReady: () => void;
  reducedMotion?: boolean;
  /** The live case: root ticker and the (up to five) companies one step out. */
  graph?: { root: string; labels: string[] };
}): Promise<FieldHandle> {
  const { canvas, container, control, pointer, onReady } = opts;
  const still = !!opts.reducedMotion;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("2D canvas unavailable");

  let width = 1;
  let height = 1;
  let dpr = 1;
  let focal = 1;
  let distanceScale = 1;
  let small = false;
  let cols = 0;
  let rows = 0;
  let gx = new Float32Array(0);
  let gz = new Float32Array(0);

  const buildGrid = () => {
    cols = small ? 104 : 156;
    rows = small ? 70 : 88;
    gx = new Float32Array(cols);
    gz = new Float32Array(rows);
    for (let c = 0; c < cols; c++) gx[c] = -W / 2 + (W * c) / (cols - 1);
    // Far rows first, so nearer dots paint over farther ones.
    for (let r = 0; r < rows; r++) gz[r] = Z_FAR + ((Z_NEAR - Z_FAR) * r) / (rows - 1);
  };

  const handleResize = () => {
    width = Math.max(1, container.clientWidth);
    height = Math.max(1, container.clientHeight);
    const wasSmall = small;
    small = Math.min(width, height) < 700;
    dpr = Math.min(window.devicePixelRatio || 1, small ? 2 : 1.75);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    // 35° vertical field of view.
    focal = height / 2 / Math.tan((35 * Math.PI) / 360);
    const aspect = width / height;
    // Pull back on tall screens so the surface still fills the width.
    distanceScale = aspect < 0.8 ? 1.55 : aspect < 1.25 ? 1.25 : 1;
    if (!cols || wasSmall !== small) buildGrid();
  };
  handleResize();
  const ro = new ResizeObserver(handleResize);
  ro.observe(container);

  const { nodes, edges } = buildGraph(
    opts.graph?.root || DEFAULT_ROOT,
    opts.graph?.labels?.length ? opts.graph.labels.slice(0, 5) : DEFAULT_LABELS,
  );
  const nodeScreen = nodes.map(() => ({ x: 0, y: 0, z: 0 }));

  // Camera state.
  const camPos = v3(0, 0, 0);
  const camLook = v3(0, 0, 0);
  const tgtPos = v3(0, 0, 0);
  const tgtLook = v3(0, 0, 0);
  const shot = (w: ReturnType<typeof weights>, pos: V3, look: V3) => {
    Object.assign(look, SHOTS.base.look);
    lerp3(look, SHOTS.shock.look, w.shock);
    lerp3(look, SHOTS.graph.look, w.graph);
    lerp3(look, SHOTS.settle.look, w.settle);
    Object.assign(pos, SHOTS.base.pos);
    lerp3(pos, SHOTS.shock.pos, w.shock);
    lerp3(pos, SHOTS.graph.pos, w.graph);
    lerp3(pos, SHOTS.settle.pos, w.settle);
    pos.x = look.x + (pos.x - look.x) * distanceScale;
    pos.y = look.y + (pos.y - look.y) * distanceScale;
    pos.z = look.z + (pos.z - look.z) * distanceScale;
  };

  // Camera basis, refreshed each frame.
  let fx = 0, fy = 0, fz = -1, rx = 1, rz = 0, ux = 0, uy = 1, uz = 0;
  const basis = () => {
    fx = camLook.x - camPos.x;
    fy = camLook.y - camPos.y;
    fz = camLook.z - camPos.z;
    const fl = Math.hypot(fx, fy, fz) || 1;
    fx /= fl; fy /= fl; fz /= fl;
    // right = forward × up(0,1,0)
    rx = -fz; rz = fx;
    const rl = Math.hypot(rx, rz) || 1;
    rx /= rl; rz /= rl;
    // up = right × forward
    ux = -rz * fy;
    uy = rz * fx - rx * fz;
    uz = rx * fy;
  };
  /** Projects a world point; returns depth (≤ 0 when behind the camera). */
  const out = { x: 0, y: 0 };
  const project = (x: number, y: number, z: number) => {
    const dx = x - camPos.x, dy = y - camPos.y, dz = z - camPos.z;
    const zc = dx * fx + dy * fy + dz * fz;
    if (zc < 0.3) return 0;
    out.x = width / 2 + ((dx * rx + dz * rz) / zc) * focal;
    out.y = height / 2 - ((dx * ux + dy * uy + dz * uz) / zc) * focal;
    return zc;
  };

  let disposed = false;
  let raf = 0;
  let last = performance.now();
  let time = still ? 6 : 0;
  let intro = still ? 1 : 0;
  let p = control.progress;
  let asleep = false;
  let readySent = false;
  let parX = 0, parY = 0;
  let lensX = -1e4, lensY = -1e4, lensK = 0;

  shot(weights(p), camPos, camLook);

  const draw = (w: ReturnType<typeof weights>) => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    basis();

    // Crater glow under the shock.
    const oz = project(ORIGIN.x, -0.6, ORIGIN.z);
    if (w.shock > 0.01 && oz > 0) {
      const r = (5 / oz) * focal;
      const g = ctx.createRadialGradient(out.x, out.y, 0, out.x, out.y, r);
      g.addColorStop(0, `rgba(255,77,109,${0.32 * w.shock})`);
      g.addColorStop(1, "rgba(255,77,109,0)");
      ctx.globalAlpha = 1;
      ctx.fillStyle = g;
      ctx.fillRect(out.x - r, out.y - r, r * 2, r * 2);
    }

    // ── Surface ──
    const t = time;
    const r1 = (t * 3.4) % 18;
    const r2 = (t * 3.4 + 9) % 18;
    const flatten = 1 - 0.82 * w.graph;
    const dotWorld = small ? 0.044 : 0.036;
    // On the first screen the headline sits low: keep the dots quiet behind it.
    const textGuard = 1 - smooth(0.35, 0.85, p);
    const guardTop = height * (small ? 0.5 : 0.56);
    const guardBottom = height * 0.9;
    const lensR2 = sq(small ? 90 : 130);
    let lastStyle = "";
    for (let r = 0; r < rows; r++) {
      const z = gz[r];
      const far = smooth(Z_FAR, -7.5, z);
      const near = 1 - 0.85 * smooth(-1.2, Z_NEAR, z);
      const rowFade = far * near;
      if (rowFade < 0.01) continue;
      for (let c = 0; c < cols; c++) {
        const x = gx[c];
        let h = terrain(x, z, t);
        const d = Math.hypot(x - ORIGIN.x, z - ORIGIN.z);
        const crater = Math.exp((-d * d) / 5);
        let ring = 0;
        if (w.shock > 0.01) {
          ring = Math.exp(-sq((d - r1) * 1.5)) * (1 - r1 / 18) + Math.exp(-sq((d - r2) * 1.5)) * (1 - r2 / 18);
          const chop = 0.16 * Math.sin(x * 3.7 + z * 2.3 + t * 5) * Math.exp(-d * 0.22);
          h += w.shock * (-1.9 * crater + 0.5 * ring + chop);
        }
        h *= flatten;
        if (w.settle > 0) h = lerp(h, trend(x) + 0.03 * Math.sin(z * 1.3 + t * 0.4), w.settle);

        // Rise-in after the loader, sweeping left to right.
        let k = clamp01(intro * 1.8 - (x / W + 0.5) * 0.8);
        k = k * k * (3 - 2 * k);
        if (k <= 0.001) continue;

        const zc = project(x, lerp(-2.2, h, k), z);
        if (zc <= 0) continue;
        if (out.x < -10 || out.x > width + 10 || out.y < -10 || out.y > height + 10) continue;

        const peak = smooth(-0.6, 0.7, h);
        const side = 1 - smooth(9, 13, Math.abs(x));
        let alpha = rowFade * side * k * (0.35 + 0.65 * peak) * (1 - 0.45 * w.graph);
        let size = ((dotWorld * focal) / zc) * (0.45 + 1.15 * peak);
        let rose = w.shock * clamp01(crater * 1.2 + ring * 0.8);

        if (lensK > 0.01) {
          const l = Math.exp(-(sq(out.x - lensX) + sq(out.y - lensY)) / lensR2) * lensK;
          size *= 1 + 0.9 * l;
          alpha = Math.min(1, alpha + 0.35 * l);
          rose *= 1 - l;
        }
        if (textGuard > 0 && out.y > guardTop) {
          alpha *= 1 - 0.8 * textGuard * smooth(guardTop, guardBottom, out.y);
        }
        if (alpha < 0.03) continue;
        size = Math.min(size, small ? 5.5 : 6.5);
        if (size < 0.7) size = 0.7;

        const style = PALETTE[Math.round(peak * (PEAK_STEPS - 1))][Math.round(rose * (ROSE_STEPS - 1))];
        if (style !== lastStyle) {
          ctx.fillStyle = style;
          lastStyle = style;
        }
        ctx.globalAlpha = alpha > 1 ? 1 : alpha;
        ctx.fillRect(out.x - size / 2, out.y - size / 2, size, size);
      }
    }

    // ── Exposure graph ──
    if (w.graph > 0.01) {
      const local = (t % CYCLE) * 1.1;
      const show = Math.min(1, w.graph * 1.5);
      nodes.forEach((n, i) => {
        const zc = project(n.x, GRAPH_Y, n.z);
        nodeScreen[i].x = out.x;
        nodeScreen[i].y = out.y;
        nodeScreen[i].z = zc;
      });
      ctx.lineCap = "round";
      for (const e of edges) {
        const a = nodeScreen[nodes.indexOf(e.a)];
        const b = nodeScreen[nodes.indexOf(e.b)];
        if (a.z <= 0 || b.z <= 0) continue;
        const start = e.kind === 1 ? 1 : e.a.tier;
        const reveal = clamp01((w.graph * 3.4 - start) * 2.5);
        if (reveal <= 0) continue;
        const ex = a.x + (b.x - a.x) * reveal;
        const ey = a.y + (b.y - a.y) * reveal;
        ctx.globalAlpha = (e.kind === 1 ? 0.22 : 0.5) * show;
        ctx.strokeStyle = e.kind === 1 ? "#8EA6FF" : "#5175FF";
        ctx.lineWidth = e.kind === 1 ? 1 : 1.4;
        if (e.kind === 1) ctx.setLineDash([3, 5]);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(ex, ey);
        ctx.stroke();
        if (e.kind === 1) ctx.setLineDash([]);
        // A lime pulse travels each supply link, tier by tier.
        if (e.kind === 0 && !still) {
          const s = local - start;
          if (s > 0 && s < 1 && reveal >= 1) {
            const px = a.x + (b.x - a.x) * s;
            const py = a.y + (b.y - a.y) * s;
            const fade = Math.sin(Math.PI * s);
            ctx.globalAlpha = 0.95 * fade * show;
            ctx.fillStyle = LIME;
            ctx.shadowColor = LIME;
            ctx.shadowBlur = 12;
            ctx.beginPath();
            ctx.arc(px, py, 2.6, 0, Math.PI * 2);
            ctx.fill();
            ctx.shadowBlur = 0;
          }
        }
      }
      ctx.font = `600 ${small ? 10 : 11}px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace`;
      ctx.textAlign = "center";
      ctx.textBaseline = "bottom";
      nodes.forEach((n, i) => {
        const sp = nodeScreen[i];
        if (sp.z <= 0) return;
        const a = clamp01((w.graph * 3.4 - n.tier) * 3) * show;
        if (a <= 0) return;
        const root = n.tier === 0;
        const flash = still ? 0 : Math.exp(-sq((local - n.tier) * 3));
        const rad = (root ? 7 : 4.2) * (1 + 0.35 * flash);
        ctx.globalAlpha = a;
        ctx.fillStyle = root ? "#FF4D6D" : flash > 0.4 ? LIME : "#F5F7FB";
        if (root) {
          ctx.shadowColor = "#FF4D6D";
          ctx.shadowBlur = 18;
        }
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, rad * 0.55, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.strokeStyle = ctx.fillStyle;
        ctx.lineWidth = 1.2;
        ctx.globalAlpha = a * (0.45 + 0.55 * Math.max(flash, root ? 1 : 0));
        ctx.beginPath();
        ctx.arc(sp.x, sp.y, rad + 2.5, 0, Math.PI * 2);
        ctx.stroke();
        if (n.label) {
          ctx.globalAlpha = clamp01((w.graph * 3.4 - n.tier - 0.3) * 4) * show;
          ctx.fillStyle = root ? "#FF8DA1" : "rgba(245,247,251,0.92)";
          ctx.fillText(n.label, sp.x, sp.y - rad - 8);
        }
      });
    }

    // ── Conviction line ──
    if (w.draw > 0.002) {
      const N = 160;
      const upto = Math.max(1, Math.floor(N * w.draw));
      const grad = ctx.createLinearGradient(0, 0, width, 0);
      grad.addColorStop(0, "rgba(245,247,251,0.55)");
      grad.addColorStop(1, LIME);
      ctx.globalAlpha = 1;
      ctx.strokeStyle = grad;
      ctx.lineWidth = small ? 2 : 2.4;
      ctx.lineJoin = "round";
      ctx.shadowColor = "rgba(215,255,90,0.6)";
      ctx.shadowBlur = 10;
      ctx.beginPath();
      let hx = 0, hy = 0;
      for (let k = 0; k <= upto; k++) {
        const x = LINE_X0 + (LINE_X1 - LINE_X0) * (k / N);
        if (project(x, lineY(x), LINE_Z) <= 0) continue;
        if (k === 0) ctx.moveTo(out.x, out.y);
        else ctx.lineTo(out.x, out.y);
        hx = out.x;
        hy = out.y;
      }
      ctx.stroke();
      ctx.shadowBlur = 0;
      const g = ctx.createRadialGradient(hx, hy, 0, hx, hy, 22);
      g.addColorStop(0, "rgba(239,255,190,0.95)");
      g.addColorStop(0.3, "rgba(215,255,90,0.55)");
      g.addColorStop(1, "rgba(215,255,90,0)");
      ctx.fillStyle = g;
      ctx.globalAlpha = w.draw >= 0.999 ? 0.7 : 1;
      ctx.fillRect(hx - 22, hy - 22, 44, 44);
    }
    ctx.globalAlpha = 1;
  };

  const frame = (now: number) => {
    if (disposed) return;
    raf = requestAnimationFrame(frame);
    const dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = now;

    p += (control.progress - p) * (still ? 1 : 1 - Math.exp(-dt * 5));

    // Past the story the light page covers the canvas: stop drawing.
    if (p > 4.05 && readySent) {
      if (!asleep) {
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        asleep = true;
      }
      return;
    }
    asleep = false;

    if (!still) time += dt;
    if (control.started && !still) intro = Math.min(1, intro + dt / 2.4);
    const w = weights(p);

    // Pointer lens and a little parallax.
    const inside = Math.abs(pointer.x) <= 1 && Math.abs(pointer.y) <= 1;
    const sx = ((pointer.x + 1) / 2) * width;
    const sy = ((1 - pointer.y) / 2) * height;
    if (inside) {
      if (lensK < 0.02) {
        lensX = sx;
        lensY = sy;
      }
      const f = 1 - Math.exp(-dt * 10);
      lensX += (sx - lensX) * f;
      lensY += (sy - lensY) * f;
    }
    lensK += ((inside && !still ? 1 - 0.7 * w.settle : 0) - lensK) * (1 - Math.exp(-dt * 4));

    shot(w, tgtPos, tgtLook);
    const pf = 1 - Math.exp(-dt * 2);
    parX += ((inside ? pointer.x : 0) - parX) * pf;
    parY += ((inside ? pointer.y : 0) - parY) * pf;
    if (!still) {
      tgtPos.x += parX * 0.45;
      tgtPos.y += parY * 0.25;
    }
    const ease = still ? 1 : 1 - Math.exp(-dt * 6);
    lerp3(camPos, tgtPos, ease);
    lerp3(camLook, tgtLook, ease);

    draw(w);

    if (!readySent) {
      readySent = true;
      onReady();
    }
  };
  raf = requestAnimationFrame(frame);

  return {
    dispose() {
      disposed = true;
      cancelAnimationFrame(raf);
      ro.disconnect();
    },
  };
}
