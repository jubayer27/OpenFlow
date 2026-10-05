import { NextRequest } from "next/server";

export const dynamic = "force-dynamic";

async function proxy(request: NextRequest, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (path[0] !== "v1" && path[0] !== "health") {
    return Response.json({ detail: "Unknown API route" }, { status: 404 });
  }
  const base = process.env.COMPUTEFLOW_API_URL || "http://127.0.0.1:8000";
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (process.env.COMPUTEFLOW_API_KEY) headers.Authorization = `Bearer ${process.env.COMPUTEFLOW_API_KEY}`;
  if (request.headers.get("last-event-id")) headers["Last-Event-ID"] = request.headers.get("last-event-id")!;
  try {
    const response = await fetch(`${base}/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, {
      method: request.method, headers, cache: "no-store", signal: request.signal,
      body: ["POST", "PATCH", "PUT"].includes(request.method) ? await request.text() : undefined,
    });
    return new Response(response.body, {
      status: response.status,
      headers: { "Content-Type": response.headers.get("content-type") || "application/json",
        "Cache-Control": "no-cache", "X-Accel-Buffering": "no" },
    });
  } catch {
    return Response.json({ detail: "ComputeFlow API is disconnected. Start the API on port 8000." }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
