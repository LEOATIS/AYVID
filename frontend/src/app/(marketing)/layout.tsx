import type { ReactNode } from "react";
import { StudioNav } from "@/components/marketing/studio/StudioNav";
import { StudioFooter } from "@/components/marketing/studio/StudioFooter";
import { SmoothScroll } from "@/components/marketing/studio/SmoothScroll";

// Turns on scroll reveals before first paint. Without JavaScript, or with
// reduced motion, the attribute is never set and everything is visible.
const REVEAL_BOOT = `(function(){try{if(!matchMedia('(prefers-reduced-motion: reduce)').matches)document.documentElement.dataset.reveal='on';}catch(e){}})();`;

export default function MarketingLayout({ children }: { children: ReactNode }) {
  return (
    <div className="marketing-shell studio flex min-h-screen flex-col" data-theme="light">
      <script dangerouslySetInnerHTML={{ __html: REVEAL_BOOT }} />
      <div className="studio-bg studio-bg-quiet" aria-hidden />
      <SmoothScroll />
      <StudioNav />
      <main className="flex-1 pt-20 md:pt-24">{children}</main>
      <StudioFooter />
    </div>
  );
}
