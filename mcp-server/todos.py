"""The demo's todo tools: what the four MCP tools do against DynamoDB.

Every tool takes `user_name` (the Authorize policy reads the call's target from
the request body) and returns plain Python results; the protocol layer wraps
them. Items survive restarts and are shared by every execution environment (an
in-memory dict broke the demo: create and delete can land on different
environments, and the delete found nothing). One item per todo, partition key
`user`, sort key `id`; the {user, id: 0} item is a per-user counter (id 0 is
never a todo).
"""
import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

_todos = boto3.resource("dynamodb").Table("todo-mcp-items")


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


def run_tool(name, args):
    """Dispatch a tools/call by name. The caller has already validated the token."""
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
