"""AgentCore Runtime entry point (HTTP protocol: POST /invocations, GET /ping on port 8080).

Request: {"prompt": "..."} with the user's PingOne token as `Authorization: Bearer` (allowlisted header).
Response: text/event-stream of {"type": "text"|"error"|"done"} events.
"""
import asyncio
import base64
import contextvars
import json
import logging
import os
from collections import OrderedDict

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from bedrock_agentcore.runtime.context import BedrockAgentCoreContext
from strands import Agent
from strands.models import BedrockModel
from strands.tools.mcp import MCPClient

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

# Settings, set as environment variables on the runtime (agent-cli-setup.md step 5).
GATEWAY_URL = os.environ.get("GATEWAY_URL", "")
REGION = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-2"
PROVIDER = os.environ.get("AGENT_OBO_PROVIDER", "acgw-spike-agent-obo")
WORKLOAD_NAME = os.environ.get("WORKLOAD_NAME", "acgw-agent")
MODEL_ID = os.environ.get("MODEL_ID", "us.anthropic.claude-sonnet-5-5")

ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"

# --- CIBA approval notices ---
# The strands MCP client drives multi round-trip approvals itself (its _drive_input_required
# retry loop), so the model only ever sees the terminal result: while an approval is pending the
# user sees nothing, and the binding message (APR-NNNN, the code the approval email shows) never
# reaches the chat. This patch wraps that retry loop: each input_required round carries
# com.pingidentity/approval in its _meta ({bindingMessage, expiresIn}); the first round for a
# code is announced as a text event on the chat stream while the tool call is still in flight.
_APPROVAL_META_KEY = "com.pingidentity/approval"

# The hook runs on the MCP client's background thread; the consuming turn runs on the request's
# asyncio loop. The contextvar carries the notice queue and that loop to the hook (strands copies
# the caller's context into the background thread when the client starts), for a thread-safe post.
_approval_sink: contextvars.ContextVar[tuple[asyncio.AbstractEventLoop, asyncio.Queue] | None] = \
    contextvars.ContextVar("approval_sink", default=None)


def _patch_input_required_hook() -> None:
    """Wrap strands' input-required retry so each distinct approval code is announced once."""
    from mcp.types import InputRequiredResult
    from strands.tools.mcp import _compat

    drive = _compat._drive_input_required

    async def announce_codes(session, call_once, *args, **kwargs):
        announced: set[str] = set()

        async def call_and_announce(input_responses, request_state):
            result = await call_once(input_responses, request_state)
            if isinstance(result, InputRequiredResult):
                approval = (result.meta or {}).get(_APPROVAL_META_KEY)
                code = approval.get("bindingMessage") if isinstance(approval, dict) else None
                if code and code not in announced:
                    announced.add(code)
                    minutes = (approval.get("expiresIn") or 0) // 60
                    suffix = f" It expires in {minutes} minutes." if minutes else ""
                    sink = _approval_sink.get()
                    if sink:
                        loop, notices = sink
                        loop.call_soon_threadsafe(notices.put_nowait, {"data":
                            f"Approval needed: code {code} (check your email).{suffix} "
                            f"Waiting for your approval.\n\n"})
            return result

        return await drive(session, call_and_announce, *args, **kwargs)

    _compat._drive_input_required = announce_codes


_patch_input_required_hook()


async def _stream_with_notices(agent_stream, notices):
    """Merge the agent's event stream with approval notices posted from the MCP client's thread."""
    events = agent_stream.__aiter__()
    next_event = asyncio.ensure_future(events.__anext__())
    next_notice = asyncio.ensure_future(notices.get())
    try:
        while True:
            done, _ = await asyncio.wait({next_event, next_notice},
                                         return_when=asyncio.FIRST_COMPLETED)
            if next_notice in done:
                yield next_notice.result()
                next_notice = asyncio.ensure_future(notices.get())
            if next_event in done:
                try:
                    yield next_event.result()
                except StopAsyncIteration:
                    # The turn is over; flush notices that landed in the queue between
                    # waits so a final approval notice can never be dropped.
                    while not notices.empty():
                        yield notices.get_nowait()
                    return
                next_event = asyncio.ensure_future(events.__anext__())
    finally:
        next_event.cancel()
        next_notice.cancel()


