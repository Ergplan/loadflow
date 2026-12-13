// The engine calls this on start-up to publish its current address (for tunnels whose
// address changes on restart). Protected by the same shared engine token.
import { put } from "@vercel/blob";

export async function POST(request: Request): Promise<Response> {
  if (!process.env.ENGINE_TOKEN || request.headers.get("x-engine-token") !== process.env.ENGINE_TOKEN) {
    return Response.json({ error: "Not allowed" }, { status: 401 });
  }
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    return Response.json({ error: "Blob storage is not connected to this project." }, { status: 501 });
  }
  const { url } = (await request.json()) as { url?: string };
  if (!url || !/^https:\/\/[a-z0-9.-]+(:\d+)?$/i.test(url)) {
    return Response.json({ error: "url must be an https origin" }, { status: 400 });
  }
  await put("engine/registration.json", JSON.stringify({ url, at: new Date().toISOString() }), {
    access: "private", addRandomSuffix: false, allowOverwrite: true, contentType: "application/json",
  });
  return Response.json({ ok: true, url });
}
