/**
 * The AYVID "gravity field": ~96 physically shaded spheres that follow the
 * home page's story as you scroll.
 *
 *   progress 0 → hero      a calm, floating cluster
 *   progress 1 → the shock  gravity takes over and the field falls
 *   progress 2 → the thesis the spheres assemble into the A of AYVID
 *   progress 3 → release    the field rushes past the camera and is gone
 *
 * Physics, lighting and materials follow the studio brief verbatim; only the
 * target silhouette (the A mark instead of a heart) is AYVID's own.
 *
 * Three.js is loaded at runtime from a pinned CDN build instead of being
 * bundled, so the 600 kB library never touches the rest of the site's
 * JavaScript and a failed load simply leaves the static gradient in place.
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
  /** Flips true when the loader has finished; releases the fly-in. */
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

const HERO_COLOR = "#2F69FF";

/** Returns false when WebGL is not available, so callers can skip the scene. */
export function webglAvailable(): boolean {
  try {
    const c = document.createElement("canvas");
    return !!(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

export async function createField(opts: {
  canvas: HTMLCanvasElement;
  container: HTMLElement;
  control: FieldControl;
  pointer: FieldPointer;
  onReady: () => void;
}): Promise<FieldHandle> {
  const THREE = await loadThree();
  const { canvas, container, control, pointer: mousePos, onReady } = opts;
  const ballColor = HERO_COLOR;

  // ── Renderer / camera / lights ──────────────────────────────────────
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(38, container.clientWidth / container.clientHeight, 0.1, 100);
  camera.position.set(0, 0, 11);

  const renderer = new THREE.WebGLRenderer({
    canvas,
    antialias: true,
    alpha: true,
    powerPreference: "high-performance",
  });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.setSize(container.clientWidth, container.clientHeight, false);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.15;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;

  const isMobile = window.innerWidth < 768;

  const hemiLight = new THREE.HemisphereLight(0xffffff, new THREE.Color(ballColor), 1.6);
  scene.add(hemiLight);

  const keyLight = new THREE.DirectionalLight(0xffffff, 1.4);
  keyLight.position.set(-6, 10, 8);
  keyLight.castShadow = true;
  // Phones get a smaller shadow map; the shadows are soft enough that the
  // difference is invisible and it saves real GPU memory.
  const shadowSize = isMobile ? 1024 : 2048;
  keyLight.shadow.mapSize.width = shadowSize;
  keyLight.shadow.mapSize.height = shadowSize;
  keyLight.shadow.camera.near = 0.5;
  keyLight.shadow.camera.far = 30;
  keyLight.shadow.camera.left = -8;
  keyLight.shadow.camera.right = 8;
  keyLight.shadow.camera.top = 8;
  keyLight.shadow.camera.bottom = -8;
  keyLight.shadow.bias = -0.0003;
  keyLight.shadow.radius = 12.0;
  scene.add(keyLight);

  const rimLight = new THREE.DirectionalLight(0xffffff, 1.25);
  rimLight.position.set(8, 7, -8);
  scene.add(rimLight);

  const frontLight = new THREE.DirectionalLight(0xffffff, 0.4);
  frontLight.position.set(0, 0, 11);
  scene.add(frontLight);

  const sideBounceLight = new THREE.DirectionalLight(0xffffff, 0.3);
  sideBounceLight.position.set(-9, -2, 4);
  scene.add(sideBounceLight);

  // ── Viewport frustum bounds (the simulation box) ───────────────────
  let viewportWidth = 10;
  let viewportHeight = 6;
  const updateFrustumBounds = () => {
    const fovRad = THREE.MathUtils.degToRad(camera.fov);
    viewportHeight = 2 * Math.tan(fovRad / 2) * camera.position.z;
    viewportWidth = viewportHeight * (container.clientWidth / Math.max(1, container.clientHeight));
  };
  updateFrustumBounds();

  const ballCount = isMobile ? 54 : 96;

  // ── Palette ─────────────────────────────────────────────────────────
  const getDynamicColors = (baseColor: string) => {
    const hex = baseColor.toLowerCase();
    if (hex === "#e1fc03") {
      return {
        pastel: new THREE.Color("#FBFFE2"),
        light: new THREE.Color("#EFFE69"),
        medium: new THREE.Color("#E1FC03"),
        deep: new THREE.Color("#B1E200"),
        glass: new THREE.Color("#DCFF32"),
      };
    }
    if (hex === "#ffc5c2" || hex === "#ffa19e") {
      return {
        pastel: new THREE.Color("#FFF5F4"),
        light: new THREE.Color("#FFECEB"),
        medium: new THREE.Color("#FFA6B3"),
        deep: new THREE.Color("#FF4D6D"),
        glass: new THREE.Color("#FFA6B3"),
      };
    }
    if (hex === "#2f69ff") {
      return {
        pastel: new THREE.Color("#ECEFFF"),
        light: new THREE.Color("#A8C1FF"),
        medium: new THREE.Color("#2F69FF"),
        deep: new THREE.Color("#0A33BF"),
        glass: new THREE.Color("#4D80FF"),
      };
    }
    const c = new THREE.Color(baseColor);
    return {
      pastel: c.clone().offsetHSL(0, -0.15, 0.25),
      light: c.clone().offsetHSL(0, -0.05, 0.12),
      medium: c.clone(),
      deep: c.clone().offsetHSL(0.01, 0.1, -0.12),
      glass: c.clone(),
    };
  };

  type Role = "pastel" | "light" | "medium" | "deep" | "glass";
  const ROLES: Role[] = ["pastel", "light", "medium", "deep", "glass"];
  const palette = getDynamicColors(ballColor);
  // Scroll-driven palettes: hero cobalt → volt-lime (the shock) → rose-pink (the thesis).
  const palHero = palette;
  const palLime = getDynamicColors("#E1FC03");
  const palPink = getDynamicColors("#FFC5C2");
  const curPal: Record<Role, Three> = {
    pastel: new THREE.Color(),
    light: new THREE.Color(),
    medium: new THREE.Color(),
    deep: new THREE.Color(),
    glass: new THREE.Color(),
  };

  // The first few spheres form the point of the A, so they are always the
  // deepest matte tone: the point reads as one solid mark in every palette.
  const dotCount = isMobile ? 3 : 4;

  // ── Spheres ─────────────────────────────────────────────────────────
  interface Ball {
    id: number;
    radius: number;
    mass: number;
    position: Three;
    velocity: Three;
    meshGroup: Three;
    sphere: Three;
    material: Three;
    role: Role;
    isGlass: boolean;
    visualScale: number;
    shapeTarget: Three;
  }

  const sphereGeometry = new THREE.SphereGeometry(1, 48, 48);
  const balls: Ball[] = [];
  for (let i = 0; i < ballCount; i++) {
    let radius = 0.33;
    const rand = Math.random();
    if (rand < 0.3) radius = 0.27 + Math.random() * 0.12;
    else if (rand < 0.8) radius = 0.42 + Math.random() * 0.18;
    else radius = 0.66 + Math.random() * 0.21;

    const mass = Math.pow(radius, 3);
    const isDot = i < dotCount;
    const isGlass = !isDot && Math.random() < 0.22;
    let role: Role = "medium";
    let sphereMat: Three;

    if (isGlass) {
      sphereMat = new THREE.MeshPhysicalMaterial({
        color: palette.glass,
        roughness: 0.08,
        metalness: 0.0,
        clearcoat: 1.0,
        clearcoatRoughness: 0.03,
        transmission: 0.95,
        ior: 1.485,
        thickness: 2.2,
        specularColor: new THREE.Color("#ffffff"),
        specularIntensity: 1.0,
        attenuationColor: palette.pastel,
        attenuationDistance: 1.0,
        emissive: palette.glass,
        emissiveIntensity: 0.12,
        transparent: true,
      });
      role = "glass";
    } else {
      const colorRand = Math.random();
      if (isDot) role = "deep";
      else if (colorRand < 0.25) role = "pastel";
      else if (colorRand < 0.55) role = "light";
      else if (colorRand < 0.85) role = "medium";
      else role = "deep";
      const chosen = palette[role];
      sphereMat = new THREE.MeshPhysicalMaterial({
        color: chosen,
        roughness: 0.44,
        metalness: 0.0,
        clearcoat: 0.24,
        clearcoatRoughness: 0.35,
        emissive: chosen,
        emissiveIntensity: 0.08,
        transparent: true,
      });
    }

    const group = new THREE.Group();
    const sphereMesh = new THREE.Mesh(sphereGeometry, sphereMat);
    sphereMesh.scale.setScalar(radius);
    sphereMesh.castShadow = true;
    sphereMesh.receiveShadow = true;
    group.add(sphereMesh);
    scene.add(group);

    balls.push({
      id: i,
      radius,
      mass,
      position: new THREE.Vector3(0, 0, 0),
      velocity: new THREE.Vector3(),
      meshGroup: group,
      sphere: sphereMesh,
      material: sphereMat,
      role,
      isGlass,
      visualScale: radius,
      shapeTarget: new THREE.Vector3(),
    });
  }

  const meanRadius = balls.reduce((sum, b) => sum + b.radius, 0) / balls.length;
  let shapeScale = 1;

  // ── The A mark: the same geometry as the logo (scripts/brand/geo.py) ─
  // Unit glyph: height 1, width 0.86, two legs meeting at the apex; the
  // point sits between the legs at 36% of the height.
  const A_W = 0.86;
  const LEG_W = 0.185; // horizontal leg width (17-unit stroke on a 100-unit glyph)
  const legCenterX = (y: number) => (A_W / 2 - LEG_W / 2) * (1 - y); // y ∈ [0, 1], mirrored for the left leg
  const inLeg = (x: number, y: number) => y >= 0 && y <= 1 && Math.abs(Math.abs(x) - legCenterX(y)) <= LEG_W / 2;
  const DOT_Y = 0.36;
  const DOT_R = 0.58 * (legCenterX(DOT_Y) - LEG_W / 2);

  const assignShapeTargets = () => {
    const S = Math.min(viewportWidth * 0.3, viewportHeight * 0.27);
    const H = 2.45 * S; // the A is as tall as the brief's heart
    const baseY = -viewportHeight * 0.03 - H / 2;
    shapeScale = Math.max(0.3, Math.min(1, (S * 0.45) / 2.3 / meanRadius));
    for (let i = 0; i < balls.length; i++) {
      let x = 0;
      let y = 0;
      if (i < dotCount) {
        const a = Math.random() * Math.PI * 2;
        const r = Math.sqrt(Math.random()) * DOT_R * 0.7;
        x = Math.cos(a) * r;
        y = DOT_Y + Math.sin(a) * r;
      } else {
        let tries = 0;
        do {
          x = (Math.random() * 2 - 1) * (A_W / 2);
          y = Math.random();
          tries++;
        } while (!inLeg(x, y) && tries < 80);
      }
      balls[i].shapeTarget.set(x * H, y * H + baseY, (Math.random() - 0.5) * 0.35);
    }
  };
  assignShapeTargets();

  // ── Entrance scatter ────────────────────────────────────────────────
  const scatterFar = (withInwardVelocity: boolean) => {
    const R = Math.max(viewportWidth, viewportHeight) * 1.5;
    for (const b of balls) {
      const a = Math.random() * Math.PI * 2;
      const px = Math.cos(a) * R * 1.25;
      const py = Math.sin(a) * R * 0.85;
      const pz = (Math.random() - 0.5) * 4;
      b.position.set(px, py, pz);
      b.meshGroup.position.copy(b.position);
      if (withInwardVelocity) {
        b.velocity.set(-px, -py, -pz).normalize().multiplyScalar(0.08 + Math.random() * 0.05);
      } else {
        b.velocity.set(0, 0, 0);
      }
    }
  };
  scatterFar(false);

  // ── Simulation parameters & pointer projection ─────────────────────
  const params = {
    rebound: -0.3,
    mouseRepelForce: 0.05,
    mouseRepelRadius: 4.4,
    centerAttractForce: 0.0035,
    bounciness: 0.02,
  };

  const mouseProjVec = new THREE.Vector3();
  const mouseWorld3D = new THREE.Vector3();
  const updateMouse3D = () => {
    mouseProjVec.set(mousePos.x, mousePos.y, 0.5);
    mouseProjVec.unproject(camera);
    const dir = mouseProjVec.sub(camera.position).normalize();
    const distance = -camera.position.z / dir.z;
    mouseWorld3D.copy(camera.position).add(dir.multiplyScalar(distance));
  };

  const clamp01 = (v: number) => (v < 0 ? 0 : v > 1 ? 1 : v);
  const smoothstep = (a: number, b: number, x: number) => {
    const t = clamp01((x - a) / (b - a));
    return t * t * (3 - 2 * t);
  };
  const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
  const easeOutCubic = (t: number) => 1 - Math.pow(1 - t, 3);

  // ── The animation / physics loop ───────────────────────────────────
  let animationFrameId = 0;
  let disposed = false;
  const clock = new THREE.Clock();
  let localStarted = false;
  let entranceStart = 0;
  let reportedReady = false;
  let sleeping = false;

  const diffVec = new THREE.Vector3();
  const collideDiff = new THREE.Vector3();
  const relVel = new THREE.Vector3();
  const deltaPos = new THREE.Vector3();
  const rotAxis = new THREE.Vector3();
  const prevMouseWorld = new THREE.Vector3();
  let mouseSpeed = 0;

  const reportReady = () => {
    if (!reportedReady) {
      reportedReady = true;
      onReady();
    }
  };

  const simulateAndRender = () => {
    if (disposed) return;
    animationFrameId = requestAnimationFrame(simulateAndRender);

    const time = clock.getElapsedTime();
    updateMouse3D();

    if (control.started && !localStarted) {
      localStarted = true;
      entranceStart = time;
      scatterFar(true);
    }

    if (!localStarted) {
      renderer.render(scene, camera);
      reportReady();
      return;
    }

    const progress = control.progress;

    // Once every sphere has flown into the lens there is nothing to draw:
    // stop simulating until the visitor scrolls back up.
    if (progress > 3.75) {
      if (!sleeping) {
        sleeping = true;
        renderer.clear();
      }
      return;
    }
    sleeping = false;

    // --- mode blend factors ---
    const heroF = 1 - smoothstep(0.3, 0.8, progress);
    const dropRaw = smoothstep(0.4, 0.95, progress);
    const flyF = smoothstep(2.7, 3.45, progress);
    const shapeF = smoothstep(1.4, 2.05, progress) * (1 - smoothstep(2.55, 3.0, progress));
    const dropF = dropRaw * (1 - smoothstep(1.25, 1.75, progress));

    // --- scroll-driven palette morph: cobalt → volt-lime → rose-pink ---
    const bLime = smoothstep(0.55, 1.05, progress);
    const bPink = smoothstep(1.4, 1.95, progress);
    for (const role of ROLES) {
      curPal[role].copy(palHero[role]).lerp(palLime[role], bLime).lerp(palPink[role], bPink);
    }
    hemiLight.groundColor.copy(curPal.medium);

    const entranceT = easeOutCubic(clamp01((time - entranceStart) / 2.2));
    const attractionBoost = lerp(7.5, 1, entranceT);

    const isMouseInteracting = Math.abs(mousePos.x) < 0.99 || Math.abs(mousePos.y) < 0.99;

    mouseSpeed = isMouseInteracting ? mouseWorld3D.distanceTo(prevMouseWorld) : 0;
    if (mouseSpeed > 3) mouseSpeed = 3;
    prevMouseWorld.copy(mouseWorld3D);

    let damping = 0.91;
    damping = lerp(damping, 0.992, dropF);
    damping = lerp(damping, 0.9, shapeF);
    damping = lerp(damping, 0.985, flyF);

    const camZ = camera.position.z;
    const clusterActive = Math.max(heroF, entranceT < 1 ? 1 : 0);

    // 1. ACCELERATIONS
    for (let i = 0; i < balls.length; i++) {
      const b = balls[i];

      if (heroF > 0.01) {
        b.velocity.x += Math.sin(time * 0.4 + b.id * 1.5) * 0.0004 * b.radius * heroF;
        b.velocity.y += Math.cos(time * 0.5 + b.id * 1.2) * 0.0004 * b.radius * heroF;
        b.velocity.z += Math.sin(time * 0.35 + b.id) * 0.0001 * heroF;
      }

      const clusterStrength = params.centerAttractForce * attractionBoost * clusterActive;
      if (clusterStrength > 0.00001) {
        b.velocity.x += (0 - b.position.x) * clusterStrength * 0.38;
        b.velocity.y += (0 - b.position.y) * clusterStrength * 1.85;
        b.velocity.z += (0 - b.position.z) * clusterStrength * 1.8;
      }

      if (dropF > 0.001) {
        b.velocity.y -= 0.011 * dropF;
      }

      if (shapeF > 0.001) {
        const k = 0.06 * shapeF;
        b.velocity.x += (b.shapeTarget.x - b.position.x) * k;
        b.velocity.y += (b.shapeTarget.y - b.position.y) * k;
        b.velocity.z += (b.shapeTarget.z - b.position.z) * k;
      }

      if (flyF > 0.001) {
        const stagger = (b.id * 0.6180339887) % 1;
        const local = smoothstep(stagger * 0.55, stagger * 0.55 + 0.45, flyF);
        b.velocity.z += 0.05 * local;
        b.velocity.x += b.position.x * 0.006 * local;
        b.velocity.y += b.position.y * 0.006 * local;
      }

      if (isMouseInteracting) {
        diffVec.subVectors(b.position, mouseWorld3D);
        const rawDist = diffVec.length();
        const down = mousePos.isDown;
        const activeRepelRadius = down ? params.mouseRepelRadius * 1.4 : params.mouseRepelRadius;
        const activeRepelForce = down ? params.mouseRepelForce * 1.7 : params.mouseRepelForce;
        if (rawDist < activeRepelRadius && rawDist > 0.0001) {
          const ratio = rawDist / activeRepelRadius;
          const smoothFactor = 1.0 - ratio * ratio * (3.0 - 2.0 * ratio);
          const speedBoost = 1 + mouseSpeed * 3.2;
          const push = smoothFactor * activeRepelForce * speedBoost;
          diffVec.normalize();
          diffVec.z *= 0.12;
          diffVec.normalize();
          b.velocity.addScaledVector(diffVec, push);
        }
      }

      b.velocity.multiplyScalar(damping);
      b.position.addScaledVector(b.velocity, 1);

      const c = b.isGlass ? curPal.glass : curPal[b.role];
      b.material.color.copy(c);
      b.material.emissive.copy(c);

      b.material.opacity = flyF > 0.001 ? 1 - smoothstep(camZ - 2.6, camZ - 0.3, b.position.z) : 1;

      const targetVis = b.radius * (1 - (1 - shapeScale) * shapeF);
      b.visualScale += (targetVis - b.visualScale) * 0.12;
      b.sphere.scale.setScalar(b.visualScale);
    }

    // 2. PAIRWISE COLLISIONS (nearly off in shape mode so the A stays crisp)
    const collideScale = 0.28 * (1 - 0.93 * shapeF) * (1 - flyF);
    if (collideScale > 0.0001) {
      for (let step = 0; step < 4; step++) {
        for (let i = 0; i < balls.length; i++) {
          for (let j = i + 1; j < balls.length; j++) {
            const b1 = balls[i];
            const b2 = balls[j];
            collideDiff.subVectors(b2.position, b1.position);
            const dist = collideDiff.length();
            const minDist = b1.visualScale + b2.visualScale;
            if (dist < minDist && dist > 0.001) {
              const overlap = minDist - dist;
              collideDiff.multiplyScalar(1 / dist);
              const totalMass = b1.mass + b2.mass;
              const ratio1 = b2.mass / totalMass;
              const ratio2 = b1.mass / totalMass;
              b1.position.addScaledVector(collideDiff, -overlap * ratio1 * collideScale);
              b2.position.addScaledVector(collideDiff, overlap * ratio2 * collideScale);

              relVel.subVectors(b2.velocity, b1.velocity);
              const velAlongNormal = relVel.dot(collideDiff);
              if (velAlongNormal < -0.0001) {
                const impulse = (-(1 + params.bounciness) * velAlongNormal) / (1 / b1.mass + 1 / b2.mass);
                b1.velocity.addScaledVector(collideDiff, -impulse / b1.mass);
                b2.velocity.addScaledVector(collideDiff, impulse / b2.mass);
              }
            }
          }
        }
      }
    }

    // 3. VIEWPORT WALLS + BOUNCY FLOOR
    const borderPad = 0.2;
    const xBound = viewportWidth / 2 - borderPad;
    const topY = viewportHeight / 2 - 0.05;
    const floorY = -viewportHeight / 2 + 0.05;
    const zBound = 2.0;
    const restitution = 0.3 + 0.35 * dropF;
    const contain = flyF < 0.5;
    const zContain = flyF < 0.02;

    for (let i = 0; i < balls.length; i++) {
      const b = balls[i];
      const r = b.visualScale;

      if (contain) {
        if (b.position.x < -xBound - r) {
          b.position.x = -xBound - r;
          b.velocity.x *= params.rebound;
        } else if (b.position.x > xBound + r) {
          b.position.x = xBound + r;
          b.velocity.x *= params.rebound;
        }
        if (b.position.y - r < floorY) {
          b.position.y = floorY + r;
          if (b.velocity.y < 0) b.velocity.y = -b.velocity.y * restitution;
          if (dropF > 0.3) {
            b.velocity.x *= 0.86;
            b.velocity.z *= 0.86;
          }
        }
        if (b.position.y + r > topY) {
          b.position.y = topY - r;
          if (b.velocity.y > 0) b.velocity.y *= params.rebound;
        }
      }

      if (zContain) {
        if (b.position.z < -zBound) {
          b.position.z = -zBound;
          b.velocity.z *= params.rebound;
        } else if (b.position.z > zBound) {
          b.position.z = zBound;
          b.velocity.z *= params.rebound;
        }
      }

      deltaPos.copy(b.position).sub(b.meshGroup.position);
      if (deltaPos.lengthSq() > 0.000001) {
        rotAxis.set(deltaPos.y, -deltaPos.x, 0).normalize();
        const rotAngle = (deltaPos.length() / b.radius) * 0.95;
        b.meshGroup.rotateOnWorldAxis(rotAxis, rotAngle);
      }
      b.meshGroup.position.copy(b.position);
    }

    renderer.render(scene, camera);
    reportReady();
  };

  simulateAndRender();

  // ── Resize ──────────────────────────────────────────────────────────
  const handleResize = () => {
    const width = container.clientWidth;
    const height = container.clientHeight;
    if (!width || !height) return;
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    renderer.setSize(width, height, false);
    updateFrustumBounds();
    assignShapeTargets();
  };
  const ro = new ResizeObserver(handleResize);
  ro.observe(container);

  return {
    dispose() {
      disposed = true;
      cancelAnimationFrame(animationFrameId);
      ro.disconnect();
      for (const b of balls) b.material.dispose();
      sphereGeometry.dispose();
      renderer.dispose();
      renderer.forceContextLoss?.();
    },
  };
}
