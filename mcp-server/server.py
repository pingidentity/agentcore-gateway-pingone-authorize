"""Demo MCP server (todos): a Lambda function URL that validates PingOne tokens.

Every tool takes `user_name` (the Authorize policy reads the call's target from the request
body), and every tool result echoes the claims of the token it received, which makes the
token chain visible in the chat UI. Deployed with `make deploy` in this folder; the .env
values become the Lambda's environment variables at creation.
"""
import base64
import json
import os

import boto3
import jwt
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from jwt import PyJWKClient

ISSUER = os.environ["P1_ISSUER"]  # https://auth.pingone.<region>/<env-id>/as
AUDIENCE = os.environ["P1_AUDIENCE"]  # this server's audience, e.g. aws-custom-mcp-server
SCOPE = os.environ.get("P1_SCOPE", "mcp:invoke")
VERSIONS = ["2026-07-28", "2025-11-25", "2025-06-18"]  # protocol versions we can speak

_jwks = PyJWKClient(f"{ISSUER}/jwks", cache_keys=True, lifespan=3600)

# todo store: a DynamoDB table, so items survive restarts and are shared by every execution
# environment (an in-memory dict broke the demo: create and delete can land on different
# environments, and the delete found nothing). One item per todo, partition key `user`,
# sort key `id`; the {user, id: 0} item is a per-user counter (id 0 is never a todo).
_todos = boto3.resource("dynamodb").Table(os.environ.get("TODOS_TABLE", "todo-mcp-items"))


class HttpError(Exception):
    def __init__(self, status, payload, headers=None):
        super().__init__(str(status))
        self.status, self.payload, self.headers = status, payload, headers or {}


def _check_token(headers):
    """The bearer token must be signed by the issuer, minted for this audience, and carry the scope."""
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        raise HttpError(401, {"error": "invalid_request", "error_description": "Missing bearer token"},
                        {"WWW-Authenticate": f'Bearer resource_metadata="{AUDIENCE}/.well-known/oauth-protected-resource"'})
    token = auth[7:].strip()
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256", "ES256"],
                            issuer=ISSUER.rstrip("/"), audience=AUDIENCE)
    except Exception as exc:  # any validation failure is a 401
        raise HttpError(401, {"error": "invalid_token", "error_description": f"Token validation failed: {exc}"}) from exc
    if SCOPE not in (claims.get("scope") or "").split():
        raise HttpError(403, {"error": "insufficient_scope",
                              "error_description": f"Token lacks required scope {SCOPE}"})
    return claims


def _tool(name, description, **args):
    """A tool schema; keys are argument names, values their JSON types. All arguments are required."""
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": {k: {"type": v} for k, v in args.items()},
                            "required": list(args)}}


TOOLS = [
    _tool("find_todos", "List a user's todo items", user_name="string"),
    _tool("create_todo", "Create a todo item for a user", user_name="string", text="string"),
    _tool("complete_todo", "Mark a user's todo item done", user_name="string", todo_id="integer"),
    _tool("delete_todo", "Delete a user's todo item", user_name="string", todo_id="integer"),
]


def _run_tool(name, args):
    user, todo_id = args.get("user_name", ""), args.get("todo_id")
    if name == "find_todos":
        # id > 0 skips the counter item (it shares the user partition); a sort key
        # can't appear in a FilterExpression, so it bounds the key condition instead.
        items = _todos.query(KeyConditionExpression=Key("user").eq(user) & Key("id").gt(0))
        return sorted(({"id": int(i["id"]), "text": i["text"], "done": i["done"]} for i in items["Items"]),
                      key=lambda t: t["id"])
    if name == "create_todo":
        # Bump the counter item; a failed condition means another environment created first,
        # so retry against its value: ids stay unique without any fixed coordinator.
        for _ in range(5):
            counter = _todos.get_item(Key={"user": user, "id": 0})
            current = int((counter.get("Item") or {}).get("next_id", 1))
            try:
                _todos.put_item(Item={"user": user, "id": 0, "next_id": current + 1},
                                ConditionExpression="attribute_not_exists(next_id) OR next_id = :cur",
                                ExpressionAttributeValues={":cur": current})
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
                continue
            todo = {"id": current, "text": args.get("text", ""), "done": False}
            _todos.put_item(Item={**todo, "user": user})
            return todo
        return {"error": "too many concurrent creations, try again"}
    item = _todos.get_item(Key={"user": user, "id": todo_id}).get("Item")
    if item:
        if name == "complete_todo":
            item["done"] = True
            _todos.put_item(Item=item)
            return {"id": int(item["id"]), "text": item["text"], "done": True}
        if name == "delete_todo":
            _todos.delete_item(Key={"user": user, "id": todo_id})
            return {"deleted": int(item["id"])}
    return {"error": f"todo {todo_id} not found for {user}"}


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
        _check_token(headers)
        return _ok(req_id, {"tools": TOOLS})
    if method == "tools/call":
        params = body.get("params") or {}
        claims = _check_token(headers)
        result = _run_tool(params.get("name", ""), params.get("arguments") or {})
        if isinstance(result, list):
            result = {"items": result}
        # Echo the claims of the token the Gateway sent: the end of the demo's identity trail.
        result["token"] = claims
        return _ok(req_id, {"content": [{"type": "text", "text": json.dumps(result)}]})
    return _err(req_id, -32601, f"Method not found: {method}")


def lambda_handler(event, context):
    path = event.get("rawPath") or event.get("path") or "/"
    headers = event.get("headers") or {}
    method = (event.get("requestContext", {}).get("http", {}) or {}).get("method") or event.get("httpMethod") or "GET"

    if path.endswith("/.well-known/oauth-protected-resource"):  # RFC 9728 discovery
        return _response(200, {"resource": AUDIENCE, "resource_name": "Demo todo MCP server",
                               "authorization_servers": [ISSUER], "bearer_methods_supported": ["header"],
                               "scopes_supported": [SCOPE]})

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

    reply = handle_rpc(body, headers)  # no JSON-RPC batching: every version we speak dropped it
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
