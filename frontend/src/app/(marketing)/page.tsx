import Link from "next/link";
import type { ReactNode } from "react";
import { ArrowDown, ArrowRight, ArrowUpRight, MousePointer2 } from "lucide-react";
import { ResearchLauncher } from "@/components/marketing/ResearchLauncher";
import { StudioField } from "@/components/marketing/studio/StudioField";
import { INTRO_BOOT } from "@/components/marketing/studio/boot";
import { Reveal } from "@/components/marketing/studio/Reveal";
import { OUTAGE_QUERY, PACKAGING_QUERY, researchHref } from "@/lib/queries";

export const metadata = {
  title: { absolute: "AYVID — Evidence-first AI financial research" },
  description:
    "When a shock hits the market, AYVID traces who is exposed one, two and three steps away, and proves every number from the SEC filing it came from.",
};

const SHOCK_CARDS = [
  { n: "01", k: "Exposure", v: "One, two, three steps away", d: "Suppliers, customers and competitors, ranked by dependence." },
  { n: "02", k: "Evidence", v: "Filing or calculation", d: "Every number cited, or it is not shown." },
  { n: "03", k: "Shock Lab", v: "Paper only", d: "Replays historical shocks. Never places orders." },
];

const LIVE_CASES = [
  {
    tag: "Live case · Cloud outage",
    title: "Microsoft Azure and Microsoft 365 outage",
    path: "MSFT → GOOGL · AMZN · DDOG · CRWD · NET",
    body: "Who absorbs the shock: cloud substitutes, observability and security vendors, each link with its timing and what would prove it wrong.",
    href: researchHref(OUTAGE_QUERY),
  },
  {
    tag: "Live case · Semiconductors",
    title: "TSMC advanced-packaging bottleneck",
    path: "TSM → NVDA · AVGO · MSFT",
    body: "How a CoWoS capacity squeeze reaches NVIDIA's margins, Broadcom's custom chips and the hyperscalers that buy them.",
    href: researchHref(PACKAGING_QUERY),
  },
];

const LOOP = [
  { k: "Ask", v: "A question about a company, an event or a comparison. Tickers are resolved per exchange; ambiguity is surfaced, not guessed." },
  { k: "Retrieve", v: "Income statement, balance sheet and cash flow live from SEC EDGAR, daily prices from a live feed, and the supply-chain graph." },
  { k: "Verify", v: "Margins, growth, volatility and drawdown are computed in Python. Period, currency and scale mismatches are refused." },
  { k: "Analyse", v: "Shocks propagate through supplier, customer and competitor links, ranked by how much each company depends on the other." },
  { k: "Inspect", v: "Click any citation to see the filing, its accession number and timestamp, or the formula and inputs behind a number." },
  { k: "Monitor", v: "Save a thesis with the conditions that would break it. “What changed?” re-checks them; missing data reads unknown, never zero." },
];

const STATES = [
  { k: "Reported fact", m: "RPT" },
  { k: "Deterministic calculation", m: "CALC" },
  { k: "Management statement", m: "MGMT" },
  { k: "Model interpretation", m: "INTERP" },
  { k: "Unverified hypothesis", m: "HYP" },
];

const PROOF = [
  { v: "+33.43%", k: "Graph-filtered, compounded", tone: "text-[#16865a]" },
  { v: "−99.98%", k: "Naive, every ticker daily", tone: "text-[#e0294a]" },
  { v: "1,392", k: "Trades (vs 16,168 naive)", tone: "text-[#0a0a0a]" },
  { v: "63.7%", k: "Win rate", tone: "text-[#0a0a0a]" },
];

const STACK = [
  { k: "Synthesis", v: "Google Gemini 4: Hydrogen writes answer summaries, Argon reasons through multi-hop shocks, Carbon reads long 10-K filings. Without a key the engine runs fully deterministically." },
  { k: "Guardrails", v: "Prompt-injection sanitiser, a boundary that refuses trade execution and return guarantees, and a citation-and-number check on every model sentence." },
  { k: "Cloud", v: "API on Google Cloud Run, execution VM on Compute Engine, images in Artifact Registry, keys in Secret Manager, keyless deploys via Workload Identity Federation." },
  { k: "Isolation", v: "The research workspace has no import path to the execution engine (enforced in CI). The Shock Lab is paper only." },
];

