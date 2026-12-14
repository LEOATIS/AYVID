import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight } from "lucide-react";
import { ResearchLauncher } from "@/components/marketing/ResearchLauncher";
import { StudioField } from "@/components/marketing/studio/StudioField";
import { INTRO_BOOT } from "@/components/marketing/studio/boot";
import { Reveal } from "@/components/marketing/studio/Reveal";
import { caseDate, caseHref, getLiveCase, type LiveCase } from "@/lib/liveCase";
import { OUTAGE_QUERY, PACKAGING_QUERY, researchHref } from "@/lib/queries";

export const metadata = {
  title: { absolute: "AYVID · Evidence-first AI financial research" },
  description:
    "When a shock hits a market, AYVID finds the companies exposed to it, up to three steps away, and ties every number to the SEC filing it came from.",
};

const SHOCK_CARDS = [
  { n: "01", k: "Exposure", v: "Up to three steps away", d: "Suppliers, customers and competitors, ranked by how much each one depends on the company hit." },
  { n: "02", k: "Evidence", v: "Filing or calculation", d: "Each number links to a filing or to the code that computed it. Numbers without a source stay off the page." },
  { n: "03", k: "Shock Lab", v: "Paper trading only", d: "Replays past shocks to test the graph, with paper money only. It never touches a real account." },
];

/** The live case first, then two standing examples (skipping one that matches the live root). */
function liveCases(lc: LiveCase) {
  const live = {
    tag: `Live case · ${lc.kind}`,
    title: lc.title,
    path: `${lc.root} → ${lc.exposure.map((e) => e.ticker).join(" · ")}`,
    body: lc.summary || `Who ${lc.short} reaches first, and what would prove each link wrong.`,
    href: caseHref(lc),
  };
  return [live, ...STANDING_CASES.filter((c) => !c.path.startsWith(`${lc.root} `))].slice(0, 2);
}

const STANDING_CASES = [
  {
    tag: "Case · Cloud outage",
    title: "Microsoft Azure and Microsoft 365 outage",
    path: "MSFT → GOOGL · AMZN · DDOG · CRWD · NET",
    body: "Who picks up the slack: rival clouds, plus the monitoring and security vendors. Each link shows its timing and what would prove it wrong.",
    href: researchHref(OUTAGE_QUERY),
  },
  {
    tag: "Case · Semiconductors",
    title: "TSMC advanced-packaging bottleneck",
    path: "TSM → NVDA · AVGO · MSFT",
    body: "How a squeeze on CoWoS capacity reaches NVIDIA's margins, Broadcom's custom chips and the hyperscalers that buy them.",
    href: researchHref(PACKAGING_QUERY),
  },
];

const LOOP = [
  { k: "Ask", v: "Ask about a company, an event or a comparison. Tickers are resolved per exchange, and when one is ambiguous AYVID says so instead of guessing." },
  { k: "Retrieve", v: "The income statement, balance sheet and cash flow come live from SEC EDGAR, daily prices from a live feed, and relationships from the supply-chain graph." },
  { k: "Verify", v: "Margins, growth, volatility and drawdown are computed in Python. A mismatch in period, currency or scale stops the calculation." },
  { k: "Analyse", v: "Shocks travel along supplier, customer and competitor links, ranked by how much each company depends on the other." },
  { k: "Inspect", v: "Click any citation to see the filing it came from, with its accession number where EDGAR gives one, or the formula and inputs behind a number." },
  { k: "Monitor", v: 'Save a thesis with the conditions that would break it. Asking "What changed?" re-checks them, and missing data shows as unknown, never as zero.' },
];

const STATES = [
  { k: "Reported fact", m: "RPT" },
  { k: "Deterministic calculation", m: "CALC" },
  { k: "Management statement", m: "MGMT" },
  { k: "Model interpretation", m: "INTERP" },
  { k: "Unverified hypothesis", m: "HYP" },
];

// The rules the Shock Lab rerun is held to. No figures until the rerun
// publishes: the first backtest mixed fixed-move simulated trades with real
// ones and picked the exposed companies in hindsight.
const PROOF = [
  { v: "Point-in-time", k: "Exposed companies come from the graph as it stood on the shock date, not from hindsight." },
  { v: "Real prices", k: "Every trade is priced from market data, the losers included." },
  { v: "Costs in the curve", k: "Commissions and slippage come off before any figure is shown." },
  { v: "Downside case", k: "Results are shown with and without the best windows." },
];

