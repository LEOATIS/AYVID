import { NextResponse, type NextRequest } from "next/server";
import { ACCESS_COOKIE, ACCESS_PAGE, accessToken } from "@/lib/access";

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

  if (isApi(path)) {
    if (under(path, BLOCKED_API) || (under(path, READ_ONLY_API) && !READ_METHODS.has(req.method))) {
      return NextResponse.json({ detail: "Not available through the site" }, { status: 403 });
    }
    if (!allowed) return NextResponse.json({ detail: "Internal access required" }, { status: 401 });
    const headers = new Headers(req.headers);
    headers.delete("x-api-key");
    const key = (process.env.AYVID_API_KEY || "").trim();
    if (key && !publicApi) headers.set("x-api-key", key);
    return NextResponse.next({ request: { headers } });
  }

  if (allowed) return NextResponse.next();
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
