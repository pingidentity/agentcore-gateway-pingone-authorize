"""AgentCore Runtime entry point (HTTP protocol: POST /invocations, GET /ping on port 8080).

The demo's Strands agent: it answers with the Gateway's tools, so every tool call runs as
the signed-in user. The pieces live in their own modules: token_exchange.py turns the user's
PingOne token into a Gateway token through AgentCore Identity (the part that makes the
calls run as the user), ciba_notices.py surfaces in-flight CIBA approvals on the chat stream.

Request: {"prompt": "..."} with the user's PingOne token as `Authorization: Bearer` (allowlisted header).
Response: text/event-stream of {"type": "text"|"error"|"done"} events.
"""
import asyncio
import base64
import binascii
import json
import logging
import os
from collections import OrderedDict

from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.runtime.context import BedrockAgentCoreContext
from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

import ciba_notices
import token_exchange

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

SYSTEM_PROMPT = """You are the identity help-desk agent in a Ping Identity + AWS demo. You manage todo items \
using your tools. Every tool call runs as the signed-in user, with their PingOne permissions.

- Use the tools; never claim something changed unless a tool result says so.
- Tools that act on one user's list take `user_name`: pass it directly, never an internal ID. \
Use find_todos when you need to list a user's items first.
- If a tool result says the user isn't permitted, or that a policy denied the action, explain why in one or \
two plain sentences and don't retry.
- Tool names look like <system>___<action>; refer to the system by its plain name (the todo app).
- Be brief: this is a chat window."""

GATEWAY_URL = os.environ["GATEWAY_URL"]
MODEL_ID = os.environ["MODEL_ID"]

# Conversation history per (runtime session, user): Runtime keeps one microVM per session, so memory suffices.
_HISTORY = OrderedDict()
_MAX_SESSIONS = 200


async def run_turn(payload, authorization, workload_token, session_id):
    """One chat turn: mint the Gateway token, open the Gateway session, stream the model's answer."""
    prompt = (payload or {}).get("prompt")
    if not prompt:
        yield {"type": "error", "message": 'The request needs a "prompt".'}
        return
    if not authorization or not authorization.lower().startswith("bearer "):
        yield {"type": "error",
               "message": "No user token: call the agent with the user's PingOne token as a Bearer token."}
        return
    user_token = authorization.split(" ", 1)[1].strip()

    # History key: the token's `sub` claim distinguishes users sharing a runtime session.
    # (already validated by the runtime's JWT authorizer, so this reads the payload unchecked)
    try:
        payload_b64 = user_token.split(".")[1]
        subject = json.loads(base64.urlsafe_b64decode(
            payload_b64 + "=" * (-len(payload_b64) % 4))).get("sub")
    except (IndexError, ValueError, binascii.Error, json.JSONDecodeError):
        subject = None
    key = (session_id or "", subject)

    token = await token_exchange.gateway_token(user_token, workload_token)
    # MCPClient is a sync context manager (blocks in start()); run its lifecycle in a thread.
    client = MCPClient(_transport(token), startup_timeout=60)
    # The approval hook posts notices from the MCP client's background thread into this queue;
    # the contextvar must be set before __enter__, which copies this request's context into it.
    notices = ciba_notices.start_notices()
    await asyncio.to_thread(client.__enter__)
    try:
        agent = Agent(
            model=BedrockModel(model_id=MODEL_ID),
            tools=client.list_tools_sync(),
            system_prompt=SYSTEM_PROMPT,
            messages=list(_HISTORY.get(key, [])),
        )
        async for event in ciba_notices.stream_with_notices(agent.stream_async(prompt), notices):
            if isinstance(event.get("data"), str):
                yield {"type": "text", "delta": event["data"]}
        _HISTORY[key] = list(agent.messages)
        _HISTORY.move_to_end(key)
        while len(_HISTORY) > _MAX_SESSIONS:
            _HISTORY.popitem(last=False)
    finally:
        await asyncio.to_thread(client.__exit__, None, None, None)


def _transport(gateway_token):
    """The MCP transport for the Gateway: the Gateway token as Bearer on every request."""
    from strands.tools.mcp._compat import streamable_http_transport

    def make():
        return streamable_http_transport(url=GATEWAY_URL, headers={"Authorization": f"Bearer {gateway_token}"})
    return make


async def handle(payload, authorization, workload_token, session_id):
    """Async generator of events for one invocation; always ends with `done`."""
    try:
        async for event in run_turn(payload, authorization, workload_token, session_id):
            yield event
    except Exception as e:  # noqa: BLE001 - every failure reaches the chat as an error event
        logger.exception("invocation failed")
        yield {"type": "error", "message": f"{type(e).__name__}: {e}"}
    yield {"type": "done"}


app = BedrockAgentCoreApp()


@app.entrypoint
async def invoke(payload, context):
    headers = context.request_headers or {}
    async for event in handle(payload, headers.get("Authorization"),
                              BedrockAgentCoreContext.get_workload_access_token(), context.session_id):
        yield event


ciba_notices.patch_strands()
