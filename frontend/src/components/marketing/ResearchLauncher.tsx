"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { ArrowRight, ArrowUpRight } from "lucide-react";
import { MARGIN_QUERY, OUTAGE_QUERY, PACKAGING_QUERY } from "@/lib/queries";

const SAMPLES = [OUTAGE_QUERY, PACKAGING_QUERY, MARGIN_QUERY];

/** Landing-page entry into the research workspace (internal access: the gate asks for the password). */
export function ResearchLauncher({ first }: { first?: string } = {}) {
  const router = useRouter();
  // The live case's question leads, then the standing samples.
  const samples = first ? [first, ...SAMPLES.filter((x) => x !== first)].slice(0, 3) : SAMPLES;
  const [q, setQ] = useState(samples[0]);
  const go = (query: string) => router.push(`/research?q=${encodeURIComponent(query)}&run=1`);

  return (
    <div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (q.trim().length >= 3) go(q.trim());
        }}
      >
        <label htmlFor="launch-q" className="studio-label">
          Try a live research query
        </label>
        <div className="mt-4 flex flex-col gap-2.5 sm:flex-row">
          <input
            id="launch-q"
            name="query"
            autoComplete="off"
            className="min-w-0 flex-1 rounded-full border border-white/70 bg-white/60 px-5 py-3 text-[15px] font-medium text-[#0a0a0a] shadow-[inset_0_1px_2px_rgba(10,10,10,0.06)] outline-none transition-shadow placeholder:text-neutral-400 focus:shadow-[0_0_0_3px_rgba(47,105,255,0.25)]"
            value={q}
            maxLength={1000}
            onChange={(e) => setQ(e.target.value)}
          />
          <button type="submit" className="studio-pill studio-pill-solid group justify-between">
            Run research
            <span className="studio-orb">
              <ArrowRight className="h-4 w-4" aria-hidden />
            </span>
          </button>
        </div>
      </form>
      <ul className="mt-5 flex flex-col gap-2">
        {samples.map((s) => (
          <li key={s}>
            <button
              type="button"
              onClick={() => go(s)}
              className="group flex w-full items-start gap-2 text-left text-[14px] font-medium leading-snug text-neutral-600 transition-colors hover:text-[#0a0a0a]"
            >
              <ArrowUpRight className="mt-0.5 h-3.5 w-3.5 flex-none text-[#0e2ac5]" aria-hidden />
              <span>{s}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
