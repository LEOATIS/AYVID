import type { MetadataRoute } from "next";

const SITE = "https://www.ayvid.ai";

const PAGES: { path: string; priority: number }[] = [
  { path: "/", priority: 1 },
  { path: "/approach", priority: 0.8 },
  { path: "/about", priority: 0.7 },
  { path: "/notes", priority: 0.6 },
  { path: "/contact", priority: 0.5 },
];

export default function sitemap(): MetadataRoute.Sitemap {
  const lastModified = new Date();
  return PAGES.map(({ path, priority }) => ({
    url: `${SITE}${path === "/" ? "" : path}`,
    lastModified,
    changeFrequency: "monthly" as const,
    priority,
  }));
}
