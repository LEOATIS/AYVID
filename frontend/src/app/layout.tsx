import "./globals.css";
import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Inter, JetBrains_Mono, Fraunces } from "next/font/google";
import { ThemeBootScript } from "@/components/ui/ThemeBoot";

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

const display = Fraunces({
  subsets: ["latin"],
  variable: "--font-display",
  display: "swap",
  axes: ["opsz"],
});

const SITE_DESCRIPTION =
  "AYVID is an AI-native financial research workspace. It turns market " +
  "events into evidence-backed research — every claim cited to a filing or " +
  "a deterministic calculation — and continuously monitors the thesis.";

export const metadata: Metadata = {
  title: {
    default: "AYVID — AI-Native Financial Research Workspace",
    template: "%s · AYVID",
  },
  description: SITE_DESCRIPTION,
  metadataBase: new URL("https://www.ayvid.ai"),
  icons: {
    // The A with its single gold point, on a graphite tile. Built from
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
    title: "AYVID — AI-Native Financial Research Workspace",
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
// dark tint matches the warm graphite — both are token-aligned so the
// chrome around the page never looks "off-register".
export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#F4EFE6" },
    { media: "(prefers-color-scheme: dark)", color: "#0F0D0A" },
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
      <body className="min-h-screen bg-app text-fg antialiased">{children}</body>
    </html>
  );
}
