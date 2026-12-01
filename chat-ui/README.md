# Chat UI

The demo's chat app as one Lambda on a Function URL: it serves the page, proxies the PingOne token
exchange, and proxies agent calls, streaming the agent's SSE reply through. One URL, one deploy, no
CORS (the page and its APIs share the origin).

## Structure

```
.env.json      The four settings, as Lambda environment variables (file://.env.json in the create command)
handler.mjs    The Lambda: GET / (the page), GET /api/config, POST /api/token, POST /api/invocations
index.html     The page: PingOne PKCE sign-in, chat window, SSE reader
```

## Settings

| Variable | What |
|---|---|
| `PINGONE_ENV_ID` | The PingOne environment's ID |
| `PINGONE_AUTH_BASE` | `https://auth.pingone.<region>/<PINGONE_ENV_ID>/as` |
| `PINGONE_CHAT_CLIENT_ID` | The chat app's client ID (the OIDC app with Authorization Code + PKCE) |
| `AGENT_RUNTIME_URL` | The runtime's invocation URL from the agent setup |

`.env.json` ships with placeholders; fill them in. The create-function command reads the file.

## Deploy

```bash
cd chat-ui
zip -q ui.zip handler.mjs index.html
aws lambda create-function --function-name acgw-chat-ui \
  --runtime nodejs22.x --architectures arm64 --handler handler.handler \
  --timeout 120 --memory-size 256 \
  --role arn:aws:iam::<ACCOUNT_ID>:role/acgw-chat-ui \
  --zip-file fileb://ui.zip \
  --environment "file://.env.json"
```

The role is the same shape as the MCP server's (Lambda logs only; this function holds no secrets and
calls no AWS APIs). Then expose it:

```bash
aws lambda create-function-url-config --function-name acgw-chat-ui \
  --auth-type NONE --invoke-mode RESPONSE_STREAM

aws lambda add-permission --function-name acgw-chat-ui \
  --statement-id function-url --action lambda:InvokeFunctionUrl \
  --principal "*" --function-url-auth-type NONE
```

`RESPONSE_STREAM` is what lets the agent's reply arrive as it streams. `auth-type NONE` is fine: the
page is public, and every real call carries the user's token, validated downstream.

Finally, add the function URL (with a trailing `/`) as a redirect URI on the chat app in PingOne;
sign-in fails with a redirect mismatch without it.
