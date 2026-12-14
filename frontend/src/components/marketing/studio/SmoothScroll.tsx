"use client";

import { useEffect } from "react";

/**
 * A weighty, Lenis-style glide for mouse-wheel scrolling: the wheel moves a
 * target and each frame the page eases toward it (lerp 0.09). Keyboard,
 * touch, scrollbar dragging and anchor jumps stay native. Off for
 * reduced-motion visitors, pinch-zoom (ctrl + wheel), and wheels over any
 * element that scrolls on its own.
 */
export function SmoothScroll() {
  useEffect(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const LERP = 0.09;
    let target = window.scrollY;
    let current = window.scrollY;
    let lastSet = -1;
    let raf = 0;
    let running = false;

    const maxScroll = () => Math.max(0, document.documentElement.scrollHeight - window.innerHeight);

    const scrollsItself = (e: WheelEvent) => {
      for (const node of e.composedPath()) {
        if (!(node instanceof HTMLElement) || node === document.body || node === document.documentElement) continue;
        const { overflowY } = getComputedStyle(node);
        if ((overflowY === "auto" || overflowY === "scroll") && node.scrollHeight > node.clientHeight + 1) return true;
        if (node.tagName === "TEXTAREA" || node.tagName === "SELECT") return true;
      }
      return false;
    };

    const tick = () => {
      current += (target - current) * LERP;
      if (Math.abs(target - current) < 0.5) current = target;
      lastSet = Math.round(current);
      window.scrollTo(0, current);
      if (current !== target) {
        raf = requestAnimationFrame(tick);
      } else {
        running = false;
      }
    };

    const onWheel = (e: WheelEvent) => {
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || scrollsItself(e)) return;
      if (document.body.style.overflow === "hidden") return;
      let dy = e.deltaY;
      if (e.deltaMode === 1) dy *= 16;
      else if (e.deltaMode === 2) dy *= window.innerHeight;
      if (Math.abs(e.deltaX) > Math.abs(dy)) return; // horizontal swipes stay native
      e.preventDefault();
      if (!running) {
        current = window.scrollY;
        target = window.scrollY;
      }
      target = Math.max(0, Math.min(maxScroll(), target + dy));
      if (!running) {
        running = true;
        raf = requestAnimationFrame(tick);
      }
    };

    // Any scroll we did not make (keys, scrollbar, anchors, route changes)
    // cancels the glide and resyncs.
    const onScroll = () => {
      if (running && Math.abs(window.scrollY - lastSet) <= 2) return;
      if (running) {
        cancelAnimationFrame(raf);
        running = false;
      }
      target = current = window.scrollY;
    };

    window.addEventListener("wheel", onWheel, { passive: false });
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("wheel", onWheel);
      window.removeEventListener("scroll", onScroll);
    };
  }, []);

  return null;
}
