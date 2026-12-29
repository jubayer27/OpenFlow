import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

async function proxy(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const allowedHosts = (process.env.COMPUTEFLOW_DASHBOARD_HOSTS || "127.0.0.1,localhost")
    .split(",").map(host => host.trim());
  // Next normalizes nextUrl to its listening address; the browser uses Host.
  const host = request.headers.get("host") || "";
  let incomingURL: URL;
  try { incomingURL = new URL(`${request.nextUrl.protocol}//${host}`); }
  catch { return Response.json({ detail: "Dashboard host is not allowed" }, { status: 400 }); }
  if (incomingURL.host !== host.toLowerCase() || !allowedHosts.includes(incomingURL.hostname)) {
    return Response.json({ detail: "Dashboard host is not allowed" }, { status: 400 });
  }
  const origin = request.headers.get("origin");
  if (request.headers.get("sec-fetch-site") === "cross-site" ||
      (origin !== null && origin !== incomingURL.origin)) {
    return Response.json({ detail: "Browser origin is not allowed" }, { status: 403 });
  }
  const { path } = await context.params;
  if (path[0] !== "v1" && path[0] !== "health") {
    return Response.json({ detail: "Unknown API route" }, { status: 404 });
  }
  const base = process.env.COMPUTEFLOW_API_URL || "http://127.0.0.1:8000";
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (process.env.COMPUTEFLOW_API_KEY) headers.Authorization = `Bearer ${process.env.COMPUTEFLOW_API_KEY}`;
  if (request.headers.get("last-event-id")) headers["Last-Event-ID"] = request.headers.get("last-event-id")!;
  if (request.headers.get("idempotency-key")) headers["Idempotency-Key"] = request.headers.get("idempotency-key")!;
  if (request.headers.get("range")) headers.Range = request.headers.get("range")!;
  // Files for a video can be large, so they pass through without being held in memory.
  const upload = request.method === "POST" && path[1] === "videos" && path[3] === "assets" && path.length === 4;
  if (upload) headers["Content-Type"] = "application/octet-stream";
  const body = upload ? request.body
    : ["POST", "PATCH", "PUT"].includes(request.method) ? await request.text() : undefined;
  try {
    const response = await fetch(`${base}/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, {
      method: request.method, headers, cache: "no-store", signal: request.signal,
      body, ...(upload ? { duplex: "half" } : {}),
    } as RequestInit);
    const answer = new Headers({ "Content-Type": response.headers.get("content-type") || "application/json",
      "Cache-Control": "no-cache", "X-Accel-Buffering": "no" });
    if (response.headers.has("accept-ranges")) {
      // A video player asks for parts of the file, so that the owner can jump to any scene.
      for (const name of ["accept-ranges", "content-range", "content-length"]) {
        const value = response.headers.get(name);
        if (value) answer.set(name, value);
      }
    }
    return new Response(response.body, { status: response.status, headers: answer });
  } catch {
    return Response.json({ detail: "ComputeFlow API is disconnected. Start the API on port 8000." }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
export const PUT = proxy;
