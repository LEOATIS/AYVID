import Link from "next/link";

export const metadata = {
  title: "About",
  description: "Why AYVID exists, who builds it, and what the product does and doesn't do.",
};

const FOUNDER_FACTS = [
  { k: "Builds AYVID", v: "SEC filing ingestion, the calculation engine, the supply-chain graph, the FastAPI backend, the Next.js workspace and the backtester." },
  { k: "Mercedes-Benz R&D India", v: "Software Engineer Apprentice since 2026." },
  { k: "EXO Drones", v: "C++ and ROS 2 middleware for GPS-denied navigation in under 5 ms, a hardware-in-the-loop test suite that caught more than 40 regressions, and TensorRT INT8 YOLOv8 running at over 30 FPS on edge hardware." },
  { k: "IEEE DataPort", v: "PySpark pipelines over more than 2 PB of research data at 99.9% uptime." },
  { k: "Education", v: "B.E. Computer Science, BMS College of Engineering, Bengaluru (9.38 / 10)." },
];

export default function AboutPage() {
  return (
    <>
      <section className="border-b border-app">
        <div className="container-page section-y reveal">
          <p className="eyebrow">About</p>
          <h1 className="font-display display-1 mt-6 max-w-[20ch] text-fg">
            Financial research that shows its work.
          </h1>
          <p className="lede mt-7">
            AYVID is a research workspace built around evidence. Ask what a shock means for a company and you get
            numbers calculated from SEC filings, a source link on every sentence, and a map of who else is exposed up to
            three steps along the supply chain.
          </p>
          <p className="mt-6 font-mono text-[12px] uppercase tracking-[0.18em] text-muted">
            AYVID · Asymmetric Yield via Intelligent Decision
          </p>
        </div>
      </section>

      <section className="border-b border-app">
        <div className="container-page section-y grid grid-cols-1 gap-12 md:grid-cols-12">
          <div className="md:col-span-4">
            <p className="eyebrow">Why we built it</p>
            <h2 className="font-display display-2 mt-3 text-fg">Language models write well. They shouldn&apos;t do the arithmetic.</h2>
          </div>
          <div className="md:col-span-7 md:col-start-6">
            <div className="prose-body max-w-prose">
              <p>
                General AI assistants write fluently and still get wrong the things that matter in finance. They mix
                periods, blend GAAP with non-GAAP, and quote numbers with no link back to a filing, so analysts end up
                re-checking everything.
              </p>
              <p>
                AYVID keeps language and arithmetic apart. Code calculates every ratio from the standardised accounting
                data companies file with the SEC and from live daily prices. A language model only puts verified facts into words,
                and an automatic check rejects any number that didn&apos;t come from the code.
              </p>
              <p>
                The second idea is where the edge comes from. Markets price a headline within minutes, but the
                suppliers, customers and substitutes two or three steps away can take weeks or quarters to reprice.
                AYVID walks that graph explicitly and marks whether each link comes from a filing or is an estimate.
              </p>
            </div>
          </div>
        </div>
      </section>

      <section className="border-b border-app bg-[hsl(var(--bg-elev))]">
        <div className="container-page section-y grid grid-cols-1 gap-12 md:grid-cols-12">
          <div className="md:col-span-4">
            <p className="eyebrow">Founder</p>
            <h2 className="font-display display-2 mt-3 text-fg">Likhith Manjunatha</h2>
            <p className="mt-3 text-[14px] text-muted">Founder &amp; CTO · Bengaluru</p>
          </div>
          <div className="md:col-span-7 md:col-start-6">
            <p className="prose-body max-w-prose">
              I build systems where a wrong number costs something real. Working on autonomous drones taught me to
              isolate faults and never trust a single component under stress. That&apos;s why AYVID keeps the AI away
              from the numbers and writes its risk watchdog as a separate C++ process.
            </p>
            <dl className="mt-8 divide-y divide-[hsl(var(--border))] border-y border-app">
              {FOUNDER_FACTS.map((f) => (
                <div key={f.k} className="grid gap-1 py-4 sm:grid-cols-[180px_1fr] sm:gap-6">
                  <dt className="text-[14px] font-medium text-fg">{f.k}</dt>
                  <dd className="text-[14px] leading-relaxed text-muted">{f.v}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-6 text-[14px] text-muted">
              Hiring: a quantitative or ML research co-founder to own validation and filing extraction.{" "}
              <a href="mailto:people@ayvid.ai" className="text-fg underline">people@ayvid.ai</a>
            </p>
          </div>
        </div>
      </section>

      <section id="legal" className="border-b border-app">
        <div className="container-page section-y grid grid-cols-1 gap-12 md:grid-cols-12">
          <div className="md:col-span-4">
            <p className="eyebrow">What AYVID is, and is not</p>
            <h2 className="font-display display-2 mt-3 text-fg">Research only. No orders.</h2>
          </div>
          <div className="md:col-span-7 md:col-start-6">
            <div className="prose-body max-w-prose">
              <p>
                The product is the research workspace: cited answers, company pages, monitored theses, a screener and
                watchlists. It never places trades, predicts returns or tells anyone to buy or sell, and an import
                contract keeps its code away from the execution engine.
              </p>
              <p>
                The Shock Lab replays 20 historical shocks through the supply-chain graph to test whether it finds the
                right companies, on paper only. We took our first published result down because it mixed simulated
                trades with real ones and picked companies in hindsight. The point-in-time rerun comes out about even,
                and we publish it with the losses. It tests the graph and says nothing about alpha.
              </p>
              <p>
                AYVID is not a registered investment adviser, and nothing on this site is investment advice.
              </p>
            </div>
          </div>
        </div>
      </section>

      <section className="bg-ink">
        <div className="container-page section-y-sm flex flex-col items-start justify-between gap-6 md:flex-row md:items-end">
          <h3 className="font-display display-3 text-[hsl(var(--bg))]">Want to try it?</h3>
          <Link
            href="/contact"
            className="inline-flex items-center gap-2 border border-[hsl(var(--bg)/0.3)] px-5 py-3 text-[13px] font-medium text-[hsl(var(--bg))] transition-colors hover:bg-[hsl(var(--bg))] hover:text-[hsl(var(--fg))]"
          >
            Get in touch →
          </Link>
        </div>
      </section>
    </>
  );
}
