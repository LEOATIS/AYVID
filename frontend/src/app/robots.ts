import type { MetadataRoute } from "next";

const SITE = "https://www.ayvid.ai";

// The workspace and the Shock Lab sit behind the access password, so there
// is nothing for a crawler there. Keep this list in sync with the matcher
// in src/middleware.ts.
const PRIVATE = ["/research", "/companies", "/theses", "/screener", "/watchlists", "/console", "/internal"];

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [{ userAgent: "*", allow: "/", disallow: PRIVATE }],
    sitemap: `${SITE}/sitemap.xml`,
    host: SITE,
  };
}
