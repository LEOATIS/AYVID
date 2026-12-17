"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUpRight, ChevronRight, Menu, X } from "lucide-react";
import clsx from "clsx";

const NAV = [
  { href: "/approach", label: "Approach" },
  { href: "/research", label: "Workspace" },
  { href: "/notes", label: "Notes" },
  { href: "/about", label: "About" },
  { href: "/contact", label: "Contact" },
];

// useLayoutEffect warns during SSR; fall back to useEffect there.
const useIsoLayoutEffect = typeof window === "undefined" ? useEffect : useLayoutEffect;

/**
 * Studio header.
 *
 * At the top of a page it is an open bar with no chrome. Once the page moves
 * it settles into a floating glass capsule, tucks away while you scroll down
 * and comes back the moment you scroll up. A soft highlight slides between
 * links on hover and rests on the current page.
 *
 * Inside the capsule, next to the logo, a small compass names the section you
 * are reading (taken from the page's own section labels) with a ring that
 * fills as you go, so the bar always says where you are, not just where you
 * can go.
 */

type Here = { n: string; t: string } | null;

// "[ 02 / The shock ]" -> { n: "02", t: "The shock" }
function parseLabel(raw: string): Here {
  const text = raw.replace(/[\[\]]/g, "").replace(/\s+/g, " ").trim();
  if (!text) return null;
  const m = text.match(/^(\d{1,2})\s*\/\s*(.+)$/);
  return m ? { n: m[1], t: m[2] } : { n: "", t: text };
}
export function StudioNav() {
  const pathname = usePathname() || "/";
  const headerRef = useRef<HTMLElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const linkRefs = useRef<(HTMLAnchorElement | null)[]>([]);

  const [scrolled, setScrolled] = useState(false);
  // True while the bar sits over the home page's dark story.
  const [onDark, setOnDark] = useState(false);
  const [moved, setMoved] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [open, setOpen] = useState(false);
  const [here, setHere] = useState<Here>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [mark, setMark] = useState<{ x: number; w: number; on: boolean }>({ x: 0, w: 0, on: false });

  const isActive = useCallback(
    (href: string) => pathname === href || pathname.startsWith(`${href}/`),
    [pathname],
  );
  const activeIndex = NAV.findIndex((n) => isActive(n.href));

  useEffect(() => {
    let lastY = window.scrollY;
    let frame = 0;
    let lastLabel = "";
    const labels = Array.from(document.querySelectorAll<HTMLElement>(".studio-label")).filter(
      (el) => !el.closest(".studio-header, .studio-footer, .studio-sheet"),
    );
    const update = () => {
      frame = 0;
      const y = window.scrollY;
      const storyEnd = document.querySelector("[data-studio-end]");
      const past = storyEnd ? storyEnd.getBoundingClientRect().top < 72 : y > 16;
      setScrolled(past);
      setOnDark(!!storyEnd && !past);
      setMoved(y > 16);

      // Tuck away on a deliberate scroll down, return on any scroll up.
      const dy = y - lastY;
      if (y < 160) setHidden(false);
      else if (dy > 8) setHidden(true);
      else if (dy < -4) setHidden(false);
      lastY = y;

      const max = document.documentElement.scrollHeight - window.innerHeight;
      // Name the last section label that has passed the upper part of the screen.
      let current = "";
      if (y > 16) {
        const line = window.innerHeight * 0.45;
        for (const el of labels) {
          if (el.getBoundingClientRect().top < line) current = el.textContent || "";
          else break;
        }
      }
      if (current !== lastLabel) {
        lastLabel = current;
        setHere(current ? parseLabel(current) : null);
      }

      headerRef.current?.style.setProperty("--studio-progress", String(max > 0 ? Math.min(1, y / max) : 0));
    };
    const onScroll = () => {
      if (!frame) frame = window.requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll);
    return () => {
      window.removeEventListener("scroll", onScroll);
      window.removeEventListener("resize", onScroll);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [pathname]);

  // Place the sliding highlight under the hovered link, or the current page.
  const target = hover ?? (activeIndex >= 0 ? activeIndex : null);
  const placeMark = useCallback(() => {
    const el = target === null ? null : linkRefs.current[target];
    const list = listRef.current;
    if (!el || !list) {
      setMark((m) => ({ ...m, on: false }));
      return;
    }
    const a = el.getBoundingClientRect();
    const b = list.getBoundingClientRect();
    setMark({ x: a.left - b.left, w: a.width, on: true });
  }, [target]);
  useIsoLayoutEffect(placeMark, [placeMark, moved]);
  useEffect(() => {
    window.addEventListener("resize", placeMark);
    return () => window.removeEventListener("resize", placeMark);
  }, [placeMark]);

  // Close the sheet on navigation.
  useEffect(() => setOpen(false), [pathname]);

  useEffect(() => {
    if (!open) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = prev;
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <>
      <header
        ref={headerRef}
        className={clsx(
          "studio-header",
          (scrolled || open) && "is-scrolled",
          (moved || open) && "is-capsule",
          onDark && !open && "is-dark",
          hidden && !open && "is-tucked",
        )}
        onFocusCapture={() => setHidden(false)}
      >
        <div className="studio-header-brand">
          <Link href="/" aria-label="AYVID home" className="studio-header-logo">
            <img src="/brand/wordmark-horizontal-light.svg" alt="AYVID" className="studio-logo-light h-6 w-auto md:h-[1.6rem]" />
            <img src="/brand/wordmark-horizontal-dark.svg" alt="" aria-hidden className="studio-logo-dark h-6 w-auto md:h-[1.6rem]" />
          </Link>
          <span className={clsx("studio-here", here && "is-on")} aria-hidden>
            <svg viewBox="0 0 16 16" className="studio-here-ring">
              <circle cx="8" cy="8" r="6.5" className="studio-here-track" />
              <circle cx="8" cy="8" r="6.5" className="studio-here-fill" />
            </svg>
            {here && (
              <span key={`${here.n}${here.t}`} className="studio-here-t">
                {here.n && <span className="studio-here-n">{here.n}</span>}
                {here.t}
              </span>
            )}
          </span>
        </div>

        <nav aria-label="Primary" className="hidden md:block">
          <ul ref={listRef} className="studio-navlist" onMouseLeave={() => setHover(null)}>
            <span
              aria-hidden
              className="studio-navmark"
              style={{ transform: `translateX(${mark.x}px)`, width: mark.w, opacity: mark.on ? 1 : 0 }}
            />
            {NAV.map((item, i) => (
              <li key={item.href}>
                <Link
                  ref={(el) => {
                    linkRefs.current[i] = el;
                  }}
                  href={item.href}
                  className="studio-navlink"
                  aria-current={isActive(item.href) ? "page" : undefined}
                  onMouseEnter={() => setHover(i)}
                  onFocus={() => setHover(i)}
                  onBlur={() => setHover(null)}
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        <div className="studio-header-actions">
          <button
            type="button"
            className="studio-glass-btn md:hidden"
            aria-label={open ? "Close menu" : "Open menu"}
            aria-expanded={open}
            aria-controls="studio-sheet"
            onClick={() => setOpen((v) => !v)}
          >
            {open ? <X className="h-4 w-4" aria-hidden /> : <Menu className="h-4 w-4" aria-hidden />}
          </button>
          <Link href="/research" className="studio-pill group">
            <span className="hidden lg:inline">Open workspace</span>
            <span className="lg:hidden">Workspace</span>
            <span className="studio-orb">
              <ChevronRight className="h-3.5 w-3.5" aria-hidden />
            </span>
          </Link>
        </div>

      </header>

      {open && (
        <div id="studio-sheet" className="studio-sheet md:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <nav aria-label="Mobile">
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className="studio-sheet-link" aria-current={isActive(item.href) ? "page" : undefined}>
                {item.label}
                <ArrowUpRight className="h-5 w-5 text-[#0e2ac5]" aria-hidden />
              </Link>
            ))}
            <Link href="/console/live-shock?demo=1" className="studio-sheet-link">
              Shock Lab
              <ArrowUpRight className="h-5 w-5 text-[#0e2ac5]" aria-hidden />
            </Link>
          </nav>
          <p className="studio-label-muted mt-auto">Asymmetric Yield Via Intelligent Decisions</p>
        </div>
      )}
    </>
  );
}