def text(delta):
    return {"type": "text", "delta": delta}


def error(message):
    return {"type": "error", "message": message}


def done():
    return {"type": "done"}


async def gateway_token(user_token, workload_token):
    """Exchange 1: the user's token -> a Gateway token, through AgentCore Identity."""
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    workload_token = workload_token or (await asyncio.to_thread(
        client.get_workload_access_token_for_jwt, workloadName=WORKLOAD_NAME, userToken=user_token)
    )["workloadAccessToken"]
    return (await asyncio.to_thread(
        client.get_resource_oauth2_token, workloadIdentityToken=workload_token,
        resourceCredentialProviderName=PROVIDER,
        scopes=["gateway:invoke"],  # the only scope the agent app has on the gateway resource
        oauth2Flow="ON_BEHALF_OF_TOKEN_EXCHANGE",
        customParameters={"subject_token_type": ACCESS_TOKEN_TYPE}))["accessToken"]


def _transport(gateway_token):
    """The MCP transport for the Gateway: the Gateway token as Bearer on every request."""
    from strands.tools.mcp._compat import streamable_http_transport

    def make():
        return streamable_http_transport(url=GATEWAY_URL, headers={"Authorization": f"Bearer {gateway_token}"})
    return make


# Conversation history per (runtime session, user): Runtime keeps one microVM per session, so memory suffices.
_HISTORY = OrderedDict()
_MAX_SESSIONS = 200


def _sub(user_token):
    """The subject of the user's token, for keying conversation history (tokens are already validated)."""
    try:
        payload = user_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("sub")
    except Exception:  # noqa: BLE001
        return None


async def handle(payload, authorization, workload_token, session_id):
    """Async generator of events for one invocation; always ends with `done`."""
    try:
        async for event in _turn(payload, authorization, workload_token, session_id):
            yield event
    except Exception as e:  # noqa: BLE001 - every failure reaches the chat as an error event
        logger.exception("invocation failed")
        yield error(f"{type(e).__name__}: {e}")
    yield done()


async def _turn(payload, authorization, workload_token, session_id):
    prompt = (payload or {}).get("prompt")
    if not prompt:
        yield error('The request needs a "prompt".')
        return
    if not authorization or not authorization.lower().startswith("bearer "):
        yield error("No user token: call the agent with the user's PingOne token as a Bearer token.")
        return
    user_token = authorization.split(" ", 1)[1].strip()
    key = (session_id or "", _sub(user_token))

    token = await gateway_token(user_token, workload_token)
    # MCPClient is a sync context manager (blocks in start()); run its lifecycle in a thread.
    client = MCPClient(_transport(token), startup_timeout=60)
    # The approval hook posts notices from the MCP client's background thread into this queue;
    # the contextvar must be set before __enter__, which copies this request's context into it.
    notices: asyncio.Queue = asyncio.Queue()
    _approval_sink.set((asyncio.get_running_loop(), notices))
    await asyncio.to_thread(client.__enter__)
    try:
        agent = Agent(
            model=BedrockModel(model_id=MODEL_ID),
            tools=client.list_tools_sync(),
            system_prompt=SYSTEM_PROMPT,
            messages=list(_HISTORY.get(key, [])),
        )
        async for event in _stream_with_notices(agent.stream_async(prompt), notices):
            if isinstance(event.get("data"), str):
                yield text(event["data"])
        _HISTORY[key] = list(agent.messages)
        _HISTORY.move_to_end(key)
        while len(_HISTORY) > _MAX_SESSIONS:
            _HISTORY.popitem(last=False)
    finally:
        await asyncio.to_thread(client.__exit__, None, None, None)


app = BedrockAgentCoreApp()


@app.entrypoint
async def invoke(payload, context):
    headers = context.request_headers or {}
    async for event in handle(payload, headers.get("Authorization"),
                              BedrockAgentCoreContext.get_workload_access_token(), context.session_id):
        yield event


if __name__ == "__main__":
    app.run(host=os.environ.get("AGENT_HOST", "0.0.0.0"), port=int(os.environ.get("AGENT_PORT", "8080")))
