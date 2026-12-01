// The chat UI as one Lambda: serves the page and its three API routes on a Function URL.
//
//   GET  /                the page
//   GET  /api/config      the settings (from this function's environment variables)
//   POST /api/token       proxies the PingOne token exchange (PingOne blocks browser CORS there)
//   POST /api/invocations proxies agent calls, streaming the SSE reply through
//
// The user's token (aud = the runtime) is accepted by the runtime's CUSTOM_JWT authorizer, so the
// agent proxy is a plain bearer call: no SigV4, no AWS credentials in the UI.
import { readFileSync } from "node:fs";

const env = process.env;
const PAGE = readFileSync(new URL("./index.html", import.meta.url));

export const handler = awslambda.streamifyResponse(async (event, responseStream) => {
  const method = event.requestContext.http.method;
  const rawPath = event.requestContext.http.path;
  // Headers first, then write the body in chunks and end the stream.
  const pipe = (status, contentType, body) => {
    awslambda.HttpResponseStream.from(responseStream, { statusCode: status, headers: { "content-type": contentType } });
    if (body !== undefined) responseStream.write(body);
    responseStream.end();
  };

  if (method === "GET" && (rawPath === "/" || rawPath === "/index.html"))
    return pipe(200, "text/html", PAGE);

  if (method === "GET" && rawPath === "/api/config")
    return pipe(200, "application/json", JSON.stringify({
      envId: env.PINGONE_ENV_ID,
      authBase: env.PINGONE_AUTH_BASE,
      clientId: env.PINGONE_CHAT_CLIENT_ID,
    }));

  if (method === "POST" && rawPath === "/api/token") {
    const { code, verifier } = JSON.parse(event.body);
    const body = new URLSearchParams({
      grant_type: "authorization_code", client_id: env.PINGONE_CHAT_CLIENT_ID,
      redirect_uri: `${origin(event)}/`, code, code_verifier: verifier,
    });
    const res = await fetch(`${env.PINGONE_AUTH_BASE}/token`, {
      method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" }, body,
    });
    return pipe(res.status, "application/json", await res.text());
  }

  if (method === "POST" && rawPath === "/api/invocations") {
    const { sessionId } = JSON.parse(event.body ?? "{}");
    const res = await fetch(`${env.AGENT_RUNTIME_URL}?qualifier=DEFAULT`, {
      method: "POST",
      headers: {
        authorization: event.headers.authorization ?? "",
        "content-type": "application/json",
        accept: "text/event-stream",
        "x-amzn-bedrock-agentcore-runtime-session-id": sessionId ?? "",
      },
      body: event.body,
    });
    if (!res.ok || !res.body) {
      return pipe(res.status, "text/plain", (await res.text()).slice(0, 500));
    }
    awslambda.HttpResponseStream.from(responseStream, { statusCode: res.status, headers: { "content-type": "text/event-stream" } });
    for await (const chunk of res.body) responseStream.write(chunk);
    return responseStream.end();
  }

  return pipe(404, "application/json", `no route: ${method} ${rawPath}`);
});

function origin(event) {
  const proto = event.headers["x-forwarded-proto"] ?? "https";
  const host = event.headers["x-forwarded-host"] ?? event.headers.host;
  return `${proto}://${host}`;
}
