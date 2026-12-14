import { NextResponse, type NextRequest } from "next/server";
import { ACCESS_COOKIE, ACCESS_PAGE, accessToken } from "@/lib/access";
import {
  IDENTITY_HEADERS,
  WORKSPACE_COOKIE,
  WORKSPACE_HEADER,
  WORKSPACE_MAX_AGE_SEC,
  WORKSPACE_SIG_HEADER,
  type WorkspaceIdentity,
  workspaceIdentity,
} from "@/lib/workspace";

/** Read-only API paths the public site may call without the access cookie. */
const PUBLIC_API = ["/api/v1/public/", "/api/v1/system/build", "/api/v1/system/runner-info", "/api/v1/system/snapshot-info"];

const isApi = (path: string) => path.startsWith("/api/") || path.startsWith("/sse/");

/** Backend routes the site never calls. The proxy refuses them so the shared site
 *  password can't place orders, edit the graph or spend LLM budget on them. */
const BLOCKED_API = ["/api/v1/trade", "/api/v1/graph", "/api/v1/calibration"];
/** Dashboards the Shock Lab reads; the proxy lets through reads only. */
const READ_ONLY_API = ["/api/v1/live", "/api/v1/system", "/api/v1/sse", "/sse/"];
const under = (path: string, prefixes: string[]) =>
  prefixes.some((p) => path === p || path.startsWith(p.endsWith("/") ? p : `${p}/`));
const READ_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/** Persist a freshly minted workspace id: HttpOnly so page scripts can't read or forge it. */
function setWorkspaceCookie(res: NextResponse, ident: WorkspaceIdentity | null) {
  if (!ident?.issued) return;
  res.cookies.set(WORKSPACE_COOKIE, `${ident.id}.${ident.signature}`, {
    httpOnly: true,
    secure: true,
    sameSite: "lax",
    path: "/",
    maxAge: WORKSPACE_MAX_AGE_SEC,
  });
}

/**
 * Workspace, Shock Lab and the API proxy are internal-only.
 * Pages without a valid access cookie go to the internal-access page; API calls get 401.
 * API calls that pass are forwarded with the backend key from the server env, so the
 * key never ships in the browser bundle.
 */
export async function middleware(req: NextRequest) {
  const path = req.nextUrl.pathname;
  const password = process.env.ACCESS_PASSWORD;
  const cookie = req.cookies.get(ACCESS_COOKIE)?.value;
  const publicApi = PUBLIC_API.some((p) => path.startsWith(p));
  const allowed = publicApi || (!!password && !!cookie && cookie === (await accessToken(password)));
  // Research workspace identity: a random id signed with the server-only
  // AYVID_WORKSPACE_SECRET. Unset secret = no identity is forwarded and the
  // backend applies its own rule (dev fallback, or refusal when auth is required).
  const wsSecret = (process.env.AYVID_WORKSPACE_SECRET || "").trim();
  const ident =
    wsSecret && allowed && !publicApi
      ? await workspaceIdentity(req.cookies.get(WORKSPACE_COOKIE)?.value, wsSecret)
      : null;

  if (isApi(path)) {
    if (under(path, BLOCKED_API) || (under(path, READ_ONLY_API) && !READ_METHODS.has(req.method))) {
      return NextResponse.json({ detail: "Not available through the site" }, { status: 403 });
    }
    if (!allowed) return NextResponse.json({ detail: "Internal access required" }, { status: 401 });
    const headers = new Headers(req.headers);
    headers.delete("x-api-key");
    // Never forward a client-chosen workspace or user: only the signed id below.
    for (const h of IDENTITY_HEADERS) headers.delete(h);
    const key = (process.env.AYVID_API_KEY || "").trim();
    if (key && !publicApi) headers.set("x-api-key", key);
    if (ident) {
      headers.set(WORKSPACE_HEADER, ident.id);
      headers.set(WORKSPACE_SIG_HEADER, ident.signature);
    }
    const res = NextResponse.next({ request: { headers } });
    setWorkspaceCookie(res, ident);
    return res;
  }

  if (allowed) {
    const res = NextResponse.next();
    setWorkspaceCookie(res, ident);
    return res;
  }
  const url = req.nextUrl.clone();
  url.pathname = ACCESS_PAGE;
  url.search = `?next=${encodeURIComponent(path + req.nextUrl.search)}`;
  return NextResponse.redirect(url);
}

// Keep the page prefixes in sync with PROTECTED_PREFIXES in lib/access.ts.
export const config = {
  matcher: [
    "/research/:path*",
    "/companies/:path*",
    "/theses/:path*",
    "/screener/:path*",
    "/watchlists/:path*",
    "/console/:path*",
    "/api/:path*",
    "/sse/:path*",
  ],
};
