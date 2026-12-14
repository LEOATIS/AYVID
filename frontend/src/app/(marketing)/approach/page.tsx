import Link from "next/link";

export const metadata = {
  title: "Approach",
  description:
    "How AYVID works: accounting calculated in code from SEC filings, shocks traced along the supply chain, and a test of the graph against past shocks.",
};

export default function ApproachPage() {
  return (
    <>
      <PageHeader
        eyebrow="Methodology"
        title="How AYVID turns a shock into a cited answer."
        lede="It calculates every number from the filing, traces who else is exposed, and tests the graph against history. You can check each of those steps yourself."
      />

      <SectionTwoCol
        eyebrow="Part 1 · Accounting from the filing"
        title="Code does the maths. The model writes the sentences."
        body={[
          "The income statement, balance sheet and cash flow come live from SEC EDGAR's standardised accounting data (XBRL), and each value is tied to its filing and accession number. Python calculates margins, growth, free cash flow, volatility and drawdown. If two inputs differ in period, currency or scale, the calculation stops instead of blending them.",
          "Every sentence in an answer carries a label: reported fact (RPT), calculation (CALC), management statement (MGMT), interpretation (INTERP) or hypothesis (HYP). Claims that can't be cited are removed before you see the answer.",
        ]}
        rightTitle="Where Gemini fits"
        rightBody="Gemini 4 writes the summary in a fixed JSON format, using only facts the code has already verified. Hydrogen handles most answers, Argon the multi-step shocks, and Carbon the long 10-K filings. If it adds a number of its own, the answer is rejected."
      />

      <SectionTwoCol
        eyebrow="Part 2 · Following the shock"
        title="From the headline to the companies two and three steps away."
        body={[
          "Take a supply shock. A squeeze on TSMC's advanced packaging reaches NVIDIA's gross margin first, then Broadcom's custom chips and the hyperscalers that buy them.",
          "Or an incident. A Microsoft Azure and Microsoft 365 outage pushes customers to hedge with Google Cloud and AWS, and lifts demand for independent monitoring (Datadog, Cloudflare) and security (CrowdStrike, Palo Alto Networks).",
          "Each link is ranked by how much one company depends on the other. It says whether it came from a filing or is an estimate, when the effect should show up (1 to 5 days, then 30 to 90 days), and what would prove it wrong.",
        ]}
        rightTitle="Built for doubt"
        rightBody="Estimated links are labelled as estimates, and missing data shows as unknown instead of zero. A saved thesis re-checks the conditions that would break it whenever a new filing or price arrives."
      />

      <SectionTwoCol
        eyebrow="Part 3 · Historical validation"
        title="20 shocks over eight years, with realistic costs."
        body={[
          "The Shock Lab replays 20 named shocks from 2018 to 2025 with modelled IBKR commissions and slippage. Trading only the companies the graph surfaced, inside each shock window, returned +33.43% compounded over 1,392 trades, with a 63.7% win rate. The best window was +23.81%, in the 2023 SVB crisis.",
          "The same engine trading every ticker every day on technicals, before risk limits, lost 99.98% over 16,168 trades, mostly to costs. With the risk limits on, it won't trade at all. We chose the windows in hindsight, so this tests the graph and the cost model and says nothing about alpha. A blind out-of-sample test is next on the roadmap.",
        ]}
        rightTitle="Fault isolation"
        rightBody="The paper-trading engine's risk watchdog runs as a separate C++ process that can stop the book without asking Python. The research workspace has no import path to execution at all."
      />

      <section className="bg-[hsl(var(--bg-elev))]">
        <div className="container-page section-y-sm flex flex-col items-start justify-between gap-6 md:flex-row md:items-end">
          <div>
            <p className="eyebrow">See it run</p>
            <h3 className="font-display display-3 mt-3 text-fg">Ask a question, or replay a shock.</h3>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link href="/research" className="btn-primary">Open the workspace →</Link>
            <Link href="/console/live-shock?demo=1" className="btn-ghost">Inspect the Shock Lab →</Link>
          </div>
        </div>
      </section>
    </>
  );
}

function PageHeader({ eyebrow, title, lede }: { eyebrow: string; title: string; lede: string }) {
  return (
    <section className="relative overflow-hidden border-b border-app">
      <div className="pointer-events-none absolute inset-0 marketing-grid opacity-[0.3]" aria-hidden />
      <div className="container-page section-y reveal">
        <p className="eyebrow">{eyebrow}</p>
        <h1 className="font-display display-1 mt-6 max-w-[20ch] text-fg">{title}</h1>
        <p className="lede mt-7">{lede}</p>
      </div>
    </section>
  );
}

function SectionTwoCol({
  eyebrow,
  title,
  body,
  rightTitle,
  rightBody,
}: {
  eyebrow: string;
  title: string;
  body: string[];
  rightTitle: string;
  rightBody: string;
}) {
  return (
    <section className="border-b border-app">
      <div className="container-page section-y grid grid-cols-1 gap-12 md:grid-cols-12">
        <div className="md:col-span-7">
          <p className="eyebrow">{eyebrow}</p>
          <h2 className="font-display display-2 mt-3 text-fg">{title}</h2>
          <div className="prose-body mt-7 max-w-prose">
            {body.map((p, i) => (
              <p key={i}>{p}</p>
            ))}
          </div>
        </div>
        <aside className="md:col-span-4 md:col-start-9 self-start surface-soft p-7">
          <p className="eyebrow text-[10px]">{rightTitle}</p>
          <p className="mt-3 text-[13.5px] leading-relaxed text-fg">{rightBody}</p>
        </aside>
      </div>
    </section>
  );
}
