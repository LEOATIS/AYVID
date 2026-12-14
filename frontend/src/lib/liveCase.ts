/**
 * The home page's live case: the newest market shock and who it reaches first.
 *
 * Server-only. Asks the backend's public endpoint (which detects shocks from
 * news headlines and falls back to hand-checked cases) and revalidates every
 * five minutes. If the backend is slow or down, the newest hand-checked case
 * below is shown, so the hero is never empty. Keep FALLBACK in step with the
 * first case in backend/services/live_cases.json.
 */
import { researchHref } from "./queries";

export interface LiveCase {
  id: string;
  kind: string;
  title: string;
  short: string;
  root: string;
  event_date: string | null;
  summary: string;
  exposure: { ticker: string; role: string }[];
  moves: { ticker: string; label: string }[];
  query: string;
  sources: { name: string; url: string }[];
  mode: "curated" | "detected";
}

export const FALLBACK: LiveCase = {
  id: "nvda-ceo-2026-11",
  kind: "Leadership shock",
  title: "Jensen Huang resigns from Nvidia, then returns",
  short: "Jensen Huang's resignation and return",
  root: "NVDA",
  event_date: "2026-11-23",
  summary:
    "Huang resigned as CEO on Nov 12 amid reports about his personal life and national-security scrutiny, and CFO Colette Kress stepped in as interim CEO. On Nov 23 the board voted unanimously to reinstate him. NVDA fell as much as 14% the day he resigned and closed up 31.5% the day he returned.",
  exposure: [
    { ticker: "TSM", role: "Makes its chips" },
    { ticker: "SMCI", role: "Builds its servers" },
    { ticker: "AMD", role: "GPU rival" },
    { ticker: "AVGO", role: "Custom-chip rival" },
    { ticker: "MSFT", role: "Largest buyer" },
  ],
  moves: [
    { ticker: "NVDA", label: "-14% on Nov 12" },
    { ticker: "NVDA", label: "+31.5% on Nov 23" },
  ],
  query:
    "How did Jensen Huang's resignation as Nvidia CEO on Nov 12, 2026 and his reinstatement on Nov 23 propagate to its suppliers, rivals and largest buyers (NVDA, TSM, SMCI, AMD, AVGO, MSFT)?",
  sources: [
    {
      name: "Nvidia press release",
      url: "https://investor.nvidia.com/news/press-release-details/2026/NVIDIA-Board-Reinstates-Jensen-Huang-as-President-CEO-and-Board-Director/default.aspx",
    },
    { name: "Quartz timeline", url: "https://qz.com/how-nvidia-jensen-huang-crisis-unfolded" },
    {
      name: "Al Jazeera",
      url: "https://www.aljazeera.com/economy/2026/11/23/nvidia-board-reinstates-jensen-huang-as-ceo",
    },
  ],
  mode: "curated",
};

const TICKER = /^[A-Z][A-Z0-9.\-]{0,9}$/;
const str = (v: unknown, max: number): string | null =>
  typeof v === "string" && v.trim() ? v.trim().slice(0, max) : null;

/** Accept only a well-formed case; anything odd falls back rather than rendering junk. */
export function parseLiveCase(raw: unknown): LiveCase | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const root = str(r.root, 10);
  const title = str(r.title, 140);
  const query = str(r.query, 400);
  if (!root || !TICKER.test(root) || !title || !query) return null;
  const exposure = (Array.isArray(r.exposure) ? r.exposure : [])
    .map((e) => ({ ticker: str((e as Record<string, unknown>)?.ticker, 10), role: str((e as Record<string, unknown>)?.role, 28) }))
    .filter((e): e is { ticker: string; role: string } => !!e.ticker && TICKER.test(e.ticker) && !!e.role)
    .slice(0, 5);
  if (exposure.length < 3) return null;
  const moves = (Array.isArray(r.moves) ? r.moves : [])
    .map((m) => ({ ticker: str((m as Record<string, unknown>)?.ticker, 10), label: str((m as Record<string, unknown>)?.label, 40) }))
    .filter((m): m is { ticker: string; label: string } => !!m.ticker && !!m.label)
    .slice(0, 3);
  const sources = (Array.isArray(r.sources) ? r.sources : [])
    .map((s) => ({ name: str((s as Record<string, unknown>)?.name, 40), url: str((s as Record<string, unknown>)?.url, 400) }))
    .filter((s): s is { name: string; url: string } => !!s.name && !!s.url && s.url.startsWith("https://"))
    .slice(0, 3);
  const date = str(r.event_date, 10);
  return {
    id: str(r.id, 80) ?? root.toLowerCase(),
    kind: str(r.kind, 32) ?? "Market shock",
    title,
    short: str(r.short, 60) ?? `the ${root} news`,
    root,
    event_date: date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : null,
    summary: str(r.summary, 320) ?? "",
    exposure,
    moves,
    query,
    sources,
    mode: r.mode === "detected" ? "detected" : "curated",
  };
}

/** The case to show now. Never throws. */
export async function getLiveCase(): Promise<LiveCase> {
  const base = (process.env.AYVID_API_BASE || "").trim().replace(/\/$/, "");
  if (!base) return FALLBACK;
  try {
    const res = await fetch(`${base}/api/v1/public/live-case`, {
      next: { revalidate: 300 },
      signal: AbortSignal.timeout(2500),
      headers: { accept: "application/json" },
    });
    if (!res.ok) return FALLBACK;
    return parseLiveCase(await res.json()) ?? FALLBACK;
  } catch {
    return FALLBACK;
  }
}

export const caseHref = (c: LiveCase) => researchHref(c.query);

/** "Nov 23, 2026" in UTC, or null. */
export function caseDate(c: LiveCase): string | null {
  if (!c.event_date) return null;
  const d = new Date(`${c.event_date}T00:00:00Z`);
  return Number.isNaN(d.getTime())
    ? null
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}
