# Demo MCP server

A todo-list MCP server that shows the one thing every MCP server in this demo needs: validating
PingOne access tokens. It deploys as a single AWS Lambda function URL and speaks streamable HTTP
over JSON-RPC.

This is the fallback for readers without a server. The walkthrough is written for your own MCP
server: any server works if it speaks streamable HTTP and checks the same three things on every
request.

## The three token checks

On every request, the bearer token must be:

- signed by your PingOne environment (`P1_ISSUER`),
- minted for this server (`P1_AUDIENCE`),
- carrying the required scope (`P1_SCOPE`, default `mcp:invoke`).

All three live in [`auth.py`](auth.py), the module to copy if you add these checks to your own
server. The server also serves the RFC 9728 protected-resource metadata at
`/.well-known/oauth-protected-resource`, so OAuth clients can discover the issuer, audience and
scope.

## Files

| File | What it is |
|---|---|
| [`server.py`](server.py) | Lambda event plumbing and JSON-RPC dispatch (initialize, tools/list, tools/call). |
| [`auth.py`](auth.py) | The three token checks and the RFC 9728 metadata. The part to reuse. |
| [`todos.py`](todos.py) | The demo's four todo tools against DynamoDB. |
| [`Makefile`](Makefile) | Build and deploy: `make deploy` needs `.env` (copy from `.env.example`). |

## Deploy

1. Create the DynamoDB table (the server does not create it):

   ```sh
   aws dynamodb create-table \
     --table-name todo-mcp-items \
     --attribute-definitions AttributeName=user,AttributeType=S AttributeName=id,AttributeType=N \
     --key-schema AttributeName=user,KeyType=HASH AttributeName=id,KeyType=RANGE \
     --billing-mode PAY_PER_REQUEST
   ```

2. Copy `.env.example` to `.env` and fill it in: the issuer, audience and scope you registered for
   this server in PingOne, plus the Lambda's name and the AWS region and profile to deploy to.

3. Deploy and note the printed Lambda URL; it is the Gateway target's `<MCP_URL>`:

   ```sh
   make deploy
   ```

`make deploy` builds a zip of the three modules, creates the Lambda function (python3.12, arm64)
with a function URL on first run, and updates only the code on later runs. The `.env` values
`P1_ISSUER`, `P1_AUDIENCE` and `P1_SCOPE` become the Lambda's environment variables.

## Tools

Every tool takes `user_name` and returns plain todo results.

| Tool | Does |
|---|---|
| `find_todos` | List a user's items |
| `create_todo` | Create an item |
| `complete_todo` | Mark an item done |
| `delete_todo` | Delete an item |

## Health check

`GET` on the function URL returns `{"status": "todo-mcp up"}` without a token.
