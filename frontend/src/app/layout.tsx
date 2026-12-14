import "./globals.css";
import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Inter, JetBrains_Mono, Raleway } from "next/font/google";
import { ThemeBootScript } from "@/components/ui/ThemeBoot";
import { ThemeRouteSync } from "@/components/ui/ThemeRouteSync";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const mono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

// Raleway carries every headline (the studio register in DESIGN.md).
const display = Raleway({
  subsets: ["latin"],
  variable: "--font-display",
  display: "swap",
});

const SITE_DESCRIPTION =
  "AYVID (Asymmetric Yield via Intelligent Decision) is a financial research " +
  "workspace. When a market event hits, it " +
  "finds the companies exposed, cites every claim to a filing or a calculation " +
  "done in code, and keeps re-checking your thesis.";

export const metadata: Metadata = {
  title: {
    default: "AYVID · Evidence-first financial research",
    template: "%s · AYVID",
  },
  description: SITE_DESCRIPTION,
  metadataBase: new URL("https://www.ayvid.ai"),
  icons: {
    // The A with its single cobalt point, on an ink tile. Built from
    // scripts/brand/build.py; the PNGs cover browsers and iOS, which
    // don't use SVG icons.
    icon: [
      { url: "/brand/favicon.svg", type: "image/svg+xml" },
      { url: "/brand/favicon-32.png", sizes: "32x32", type: "image/png" },
    ],
    shortcut: "/brand/favicon-32.png",
    apple: { url: "/brand/apple-touch-icon.png", sizes: "180x180" },
  },
  openGraph: {
    title: "AYVID · Evidence-first financial research",
    description: SITE_DESCRIPTION,
    images: [{ url: "/brand/og-image.png", width: 1200, height: 630, alt: "AYVID: evidence-first financial research" }],
    type: "website",
    siteName: "AYVID",
  },
  twitter: {
    card: "summary_large_image",
    title: "AYVID",
    description: SITE_DESCRIPTION,
    images: ["/brand/og-image.png"],
  },
};

// Tab-bar / safe-area tint.  Light tint matches the warm cream paper,
// dark tint matches the graphite; both are token-aligned so the
// chrome around the page never looks "off-register".
export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F7FAFC" },
    { media: "(prefers-color-scheme: dark)", color: "#0A0A0A" },
  ],
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="en"
      suppressHydrationWarning
      className={`${inter.variable} ${mono.variable} ${display.variable}`}
    >
      <head>
        <ThemeBootScript />
      </head>
      <body className="min-h-screen bg-app text-fg antialiased">
        <ThemeRouteSync />
        {children}
      </body>
    </html>
  );
}
