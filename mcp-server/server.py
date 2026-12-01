"""Demo MCP server (todos): a Lambda function URL that speaks the MCP protocol over JSON-RPC.

The interesting parts live in their own modules: auth.py validates the PingOne
token on every request (the part to copy into your own server), todos.py holds
the demo's four todo tools. This file is the rest: Lambda event plumbing, the
JSON-RPC methods, and protocol-version negotiation.
"""
import base64
import json

from auth import HttpError, check_token, protected_resource
from todos import TOOLS, run_tool

VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18"]


def _ok(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_rpc(body, headers):
    """One JSON-RPC request -> one reply (None for notifications). `headers` carries the negotiated version."""
    method, req_id = body.get("method"), body.get("id")
    if method == "initialize":
        requested = (body.get("params") or {}).get("protocolVersion")
        version = requested if requested in VERSIONS else VERSIONS[0]
        headers["_protocol"] = version
        return _ok(req_id, {"protocolVersion": version, "capabilities": {"tools": {}},
                            "serverInfo": {"name": "todo-mcp", "version": "1.0.0"}})
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return _ok(req_id, {})
    if method == "tools/list":
        check_token(headers)
        return _ok(req_id, {"tools": TOOLS})
    if method == "tools/call":
        params = body.get("params") or {}
        check_token(headers)
        result = run_tool(params.get("name", ""), params.get("arguments") or {})
        if isinstance(result, list):
            result = {"items": result}
        return _ok(req_id, {"content": [{"type": "text", "text": json.dumps(result)}]})
    return _err(req_id, -32601, f"Method not found: {method}")


def lambda_handler(event, context):
    path = event.get("rawPath") or event.get("path") or "/"
    headers = event.get("headers") or {}
    method = (event.get("requestContext", {}).get("http", {}) or {}).get("method") or event.get("httpMethod") or "GET"

    if path.endswith("/.well-known/oauth-protected-resource"):  # RFC 9728 discovery
        return _response(200, protected_resource())

    if method == "GET":
        if "text/event-stream" in (headers.get("accept") or headers.get("Accept") or ""):
            return _response(405, {"error": "method_not_allowed"})  # no server-initiated streams
        return _response(200, {"status": "todo-mcp up"})

    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return _response(400, {"error": "invalid_json"})

    try:
        reply = handle_rpc(body, headers)
    except HttpError as e:  # token rejections (401/403) are part of the protocol, not crashes
        return _response(e.status, e.payload, extra_headers=e.headers)
    # no JSON-RPC batching: every version we speak dropped it
    if reply is None:
        return _response(202, None)
    return _response(200, reply, negotiated=headers.get("_protocol"))


def _response(status, payload, negotiated=None, extra_headers=None):
    out_headers = {"Content-Type": "application/json",
                   "MCP-Protocol-Version": negotiated or VERSIONS[0]}
    if extra_headers:
        out_headers.update(extra_headers)
    return {"statusCode": status, "headers": out_headers,
            "body": json.dumps(payload) if payload is not None else ""}
