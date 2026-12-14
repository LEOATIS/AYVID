"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowUpRight, ChevronRight, Menu, X } from "lucide-react";
import clsx from "clsx";

const NAV = [
  { href: "/approach", label: "Approach" },
  { href: "/research", label: "Workspace" },
  { href: "/notes", label: "Notes" },
  { href: "/about", label: "About" },
  { href: "/contact", label: "Contact" },
];

/** Glass studio header: wordmark, centred links, and the workspace pill. */
export function StudioNav() {
  const pathname = usePathname() || "/";
  const [scrolled, setScrolled] = useState(false);
  // True while the bar sits over the home page's dark story.
  const [onDark, setOnDark] = useState(false);
  const [moved, setMoved] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    // On the home page the bar stays clear and light-on-dark over the market
    // story and frosts once the light page reaches it; elsewhere it frosts as
    // soon as the page moves.
    const onScroll = () => {
      const storyEnd = document.querySelector("[data-studio-end]");
      const past = storyEnd ? storyEnd.getBoundingClientRect().top < 96 : window.scrollY > 24;
      setScrolled(past);
      setOnDark(!!storyEnd && !past);
      setMoved(window.scrollY > 24);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, [pathname]);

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

  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <>
      <header className={clsx("studio-header", (scrolled || open) && "is-scrolled", onDark && !open && "is-dark", onDark && moved && !open && "is-frost")}>
        <Link href="/" aria-label="AYVID home" className="relative z-50 flex items-center">
          <img src="/brand/wordmark-horizontal-light.svg" alt="AYVID" className="studio-logo-light h-7 w-auto md:h-8" />
          <img src="/brand/wordmark-horizontal-dark.svg" alt="" aria-hidden className="studio-logo-dark h-7 w-auto md:h-8" />
        </Link>

        <nav aria-label="Primary" className="absolute left-1/2 hidden -translate-x-1/2 md:block">
          <ul className="flex items-center gap-10 lg:gap-12">
            {NAV.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  className="studio-navlink"
                  aria-current={isActive(item.href) ? "page" : undefined}
                >
                  {item.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>

        <div className="relative z-50 flex items-center gap-2.5 md:gap-3">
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
            <span className="hidden sm:inline">Open workspace</span>
            <span className="sm:hidden">Workspace</span>
            <span className="studio-orb">
              <ChevronRight className="h-4 w-4" aria-hidden />
            </span>
          </Link>
        </div>
      </header>

      {open && (
        <div id="studio-sheet" className="studio-sheet md:hidden" role="dialog" aria-modal="true" aria-label="Menu">
          <nav aria-label="Mobile">
            {NAV.map((item) => (
              <Link key={item.href} href={item.href} className="studio-sheet-link">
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
