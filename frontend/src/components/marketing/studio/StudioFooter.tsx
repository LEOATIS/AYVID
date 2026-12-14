import Link from "next/link";
import { ArrowUpRight } from "lucide-react";
import { Reveal } from "./Reveal";

const MARQUEE = ["Less noise", "More evidence", "Trace who's exposed", "Prove every number"];

const COLUMNS: { title: string; links: { href: string; label: string }[] }[] = [
  {
    title: "Product",
    links: [
      { href: "/research", label: "Research workspace" },
      { href: "/console/live-shock?demo=1", label: "Shock Lab (paper only)" },
      { href: "/approach", label: "Approach" },
      { href: "/notes", label: "Research notes" },
    ],
  },
  {
    title: "Company",
    links: [
      { href: "/about", label: "About" },
      { href: "/contact", label: "Request access" },
      { href: "/contact", label: "Join us" },
      { href: "/contact", label: "Contact" },
    ],
  },
  {
    title: "Disclosures",
    links: [
      { href: "/about#legal", label: "Research only" },
      { href: "/about#legal", label: "No orders placed" },
      { href: "/about#legal", label: "Not investment advice" },
    ],
  },
];

export function StudioFooter() {
  const year = new Date().getFullYear();
  return (
    <footer className="studio-footer">
      <div
        aria-hidden
        className="pointer-events-none absolute -right-24 -top-24 h-[28rem] w-[28rem] rounded-full blur-2xl"
        style={{ background: "radial-gradient(circle, #2f69ff66 0%, transparent 65%)" }}
      />
      <div
        aria-hidden
        className="pointer-events-none absolute -bottom-32 -left-32 h-[32rem] w-[32rem] rounded-full blur-2xl"
        style={{ background: "radial-gradient(circle, #5175ff44 0%, transparent 65%)" }}
      />

      <div className="relative overflow-hidden border-b border-white/10 py-5" aria-hidden>
        <div className="studio-marquee-track">
          {[0, 1].map((rep) => (
            <div key={rep} className="inline-flex">
              {MARQUEE.map((w) => (
                <span key={`${rep}-${w}`} className="studio-marquee-item">
                  {w}
                </span>
              ))}
            </div>
          ))}
        </div>
      </div>

      <div className="relative px-6 pb-10 pt-16 md:px-12 md:pt-24">
        <div className="grid grid-cols-1 gap-12 lg:grid-cols-12">
          <Reveal className="lg:col-span-5">
            <p className="font-mono text-[11px] uppercase tracking-[0.25em] text-white/40">[ Let&apos;s talk ]</p>
            <h2 className="mt-5 text-4xl font-medium leading-[0.95] tracking-tight md:text-6xl">
              Have a thesis
              <br />
              worth testing?
            </h2>
            <a
              href="mailto:likhith@ayvid.ai"
              className="group mt-9 inline-flex items-center gap-4 rounded-full border border-white/15 bg-white/5 py-2 pl-7 pr-2 transition-colors hover:bg-white/10"
            >
              <span className="text-[16px] font-medium md:text-[18px]">likhith@ayvid.ai</span>
              <span className="studio-orb h-10 w-10">
                <ArrowUpRight className="h-4 w-4 transition-transform duration-500 group-hover:rotate-45" aria-hidden />
              </span>
            </a>
          </Reveal>

          <div className="grid grid-cols-2 gap-8 sm:grid-cols-3 lg:col-span-7">
            {COLUMNS.map((col, i) => (
              <Reveal key={col.title} delay={i * 0.08}>
                <p className="font-mono text-[10px] uppercase tracking-[0.25em] text-white/40">{col.title}</p>
                <ul className="mt-5 space-y-3">
                  {col.links.map((l) => (
                    <li key={l.label}>
                      <Link href={l.href} className="studio-flink">
                        {l.label}
                        <ArrowUpRight className="h-3.5 w-3.5" aria-hidden />
                      </Link>
                    </li>
                  ))}
                </ul>
              </Reveal>
            ))}
          </div>
        </div>

        <div className="mt-20 flex flex-col gap-5 border-t border-white/10 pt-7 md:mt-28 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <img src="/brand/wordmark-horizontal-dark.svg" alt="AYVID" className="h-7 w-auto" />
            <span className="font-mono text-[11px] text-white/40">© {year} AYVID · Asymmetric Yield via Intelligent Decision. All rights reserved.</span>
          </div>
          <p className="max-w-[68ch] font-mono text-[10.5px] leading-relaxed text-white/40 md:text-right">
            AYVID is a research tool and is not a registered investment adviser. Nothing on this site is investment
            advice or an offer to buy or sell any security. Historical and simulated results are not indicative of
            future results.
          </p>
        </div>
      </div>
    </footer>
  );
}
