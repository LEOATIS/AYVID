"use client";

import { usePathname } from "next/navigation";
import { useEffect } from "react";

const MARKETING = /^\/(approach|about|notes|contact)(\/|$)/;

/**
 * ThemeBootScript only runs on a full page load. This applies the same rule
 * when the visitor moves between the light public site and the workspace or
 * console without a reload.
 */
export function ThemeRouteSync() {
  const pathname = usePathname() || "/";
  useEffect(() => {
    let stored: string | null = null;
    try {
      stored = localStorage.getItem("ayvid-theme");
    } catch {
      /* storage blocked: fall back to defaults */
    }
    const marketing = pathname === "/" || MARKETING.test(pathname);
    const onConsole = pathname.startsWith("/console");
    const effective = marketing ? "light" : onConsole ? stored || "system" : stored || "dark";
    const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
    const isDark = effective === "dark" || (effective === "system" && prefersDark);
    const root = document.documentElement;
    root.classList.toggle("dark", isDark);
    root.dataset.theme = isDark ? "dark" : "light";
  }, [pathname]);
  return null;
}
