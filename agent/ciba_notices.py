"""Show the CIBA approval code in chat while a tool call waits for approval.

An approval tool call comes back as MCP `input_required` rounds that strands retries itself
and hides from the model, so by default the chat goes quiet and the user never sees the
approval code (APR-NNNN). This module patches strands' retry loop to post one notice per new
code to the chat stream, so the user can match it against the code in the approval email.
"""
import asyncio
import contextvars

# The approval details PingOne's authorizer adds to each input_required round's _meta.
BINDING_MESSAGE_META = "com.pingidentity/approval"

# The strands hook runs on the MCP client's background thread, but the chat events are
# consumed on the request's asyncio loop. This carries (loop, queue) from the request to
# the hook, so it can post notices thread-safely.
_post_target: contextvars.ContextVar[tuple[asyncio.AbstractEventLoop, asyncio.Queue] | None] = \
    contextvars.ContextVar("post_target", default=None)


def start_notices():
    """Create this request's notice queue and remember where to post to. Returns the queue."""
    queue: asyncio.Queue = asyncio.Queue()
    _post_target.set((asyncio.get_running_loop(), queue))
    return queue


def patch_strands() -> None:
    """Wrap strands' input-required retry so each distinct approval code is announced once."""
    from mcp.types import InputRequiredResult
    from strands.tools.mcp import _compat

    drive = _compat._drive_input_required

    async def announce_codes(session, call_once, *args, **kwargs):
        announced: set[str] = set()

        async def call_and_announce(input_responses, request_state):
            result = await call_once(input_responses, request_state)
            if isinstance(result, InputRequiredResult):
                approval = (result.meta or {}).get(BINDING_MESSAGE_META)
                code = approval.get("bindingMessage") if isinstance(approval, dict) else None
                if code and code not in announced:
                    announced.add(code)
                    minutes = (approval.get("expiresIn") or 0) // 60
                    suffix = f" It expires in {minutes} minutes." if minutes else ""
                    post = _post_target.get()
                    if post:
                        loop, queue = post
                        loop.call_soon_threadsafe(queue.put_nowait, {"data":
                            f"Approval needed: code {code} (check your email).{suffix} "
                            f"Waiting for your approval.\n\n"})
            return result

        return await drive(session, call_and_announce, *args, **kwargs)

    _compat._drive_input_required = announce_codes


async def stream_with_notices(agent_stream, notices):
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
