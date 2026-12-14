// Forwards /api/engine/* to the GridFold engine (Mac mini or cloud VM), adding the engine token.
// The engine's address comes from ENGINE_URL, or from the address the engine registered
// itself (see register.ts) when it runs behind a tunnel whose address can change.
import { gzipSync } from "node:zlib";
import { get } from "@vercel/blob";

let cached: { url: string; at: number } | null = null;

async function engineUrl(fresh = false): Promise<string | null> {
  if (process.env.ENGINE_URL) return process.env.ENGINE_URL.replace(/\/$/, "");
  if (!fresh && cached && Date.now() - cached.at < 30_000) return cached.url;
  if (!process.env.BLOB_READ_WRITE_TOKEN) return null;
  try {
    // Private store: the tunnel address is readable only with the project's Blob token.
    const r = await get("engine/registration.json", { access: "private", useCache: false });
    if (!r || r.statusCode !== 200) return null;
    const j = JSON.parse(await new Response(r.stream).text()) as { url?: string };
    if (!j.url) return null;
    cached = { url: j.url.replace(/\/$/, ""), at: Date.now() };
    return cached.url;
  } catch {
    return null;
  }
}

async function handle(request: Request): Promise<Response> {
  const u = new URL(request.url);
  const path = u.searchParams.get("p") || "/health";
  if (!/^\/[A-Za-z0-9/_\-.]*$/.test(path)) return Response.json({ error: "Bad path" }, { status: 400 });
  const base = await engineUrl();
  if (!base) {
    return Response.json(
      { error: "The calculation engine is not connected right now.", offline: true },
      { status: 503 },
    );
  }
  const headers: Record<string, string> = { "x-engine-token": process.env.ENGINE_TOKEN || "" };
  // who is asking, so the engine can cap AI agent use per visitor (set here, not by the browser)
  const ip = request.headers.get("x-real-ip") || (request.headers.get("x-forwarded-for") || "").split(",")[0].trim();
  if (ip) {
    const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(ip + (process.env.ENGINE_TOKEN || "")));
    headers["x-client"] = Array.from(new Uint8Array(d)).slice(0, 8).map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  const ct = request.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  try {
    const init: RequestInit = { method: request.method, headers };
    if (request.method !== "GET" && request.method !== "HEAD") init.body = await request.arrayBuffer();
    let r = await fetch(base + path, { ...init, signal: AbortSignal.timeout(55_000) });
    // 530: the tunnel this address belonged to is gone (the engine restarted and registered a new one)
    if (r.status === 530 && !process.env.ENGINE_URL) {
      const again = await engineUrl(true);
      if (again && again !== base) r = await fetch(again + path, { ...init, signal: AbortSignal.timeout(55_000) });
      else {
        cached = null;
        return Response.json({ error: "The calculation engine is restarting. Try again in a minute.", offline: true }, { status: 503 });
      }
    }
    const body = await r.arrayBuffer();
    const out: Record<string, string> = { "content-type": r.headers.get("content-type") || "application/json", "cache-control": "no-store" };
    // national cases give results of several MB; compressed they stay well inside the function's 4.5 MB limit
    if (body.byteLength > 256 * 1024 && /\bgzip\b/.test(request.headers.get("accept-encoding") || "")) {
      const z = gzipSync(Buffer.from(body));
      return new Response(z, { status: r.status, headers: { ...out, "content-encoding": "gzip", vary: "accept-encoding" } });
    }
    return new Response(body, { status: r.status, headers: out });
  } catch {
    cached = null;
    return Response.json(
      { error: "The calculation engine did not answer. Its server may be restarting or offline.", offline: true },
      { status: 503 },
    );
  }
}

export function GET(request: Request) { return handle(request); }
export function POST(request: Request) { return handle(request); }
