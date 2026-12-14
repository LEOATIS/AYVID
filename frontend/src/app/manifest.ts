import type { MetadataRoute } from "next";

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "AYVID",
    short_name: "AYVID",
    description: "Evidence-first AI financial research.",
    start_url: "/",
    display: "standalone",
    background_color: "#0F0D0A",
    theme_color: "#0F0D0A",
    icons: [
      { src: "/brand/icon-192.png", sizes: "192x192", type: "image/png" },
      { src: "/brand/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
  };
}
