import Link from "next/link";
import { CORE_QUERY, MARGIN_QUERY, OUTAGE_QUERY, researchHref } from "@/lib/queries";

export const metadata = {
  title: "Research notes",
  description:
    "Notes from AYVID on how supply shocks spread, cited financial research and testing against past shocks. You can run each one in the workspace.",
};

const NOTES: { date: string; tag: string; title: string; teaser: string; href: string; cta: string }[] = [
  {
    date: "2026 · Nov",
    tag: "Live case",
    title: "A Microsoft cloud outage, two steps out.",
    teaser:
      "When Azure and Microsoft 365 go down, the obvious story is Microsoft. The next question is who picks up the slack: Google Cloud and AWS as substitutes, Datadog and Cloudflare for independent resilience, and CrowdStrike and Palo Alto Networks as security teams rethink bundled tools. Each link comes with its timing and what would prove it wrong.",
    href: researchHref(OUTAGE_QUERY),
    cta: "Run it in the workspace",
  },
  {
    date: "2026 · Dec",
    tag: "Validation",
    title: "We reran our backtest honestly. It comes out about even.",
    teaser:
      "Our first Shock Lab run mixed real trades with simulated ones and picked the exposed companies in hindsight, so we took it down. The rerun uses only links filed with the SEC before each shock, real adjusted prices and full costs. Across 20 shocks it averaged \u22120.03% and lost $12,513 once the two best were removed. A later code review fixed option time decay, the futures exit price and the volatility regime, and stopped a blocklist tuned on 2018 to 2025 from being used on those same years. Those fixes turned an earlier +$7,444 into a $5,609 loss, and the figures here are the fixed ones. In the same pass, 115 of the answer sentences we checked matched EDGAR exactly and none disagreed.",
    href: "/console/live-shock?demo=1",
    cta: "Inspect the Shock Lab",
  },
  {
    date: "2026 · Oct",
    tag: "Graph",
    title: "What a supply-chain graph shows that a headline doesn't.",
    teaser:
      "The market prices a TSMC packaging squeeze into TSMC within minutes. NVIDIA's gross margin, Broadcom's custom chips and the hyperscalers that buy them take weeks to reprice. The graph spells out those links two and three steps away and labels each one as taken from a filing or estimated.",
    href: researchHref(CORE_QUERY),
    cta: "Run it in the workspace",
  },
  {
    date: "2026 · Oct",
    tag: "Method",
    title: "Models never write the numbers.",
    teaser:
      "Every figure in an AYVID answer is calculated in code from SEC filings and live prices. A language model only puts verified facts into words, in a fixed JSON format, and an automatic check rejects any sentence that cites an unknown source or adds a number the code didn't produce.",
    href: researchHref(MARGIN_QUERY),
    cta: "Run it in the workspace",
  },
];

export default function NotesPage() {
  return (
    <>
      <section className="border-b border-app">
        <div className="container-page section-y reveal">
          <p className="eyebrow">Research notes</p>
          <h1 className="font-display display-1 mt-6 max-w-[18ch] text-fg">Notes you can run.</h1>
          <p className="lede mt-7">
            Each note links to the live investigation behind it, so you can check the sources and numbers yourself.
          </p>
        </div>
      </section>

      <section>
        <div className="container-page section-y">
          <ul className="space-y-px overflow-hidden border border-app bg-[hsl(var(--border))]">
            {NOTES.map((n) => (
              <li key={n.title} className="bg-panel">
                <Link href={n.href} className="group grid grid-cols-1 gap-6 p-7 transition-colors hover:bg-[hsl(var(--bg-sunken))] md:grid-cols-12">
                  <div className="md:col-span-3">
                    <div className="num text-[12px] uppercase tracking-[0.16em] text-subtle">{n.date}</div>
                    <div className="mt-1 text-[11px] uppercase tracking-[0.18em] text-brand">{n.tag}</div>
                  </div>
                  <div className="md:col-span-9">
                    <h2 className="font-display text-[24px] leading-snug text-fg transition-colors group-hover:text-brand">{n.title}</h2>
                    <p className="prose-body mt-3 max-w-prose">{n.teaser}</p>
                    <span className="mt-4 inline-flex items-center gap-1.5 text-[13px] text-brand">{n.cta} →</span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className="border-t border-app bg-[hsl(var(--bg-elev))]">
        <div className="container-page section-y-sm flex flex-col items-start justify-between gap-6 md:flex-row md:items-center">
          <p className="prose-body max-w-2xl">
            The workspace and Shock Lab are open to internal users. Want access? Write to us and we&rsquo;ll reply the same day.
          </p>
          <Link href="/contact" className="btn-primary">Request access →</Link>
        </div>
      </section>
    </>
  );
}
