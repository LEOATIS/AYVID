/**
 * Signed research-workspace identity (Edge middleware, Web Crypto only).
 *
 * Each browser gets a random workspace id in an HttpOnly cookie together with
 * HMAC-SHA256(AYVID_WORKSPACE_SECRET, "ayvid-workspace-v1:" + id). The
 * middleware forwards the id and signature to the backend, which checks the
 * signature with the same secret (backend/core/workspace_auth.py). The secret
 * is server-only: never prefix it with NEXT_PUBLIC_.
 */
export const WORKSPACE_COOKIE = "ayvid_ws";
export const WORKSPACE_MAX_AGE_SEC = 60 * 60 * 24 * 365;
export const WORKSPACE_HEADER = "x-workspace-id";
export const WORKSPACE_SIG_HEADER = "x-workspace-signature";
/** Client-sent identity headers the proxy always strips. */
export const IDENTITY_HEADERS = [WORKSPACE_HEADER, WORKSPACE_SIG_HEADER, "x-user-id"];

const LABEL = "ayvid-workspace-v1:";
const ID_RE = /^ws_[0-9a-f]{32}$/;
const SIG_RE = /^[0-9a-f]{64}$/;

const hex = (buf: ArrayBuffer | Uint8Array) =>
  Array.from(buf instanceof Uint8Array ? buf : new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");

export async function signWorkspace(id: string, secret: string): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", key, enc.encode(LABEL + id)));
}

export function newWorkspaceId(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return `ws_${hex(bytes)}`;
}

/** Constant-time compare of two equal-length hex strings. */
function sameHex(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export type WorkspaceIdentity = { id: string; signature: string; issued: boolean };

/**
 * Verify the cookie ("<id>.<signature>") and return its identity, or mint a new
 * one when the cookie is missing, malformed or signed with another secret.
 */
export async function workspaceIdentity(cookie: string | undefined, secret: string): Promise<WorkspaceIdentity> {
  if (cookie) {
    const [id, sig] = cookie.split(".", 2);
    if (id && sig && ID_RE.test(id) && SIG_RE.test(sig) && sameHex(sig, await signWorkspace(id, secret))) {
      return { id, signature: sig, issued: false };
    }
  }
  const id = newWorkspaceId();
  return { id, signature: await signWorkspace(id, secret), issued: true };
}