function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <div className={`studio-card ${className}`}>
      <div className="studio-card-inner">{children}</div>
    </div>
  );
}

export default function HomePage() {
  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: INTRO_BOOT }} />
      <StudioField />

      <div className="relative z-10 -mt-20 md:-mt-24">
        {/* 01 — Hero */}
        <section data-studio-section="0" className="flex min-h-[100svh] items-end px-6 pb-12 md:px-12 md:pb-14">
          <div className="flex w-full flex-col justify-between gap-8 md:flex-row md:items-end">
            <div className="flex flex-col items-start gap-3.5">
              <p
                className="intro mb-4 text-xs font-medium uppercase tracking-[0.05em] text-[#0e2ac5] md:mb-6 md:text-[14px]"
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
            <div className="intro md:w-[280px]" style={{ ["--d" as string]: "0.45s" }}>
              <p className="text-[15px] font-medium leading-[1.35] text-[#0a0a0a]">
                When a shock hits the market, AYVID traces who is exposed and proves every number from the filing it came
                from.
              </p>
              <p className="mt-5 font-mono text-[10px] uppercase tracking-[0.18em] text-neutral-500">
                © 2026 — Research only · No orders
              </p>
              <p className="studio-pulse mt-4 hidden items-center gap-2 text-neutral-500 md:flex">
                <ArrowDown className="h-3.5 w-3.5" aria-hidden />
                <span className="font-mono text-[10px] uppercase tracking-[0.2em]">Scroll</span>
              </p>
            </div>
          </div>
        </section>

        {/* 02 — The shock */}
        <section data-studio-section="1" className="flex min-h-[100svh] items-center px-6 pb-40 pt-32 md:px-12 md:pt-40">
          <div className="grid w-full grid-cols-1 items-start gap-10 lg:grid-cols-12 lg:gap-16">
            <div className="lg:col-span-7">
              <Reveal as="p" className="studio-label">
                [ 02 — The shock ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h2 mt-6">
                When a market
                <br />
                lets go.
              </Reveal>
              <Reveal as="p" delay={0.2} className="studio-body mt-8 max-w-lg">
                An outage, a bottleneck, a new export rule. Keep scrolling and the field falls the way a shock moves
                through a market: fast, uneven, and hardest on whoever depends on the company at the centre.
              </Reveal>
            </div>
            <Reveal delay={0.25} className="flex flex-col gap-3.5 lg:col-span-5 lg:pt-3">
              {SHOCK_CARDS.map((c) => (
                <Card key={c.n}>
                  <div className="flex items-center gap-3">
                    <span className="font-mono text-[10px] text-neutral-500">{c.n}</span>
                    <span className="font-mono text-[10px] uppercase tracking-[0.15em] text-neutral-400">{c.k}</span>
                    <span className="studio-dot ml-auto" aria-hidden />
                  </div>
                  <p className="mt-3 text-[18px] font-semibold text-[#0a0a0a]">{c.v}</p>
                  <p className="mt-1 text-[13px] font-medium text-neutral-500">{c.d}</p>
                </Card>
              ))}
            </Reveal>
          </div>
        </section>

        {/* 03 — The thesis */}
        <section data-studio-section="2" className="flex min-h-[100svh] flex-col justify-between px-6 py-36 md:px-12 md:py-44">
          <div>
            <Reveal as="p" className="studio-label">
              [ 03 — The thesis ]
            </Reveal>
            <Reveal as="h2" delay={0.1} className="studio-h2 mt-6 max-w-2xl">
              Chaos, then form.
            </Reveal>
          </div>
          <div className="mt-16 max-w-sm self-end text-left md:text-right">
            <Reveal as="p" delay={0.15} className="studio-body">
              Out of the noise, the evidence settles into one shape: the A in AYVID. Move your cursor through it and
              watch it scatter and recover, the way a sound thesis holds up when you challenge it.
            </Reveal>
            <Reveal delay={0.28} className="mt-7">
              <span className="inline-flex items-center gap-2 rounded-full border border-white/55 bg-white/35 px-4 py-2.5 text-neutral-700 backdrop-blur-md">
                <MousePointer2 className="h-3.5 w-3.5" aria-hidden />
                <span className="font-mono text-[10px] uppercase tracking-[0.2em]">Swipe through it</span>
              </span>
            </Reveal>
          </div>
        </section>

        {/* 04 — Release */}
        <section
          data-studio-section="3"
          className="mx-auto flex min-h-[100svh] max-w-3xl flex-col items-center justify-center px-6 py-36 text-center md:px-12 md:py-44"
        >
          <Reveal as="p" className="studio-label">
            [ 04 — Release ]
          </Reveal>
          <Reveal as="h2" delay={0.12} className="studio-h2 mt-7 !text-[2.8rem] sm:!text-7xl md:!text-[88px]">
            And then,
            <br />
            conviction.
          </Reveal>
          <Reveal as="p" delay={0.24} className="studio-body mx-auto mt-8 max-w-md">
            The field lifts off and rushes past you until only the answer is left. Every claim traced. Every number
            proved.
          </Reveal>
        </section>

        <div data-studio-end />

        {/* Try it */}
        <section className="px-6 pb-24 md:px-12 md:pb-32">
          <div className="mx-auto grid max-w-[1240px] gap-10 lg:grid-cols-12 lg:items-end">
            <div className="lg:col-span-5">
              <Reveal as="p" className="studio-label">
                [ Try it ]
              </Reveal>
              <Reveal as="h2" delay={0.1} className="studio-h3 mt-6">
                One question. Every source one click away.
              </Reveal>
              <Reveal as="p" delay={0.18} className="studio-small mt-6 max-w-md">
                General AI tools summarise the headline and guess at the arithmetic. AYVID calculates every figure from
                SEC filings in code, links every sentence to its source, and keeps checking your thesis as new data
                lands. Research only: no orders, no return predictions.
              </Reveal>
            </div>
            <Reveal delay={0.2} className="lg:col-span-7">
              <Card className="studio-card-solid">
                <div className="p-1 md:p-3">
                  <ResearchLauncher />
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
              {LIVE_CASES.map((c, i) => (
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
              [ The research loop ]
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
                A reported figure, a computed ratio, a management statement and a model&apos;s interpretation are
                different kinds of evidence. AYVID labels each sentence with which one it is, shows stale data with its
                as-of date, and drops any claim it cannot cite instead of filling the gap.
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
              [ Shock Lab · 20 historical shocks, 2018–2025 ]
            </Reveal>
            <Reveal as="h2" delay={0.1} className="studio-h3 mt-6 max-w-[26ch]">
              The supply-chain graph, tested against eight years of shocks.
            </Reveal>
            <ul className="mt-12 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
              {PROOF.map((p, i) => (
                <Reveal as="li" key={p.k} delay={i * 0.08}>
                  <Card className="h-full">
                    <p className={`font-mono text-[30px] font-medium leading-none tracking-tight ${p.tone}`}>{p.v}</p>
                    <p className="mt-3 text-[13px] font-medium text-neutral-500">{p.k}</p>
                  </Card>
                </Reveal>
              ))}
            </ul>
            <Reveal as="p" delay={0.1} className="studio-small mt-8 max-w-[72ch]">
              Net of modelled IBKR commissions and slippage. Trading only the companies the graph surfaced, inside each
              shock window, returned +33.43% (best: +23.81% in the 2023 SVB crisis). The same engine trading every ticker
              daily, before risk gates, lost 99.98%, mostly to costs. The windows were chosen in hindsight, so this
              validates the graph and the cost model, not alpha; a blind out-of-sample test is on the roadmap.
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
              Deterministic where it matters, generative where it helps.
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
    </>
  );
}
