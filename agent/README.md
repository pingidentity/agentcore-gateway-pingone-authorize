# Demo agent

A Strands agent on AgentCore Runtime (HTTP protocol) that calls the Gateway's tools **as the signed-in user**.
Three small modules; it only ever runs on AgentCore Runtime, deployed with the steps in the repo README.

```
chat app --(user's PingOne token)--> Runtime acgw_agent --(token exchange: AgentCore OBO)--> Gateway --> MCP servers
```

## Bringing your own agent

The flow asks only two things of an agent, and both are small:

1. **The token exchange.** Turn the user's sign-in token into a Gateway token through AgentCore Identity.
   [`token_exchange.py`](token_exchange.py) is the whole thing, two boto3 calls; copy it and set the four env
   vars it reads.
2. **An MCP client that speaks `2026-07-28`**, pointed at the Gateway URL with the exchanged token as Bearer.
   On that protocol a CIBA approval is just `input_required` rounds: retry the identical request until a final
   result, and the approval completes when the user approves from their email. No approval logic in the agent.
   The MCP Python SDK's session-level call (`allow_input_required=True`) hands you each round's result, whose
   `_meta["com.pingidentity/approval"]["bindingMessage"]` is the approval code (APR-NNNN) shown in the
   approval email; display it so the user can match the two. Retry mechanically, never by asking the model to
   re-emit the call: the server seals a fingerprint of the approved call into the `requestState`, so a retried
   call with changed arguments is refused as a mismatch. Each round blocks server-side while the authorizer
   polls for the approval; keep your client read timeout above `CIBA_HOLD_SECONDS`, and expect at most ten
   rounds before a clear refusal.

## The demo agent

| File | What it is |
|---|---|
| [`main.py`](main.py) | The Runtime entry point: one invocation = one streamed model turn with the Gateway's tools, history keyed by (session, user). |
| [`token_exchange.py`](token_exchange.py) | The token exchange above, production copy. The module BYOA readers take. |
| [`ciba_notices.py`](ciba_notices.py) | The approval-code display, done properly for strands: a patch that surfaces each code on the chat stream while the tool call is in flight. |

Each invocation (`{"prompt": ...}`, `Authorization: Bearer <sign-in token>`) streams `text` deltas as the model
writes, an `error` on failure, and `done` last: `token_exchange.gateway_token` mints the Gateway token
(subject bound by the `WorkloadAccessToken` header), Strands' `MCPClient` runs the
Gateway session over streamable HTTP, and the Strands agent answers with the Gateway's tools. Tool refusals
and denials reach the model as tool results; the model explains them to the user.

Conversation history is kept in memory per (runtime session id, user `sub`), so follow-ups work within a chat.

Settings come from the runtime's environment variables (`GATEWAY_URL`, `AGENT_OBO_PROVIDER`, `WORKLOAD_NAME`,
`GATEWAY_SCOPE`, `MODEL_ID`, `AWS_DEFAULT_REGION`), set in step 7 of the repo README; every one is required,
with no fallback defaults. There is no local-run mode; nothing in this folder runs outside AgentCore Runtime.
