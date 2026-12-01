# Chat UI

The demo's chat app as one Lambda on a Function URL: it serves the page, proxies the PingOne token
exchange, and proxies agent calls, streaming the agent's SSE reply through. One URL, one deploy, no
CORS (the page and its APIs share the origin).

## Deploy

1. Copy [`.env.json.example`](.env.json.example) to `.env.json` and fill in your values
   (the file is gitignored; `AGENT_RUNTIME_URL` is the runtime URL from README step 7):

   | Variable | What |
   |---|---|
   | `PINGONE_AUTH_BASE` | `https://auth.pingone.<region>/<ENV_ID>/as` |
   | `PINGONE_CHAT_CLIENT_ID` | The Chat app's client ID from README step 2 |
   | `AGENT_RUNTIME_URL` | The runtime's invocation URL |

2. Create the IAM role (Lambda logs only; this function holds no secrets and calls no AWS APIs),
   then the function and its URL:

   ```bash
   cd chat-ui
   zip -q ui.zip handler.mjs index.html
   aws lambda create-function --function-name acgw-chat-ui \
     --runtime nodejs22.x --architectures arm64 --handler handler.handler \
     --timeout 120 --memory-size 256 \
     --role arn:aws:iam::<ACCOUNT_ID>:role/acgw-chat-ui \
     --zip-file fileb://ui.zip \
     --environment "file://.env.json"

   aws lambda create-function-url-config --function-name acgw-chat-ui \
     --auth-type NONE --invoke-mode RESPONSE_STREAM

   aws lambda add-permission --function-name acgw-chat-ui \
     --statement-id function-url --action lambda:InvokeFunctionUrl \
     --principal "*" --function-url-auth-type NONE
   ```

   `RESPONSE_STREAM` is what lets the agent's reply arrive as it streams. `auth-type NONE` is fine:
   the page is public, and every real call carries the user's token, validated downstream.

3. Add the function URL (with a trailing `/`) as a redirect URI on the Chat app in PingOne
   (README step 2); sign-in fails with a redirect mismatch without it.

## Files

```
handler.mjs    The Lambda: GET / (the page), GET /api/config, POST /api/token, POST /api/invocations
index.html     The page: PingOne PKCE sign-in, chat window, SSE reader
.env.json      The four settings above, as Lambda environment variables (file://.env.json in the create command)
```

