"use client";

import { useEffect, useRef, useState } from "react";
import type { FieldControl, FieldHandle, FieldPointer } from "./fieldScene";
import { SEEN_KEY } from "./boot";

/**
 * Maps the scroll position to the story's "section index": 0 at the top of
 * the hero, 1 at the top of the shock section, and so on. Measured from the
 * real sections so the field stays in step with the copy on every screen.
 */
function readProgress(sections: HTMLElement[]): number {
  const y = window.scrollY;
  const vh = window.innerHeight || 1;
  if (sections.length < 4) return y / vh;
  const tops = sections.map((s) => s.getBoundingClientRect().top + y);
  const last = sections[sections.length - 1];
  const end = last.getBoundingClientRect().bottom + y;
  const edges = [...tops, end];
  for (let i = 0; i < sections.length; i++) {
    if (y < edges[i + 1]) return i + Math.max(0, (y - edges[i]) / Math.max(1, edges[i + 1] - edges[i]));
  }
  return sections.length + (y - end) / vh;
}

/**
 * The home page's stage: fixed gradient, the WebGL market surface, and the
 * pre-roll loader. The story sections themselves are server-rendered in
 * the page and marked with data-studio-section.
 */
export function StudioField() {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const control = useRef<FieldControl>({ progress: 0, started: false });
  const pointer = useRef<FieldPointer>({ x: 99, y: 99, isDown: false });
  const [stage, setStage] = useState(0);
  const [loader, setLoader] = useState<"on" | "leaving" | "off">("on");
  const [value, setValue] = useState(0);
  const [diag, setDiag] = useState("field: boot");
  const readyRef = useRef(false);

  // Scroll → progress and background stage.
  useEffect(() => {
    const sections = Array.from(document.querySelectorAll<HTMLElement>("[data-studio-section]"));
    let raf = 0;
    const update = () => {
      raf = 0;
      const p = readProgress(sections);
      control.current.progress = p;
      // Stage 3 is the light page; it switches only once that page covers the screen.
      setStage(p > 4.05 ? 3 : p > 1.55 ? 2 : p > 0.7 ? 1 : 0);
    };
    const onScroll = () => {
      if (!raf) raf = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
    };
  }, []);

  // Pointer → normalised device coordinates for the lens and parallax.
  useEffect(() => {
    const p = pointer.current;
    const onMove = (e: PointerEvent) => {
      p.x = (e.clientX / window.innerWidth) * 2 - 1;
      p.y = -(e.clientY / window.innerHeight) * 2 + 1;
    };
    const park = () => {
      p.x = 99;
      p.y = 99;
    };
    const onOut = (e: MouseEvent) => {
      if (!e.relatedTarget) park();
    };
    const down = () => (p.isDown = true);
    // A finger lifts off the glass: drop the lens where it was.
    const up = (e: PointerEvent) => {
      p.isDown = false;
      if (e.pointerType !== "mouse") park();
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("mouseout", onOut);
    window.addEventListener("pointerdown", down, { passive: true });
    window.addEventListener("pointerup", up, { passive: true });
    window.addEventListener("pointercancel", up, { passive: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("mouseout", onOut);
      window.removeEventListener("pointerdown", down);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
    };
  }, []);

  // The scene itself, plus the loader that waits for it.
  useEffect(() => {
    const root = document.documentElement;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const skipIntro = root.dataset.intro !== "pending";
    let handle: FieldHandle | null = null;
    let cancelled = false;
    const timers: number[] = [];

    const finish = () => {
      control.current.started = true;
      root.dataset.intro = "done";
      try {
        sessionStorage.setItem(SEEN_KEY, "1");
      } catch {
        /* private mode: the loader simply plays again next time */
      }
    };

    if (skipIntro) {
      setLoader("off");
      finish();
    }

    // Never hold the page hostage: if the scene is slow or fails, the loader
    // completes anyway and the page works on the plain gradient.
    timers.push(window.setTimeout(() => (readyRef.current = true), 4500));

    if (!reduced && containerRef.current && canvasRef.current) {
      import("./fieldScene")
        .then(({ createField, webglAvailable }) => {
          if (cancelled || !webglAvailable()) {
            setDiag(`field: ${cancelled ? "cancelled" : "no-webgl"}`);
            readyRef.current = true;
            return;
          }
          return createField({
            canvas: canvasRef.current!,
            container: containerRef.current!,
            control: control.current,
            pointer: pointer.current,
            onReady: () => (readyRef.current = true),
            onStatus: (st) => setDiag((d) => `${d} | ${st}`),
          }).then((h) => {
            if (cancelled) h.dispose();
            else handle = h;
          });
        })
        .catch((err: unknown) => {
          setDiag(`field: error ${String(err).slice(0, 200)}`);
          readyRef.current = true;
        });
    } else {
      readyRef.current = true;
    }

    // Loader progress: eases to 92% on its own, then to 100% once ready.
    let raf = 0;
    if (!skipIntro) {
      let v = 0;
      let last = performance.now();
      let leaving = false;
      const step = (now: number) => {
        const dt = Math.min(0.05, (now - last) / 1000);
        last = now;
        if (readyRef.current) {
          v += (100 - v) * 6 * dt;
          if (v >= 99.4) v = 100;
        } else {
          v += (92 - v) * 1.7 * dt;
        }
        setValue(v);
        if (v >= 99.9 && readyRef.current && !leaving) {
          leaving = true;
          timers.push(window.setTimeout(() => setLoader("leaving"), 140));
          timers.push(window.setTimeout(finish, 140 + 520));
          timers.push(window.setTimeout(() => setLoader("off"), 140 + 520 + 600));
          return;
        }
        raf = requestAnimationFrame(step);
      };
      raf = requestAnimationFrame(step);
    }

    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      timers.forEach((t) => window.clearTimeout(t));
      handle?.dispose();
      delete root.dataset.intro;
    };
  }, []);

  const pct = Math.min(100, Math.round(value));

  return (
    <>
      <div className="studio-bg studio-bg-story" data-stage={stage} aria-hidden>
        <i className="studio-bg-layer" data-layer="1" />
        <i className="studio-bg-layer" data-layer="2" />
        <i className="studio-bg-layer" data-layer="3" />
      </div>
      <p data-field-diag style={{ position: "fixed", left: 8, bottom: 8, zIndex: 200, fontSize: 10, color: "#fff", maxWidth: 900 }}>{diag}</p>
      <div ref={containerRef} className="studio-canvas" aria-hidden>
        <canvas ref={canvasRef} />
      </div>
      {loader !== "off" && (
        <div className={loader === "leaving" ? "studio-loader is-leaving" : "studio-loader"} role="status" aria-live="polite">
          <p className="studio-loader-status">{pct < 100 ? "Calibrating the field" : "Entering the market"}</p>
          <div className="studio-loader-track">
            <div className="studio-loader-fill" style={{ width: `${value}%` }} />
          </div>
          <p className="studio-loader-count">{String(pct).padStart(3, "0")}%</p>
        </div>
      )}
    </>
  );
}