const STACK = [
  { k: "Synthesis", v: "Gemini, Claude or GPT writes the prose, whichever is configured. With Gemini 4, Hydrogen handles answer summaries, Argon multi-step shock reasoning and Carbon long 10-K filings. Without an API key the engine runs fully deterministically." },
  { k: "Guardrails", v: "A sanitiser strips prompt injection, a boundary refuses trade execution and promised returns, and every sentence a model writes is checked for a citation and for its numbers." },
  { k: "Cloud", v: "The API runs on Google Cloud Run and the execution VM on Compute Engine. Images live in Artifact Registry and keys in Secret Manager, and deploys sign in through Workload Identity Federation instead of stored keys." },
  { k: "Isolation", v: "An import contract keeps the research workspace away from the execution engine, and the site can\u2019t reach any trading route. The Shock Lab trades on paper only." },
];

function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`studio-card ${className}`}>
      <div className="studio-card-inner">{children}</div>
    </div>
  );
}

export const revalidate = 300;

export default async function HomePage() {
  const lc = await getLiveCase();
  const when = caseDate(lc);
  const tape = `${lc.root} → ${lc.exposure.slice(0, 3).map((e) => e.ticker).join(" · ")}${lc.exposure.length > 3 ? ` +${lc.exposure.length - 3}` : ""}`;
  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: INTRO_BOOT }} />
      <StudioField root={lc.root} labels={lc.exposure.map((e) => e.ticker)} />

      <div className="relative z-10 -mt-20 md:-mt-24">
        <div className="studio-story">
          {/* 01 / Hero */}
          <section
            data-studio-section="0"
            className="relative flex min-h-[100svh] items-end px-6 pb-12 md:px-12 md:pb-14"
          >
            {/* A live case, so the first screen shows what AYVID actually returns. */}
            <aside
              className="intro studio-hero-card"
              style={{ ["--d" as string]: "0.6s", ["--y" as string]: "16px" }}
              aria-label={`Live case: ${lc.title}`}
            >
              <div className="flex items-center justify-between">
                <p className="studio-hero-card-k">
                  <span className="studio-live-dot" aria-hidden />
                  Live case · {lc.kind}
                </p>
                <span className="studio-hero-card-root">{lc.root}</span>
              </div>
              <p className="mt-4 text-[19px] font-medium leading-tight tracking-[-0.01em] text-white">{lc.title}</p>
              <p className="mt-1 text-[13px] text-white/55">{when ? `${when} · who it reaches first` : "Who it reaches first"}</p>
              {lc.moves.length > 0 && (
                <p className="mt-3 flex gap-1.5 whitespace-nowrap">
                  {lc.moves.map((m) => (
                    <span key={m.label} className="studio-hero-card-move">
                      {m.ticker === lc.root ? m.label : `${m.ticker} ${m.label}`}
                    </span>
                  ))}
                </p>
              )}
              <ul className="mt-3.5">
                {lc.exposure.map((r) => (
                  <li key={r.ticker} className="studio-hero-card-row">
                    <span className="font-mono text-[13px] font-semibold tracking-[0.04em] text-white">{r.ticker}</span>
                    <span className="text-[12.5px] text-white/60">{r.role}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 flex items-center justify-between">
                <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-white/45">
                  {lc.sources.length > 0 ? (
                    <>
                      Source:{" "}
                      <a href={lc.sources[0].url} target="_blank" rel="noopener noreferrer" className="underline decoration-white/30 underline-offset-2 hover:text-white/80">
                        {lc.sources[0].name}
                      </a>
                    </>
                  ) : (
                    "Every number cites its source"
                  )}
                </span>
                <Link href={caseHref(lc)} className="studio-hero-card-link">
                  Open
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden />
                </Link>
              </div>
            </aside>

            <div className="flex w-full flex-col justify-between gap-8 md:flex-row md:items-end">
              <div className="flex flex-col items-start gap-3.5">
                <p className="intro studio-tape" style={{ ["--d" as string]: "0.1s" }}>
                  <span className="studio-live-dot" aria-hidden />
                  {tape}
                </p>
                <p
                  className="intro studio-label mb-4 md:mb-6"
                  style={{ ["--d" as string]: "0.15s", ["--y" as string]: "14px" }}
                >
                  [ Evidence-first research ]
                </p>
                <h1 className="intro studio-h1" style={{ ["--d" as string]: "0.28s", ["--y" as string]: "22px" }}>
                  Less noise.
                  <br />
                  More evidence.
                </h1>
              </div>
              <div className="intro md:w-[320px]" style={{ ["--d" as string]: "0.45s" }}>
                <p className="studio-body !text-[15px] !leading-[1.4]">
                  When a shock hits a market, AYVID finds the companies exposed to it and ties every number to the filing
                  it came from.
                </p>
                <div className="mt-6 flex flex-wrap items-center gap-2.5">
                  <Link href="/research" className="studio-cta">
                    Try the workspace
                    <span className="studio-cta-orb">
                      <ArrowRight className="h-4 w-4" aria-hidden />
                    </span>
                  </Link>
                  <Link href={caseHref(lc)} className="studio-ghost">
                    See a live case
                  </Link>
                </div>
                <p className="studio-muted mt-6 font-mono text-[10px] uppercase tracking-[0.18em]">
                  © 2026 · Research only · No orders
                </p>
                <p className="studio-pulse studio-muted mt-4 hidden items-center gap-2 md:flex">
                  <ArrowDown className="h-3.5 w-3.5" aria-hidden />
                  <span className="font-mono text-[10px] uppercase tracking-[0.2em]">Scroll</span>
                </p>
              </div>
            </div>
          </section>

          {/* 02 / The shock */}
          <section data-studio-section="1" className="flex min-h-[100svh] items-center px-6 pb-40 pt-32 md:px-12 md:pt-40">
            <div className="grid w-full grid-cols-1 items-start gap-10 lg:grid-cols-12 lg:gap-16">
              <div className="lg:col-span-7">
                <Reveal as="p" className="studio-label">
                  [ 02 / The shock ]
                </Reveal>
                <Reveal as="h2" delay={0.1} className="studio-h2 mt-6">
                  When a market
                  <br />
                  lets go.
                </Reveal>
                <Reveal as="p" delay={0.2} className="studio-body mt-8 max-w-lg">
                  It might be an outage, a supply bottleneck or a new export rule. As you scroll, the surface gives way
                  where the shock lands, and the ripples reach every company that depends on the one at the centre.
                </Reveal>
              </div>
              <Reveal delay={0.25} className="flex flex-col gap-3.5 lg:col-span-5 lg:pt-3">
                {SHOCK_CARDS.map((c) => (
                  <Card key={c.n}>
                    <div className="flex items-center gap-3">
                      <span className="studio-muted font-mono text-[10px]">{c.n}</span>
                      <span className="studio-muted font-mono text-[10px] uppercase tracking-[0.15em]">{c.k}</span>
                      <span className="studio-dot ml-auto" aria-hidden />
                    </div>
                    <p className="mt-3 text-[18px] font-semibold text-[#f5f7fb]">{c.v}</p>
                    <p className="studio-muted mt-1 text-[13px] font-medium leading-snug">{c.d}</p>
                  </Card>
                ))}
              </Reveal>
            </div>
          </section>

          {/* 03 / The map */}
          <section data-studio-section="2" className="flex min-h-[100svh] flex-col justify-between px-6 py-36 md:px-12 md:py-44">
            <div>
              <Reveal as="p" className="studio-label">
                [ 03 / The map ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h2 mt-6 max-w-2xl">
                Chaos, then form.
              </Reveal>
            </div>
            <div className="mt-16 max-w-sm self-end text-left md:text-right">
              <Reveal as="p" delay={0.15} className="studio-body">
                Once the surface settles, the exposure shows up as a map. This one is {lc.short}: {lc.root} at the
                centre, {lc.exposure.slice(0, 3).map((e) => e.ticker).join(", ")} and the rest one step out, and the
                companies behind them further along. Each link is ranked by how much one company depends on the other.
              </Reveal>
              <Reveal delay={0.28} className="mt-7">
                <Link href={caseHref(lc)} className="studio-pill group">
                  Trace {lc.short}
                  <span className="studio-orb">
                    <ArrowUpRight className="h-4 w-4 transition-transform duration-500 group-hover:rotate-45" aria-hidden />
                  </span>
                </Link>
              </Reveal>
            </div>
          </section>

          {/* 04 / Conviction */}
          <section
            data-studio-section="3"
            className="mx-auto flex min-h-[100svh] max-w-3xl flex-col items-center justify-center px-6 py-36 text-center md:px-12 md:py-44"
          >
            <Reveal as="p" className="studio-label">
              [ 04 / Conviction ]
            </Reveal>
            <Reveal as="h2" delay={0.12} className="studio-h2 mt-7 !text-[2.8rem] sm:!text-7xl md:!text-[88px]">
              And then,
              <br />
              conviction.
            </Reveal>
            <Reveal as="p" delay={0.24} className="studio-body mx-auto mt-8 max-w-md">
              The noise drops away and one line is left: a thesis where every claim has a source and every number has
              been checked.
            </Reveal>
          </section>
        </div>

        <div data-studio-end />

        <div className="studio-paper">
          {/* Try it */}
          <section className="px-6 pb-24 md:px-12 md:pb-32">
            <div className="mx-auto grid max-w-[1240px] gap-10 lg:grid-cols-12 lg:items-end">
              <div className="lg:col-span-5">
                <Reveal as="p" className="studio-label">
                  [ Try it ]
                </Reveal>
                <Reveal as="h2" delay={0.1} className="studio-h3 mt-6">
                  Ask one question. Every source is one click away.
                </Reveal>
                <Reveal as="p" delay={0.18} className="studio-small mt-6 max-w-md">
                  General AI tools summarise the headline and guess at the arithmetic. AYVID computes each figure from SEC
                  filings in code, links every sentence to its source, and re-checks your thesis when new data comes in.
                  It&apos;s a research tool: it places no orders and makes no return predictions.
                </Reveal>
              </div>
              <Reveal delay={0.2} className="lg:col-span-7">
                <Card className="studio-card-solid">
                  <div className="p-1 md:p-3">
                    <ResearchLauncher first={lc.query} />
                  </div>
                </Card>
              </Reveal>
            </div>
          </section>

          {/* Live cases */}
          <section className="px-6 pb-24 md:px-12 md:pb-32">
            <div className="mx-auto max-w-[1240px]">
              <Reveal as="p" className="studio-label">
                [ Live cases ]
              </Reveal>
              <ul className="mt-8 grid gap-4 md:grid-cols-2">
                {liveCases(lc).map((c, i) => (
                  <Reveal as="li" key={c.title} delay={i * 0.1} className="clip-pill">
                    <Link href={c.href} className="studio-card studio-card-solid group block h-full">
                      <div className="studio-card-inner !p-7 md:!p-9">
                        <p className="font-mono text-[10px] uppercase tracking-[0.2em] text-[#0e2ac5]">{c.tag}</p>
                        <h3 className="mt-4 text-[24px] font-medium leading-tight tracking-tight text-[#0a0a0a] md:text-[28px]">
                          {c.title}
                        </h3>
                        <p className="mt-3 font-mono text-[12px] text-neutral-700">{c.path}</p>
                        <p className="mt-4 text-[15px] font-medium leading-relaxed text-neutral-600">{c.body}</p>
                        <span className="mt-6 inline-flex items-center gap-3 text-[14px] font-medium text-[#0a0a0a]">
                          Run it live
                          <span className="studio-orb h-8 w-8">
                            <ArrowUpRight className="h-4 w-4 transition-transform duration-500 group-hover:rotate-45" aria-hidden />
                          </span>
                        </span>
                      </div>
                    </Link>
                  </Reveal>
                ))}
              </ul>
            </div>
          </section>

          {/* The research loop */}
          <section className="px-6 pb-24 md:px-12 md:pb-32">
            <div className="mx-auto max-w-[1240px]">
              <Reveal as="p" className="studio-label">
                [ How it works ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h3 mt-6 max-w-[22ch]">
                Ask, retrieve, verify, analyse, inspect, monitor.
              </Reveal>
              <ol className="mt-12 grid gap-3.5 md:grid-cols-2 lg:grid-cols-3">
                {LOOP.map((s, i) => (
                  <Reveal as="li" key={s.k} delay={(i % 3) * 0.08}>
                    <Card className="h-full">
                      <div className="flex items-center gap-3">
                        <span className="font-mono text-[10px] text-neutral-500">0{i + 1}</span>
                        <span className="studio-dot ml-auto" aria-hidden />
                      </div>
                      <h3 className="mt-3 text-[20px] font-semibold text-[#0a0a0a]">{s.k}</h3>
                      <p className="mt-2 text-[14px] font-medium leading-relaxed text-neutral-600">{s.v}</p>
                    </Card>
                  </Reveal>
                ))}
              </ol>
            </div>
          </section>

          {/* Provenance */}
          <section className="px-6 pb-24 md:px-12 md:pb-32">
            <div className="mx-auto grid max-w-[1240px] gap-10 lg:grid-cols-2 lg:items-end">
              <div>
                <Reveal as="p" className="studio-label">
                  [ Provenance you can audit ]
                </Reveal>
                <Reveal as="h2" delay={0.1} className="studio-h3 mt-6">
                  Models never write the numbers.
                </Reveal>
                <Reveal as="p" delay={0.18} className="studio-small mt-6 max-w-[56ch]">
                  AYVID treats a reported figure, a computed ratio, a management statement and a model&apos;s
                  interpretation as different kinds of evidence, and labels each sentence with the kind it is. Stale data
                  carries its as-of date, and a claim it can&apos;t cite gets dropped.
                </Reveal>
              </div>
              <Reveal delay={0.2}>
                <Card className="studio-card-solid">
                  <ul className="divide-y divide-neutral-900/10">
                    {STATES.map((s) => (
                      <li key={s.m} className="flex items-baseline justify-between py-3.5">
                        <span className="text-[16px] font-medium text-[#0a0a0a]">{s.k}</span>
                        <span className="font-mono text-[11px] tracking-[0.15em] text-[#0e2ac5]">{s.m}</span>
                      </li>
                    ))}
                  </ul>
                </Card>
              </Reveal>
            </div>
          </section>

          {/* Shock Lab proof */}
          <section className="px-6 pb-24 md:px-12 md:pb-32">
            <div className="mx-auto max-w-[1240px]">
              <Reveal as="p" className="studio-label">
                [ Shock Lab · 20 historical shocks, 2018 to 2025 ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h3 mt-6 max-w-[26ch]">
                We&rsquo;re rerunning eight years of shocks, point-in-time.
              </Reveal>
              <ul className="mt-12 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
                {PROOF.map((p, i) => (
                  <Reveal as="li" key={p.k} delay={i * 0.08}>
                    <Card className="h-full">
                      <p className="text-[18px] font-semibold leading-tight tracking-tight text-[#0a0a0a]">{p.v}</p>
                      <p className="mt-3 text-[13px] leading-relaxed text-neutral-500">{p.k}</p>
                    </Card>
                  </Reveal>
                ))}
              </ul>
              <Reveal as="p" delay={0.1} className="studio-small mt-8 max-w-[72ch]">
                Our first backtest mixed real trades with simulated ones and picked the exposed companies in hindsight, so
                we took its figures down. The rerun covers the same 20 shocks under these four rules, and we&rsquo;ll publish
                the losses with the wins. It tests whether the graph finds the right companies; it says nothing about alpha.
              </Reveal>
              <Reveal delay={0.15} className="mt-8">
                <Link href="/console/live-shock?demo=1" className="studio-pill studio-pill-solid group">
                  Inspect the Shock Lab
                  <span className="studio-orb">
                    <ArrowRight className="h-4 w-4" aria-hidden />
                  </span>
                </Link>
              </Reveal>
            </div>
          </section>

          {/* Architecture */}
          <section className="px-6 pb-28 md:px-12 md:pb-40">
            <div className="mx-auto max-w-[1240px]">
              <Reveal as="p" className="studio-label">
                [ Architecture ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h3 mt-6 max-w-[24ch]">
                Code computes the numbers. Models help write around them.
              </Reveal>
              <dl className="mt-12 grid gap-x-10 gap-y-10 md:grid-cols-2">
                {STACK.map((s, i) => (
                  <Reveal key={s.k} delay={(i % 2) * 0.08} className="border-t border-neutral-900/10 pt-5">
                    <dt className="font-mono text-[10px] uppercase tracking-[0.25em] text-[#0e2ac5]">{s.k}</dt>
                    <dd className="mt-3 text-[15px] font-medium leading-relaxed text-neutral-600">{s.v}</dd>
                  </Reveal>
                ))}
              </dl>
              <Reveal delay={0.1} className="mt-16 flex flex-wrap gap-2.5">
                <Link href="/research" className="studio-pill studio-pill-solid group">
                  Open the workspace
                  <span className="studio-orb">
                    <ArrowRight className="h-4 w-4" aria-hidden />
                  </span>
                </Link>
                <Link href="/approach" className="studio-pill group">
                  How it works
                  <span className="studio-orb">
                    <ArrowUpRight className="h-4 w-4" aria-hidden />
                  </span>
                </Link>
              </Reveal>
            </div>
          </section>
        </div>
      </div>
    </>
  );
}
