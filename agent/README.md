# Demo agent

A Strands agent on AgentCore Runtime (HTTP protocol) that calls the Gateway's tools **as the signed-in user**.
One file, [`main.py`](main.py); deployed with the CLI steps in [`agent-cli-setup.md`](../agent-cli-setup.md).

```
chat app --(user's PingOne token)--> Runtime acgw_agent --(exchange 1: AgentCore OBO)--> Gateway --> MCP servers
```

## What main.py does

Each invocation (`{"prompt": ...}`, `Authorization: Bearer <sign-in token>`) streams `text` deltas as the model
writes, an `error` on failure, and `done` last:

1. Exchange 1: two boto3 calls into AgentCore Identity turn the user's token into a Gateway token
   (`gateway:invoke` scope, subject bound by the `WorkloadAccessToken` header).
2. The Gateway session is Strands' `MCPClient` over streamable HTTP with the Gateway token as Bearer. It speaks
   MCP `2026-07-28` and retries a CIBA approval's multi round-trip `input_required` requests itself.
3. The Strands agent answers with the Gateway's tools. Tool refusals and denials reach the model as tool results;
   the model explains them to the user.

Conversation history is kept in memory per (runtime session id, user `sub`), so follow-ups work within a chat.

Settings come from the runtime's environment variables (`GATEWAY_URL`, `AGENT_OBO_PROVIDER`, `WORKLOAD_NAME`,
`MODEL_ID`, `AWS_DEFAULT_REGION`), set in `agent-cli-setup.md` step 5.

