"""PingOne token validation: the part to copy into your own MCP server.

A request is legitimate only if its bearer token was minted by your PingOne
environment (issuer), for this server (audience), and carries the required
scope. `check_token` enforces all three and returns the claims; the discovery
endpoint (RFC 9728) advertises the same three facts to OAuth clients.
"""
import os

import jwt
from jwt import PyJWKClient

ISSUER = os.environ["P1_ISSUER"]  # https://auth.pingone.<region>/<env-id>/as
AUDIENCE = os.environ["P1_AUDIENCE"]
SCOPE = os.environ.get("P1_SCOPE", "mcp:invoke")

_jwks = PyJWKClient(f"{ISSUER}/jwks", cache_keys=True, lifespan=3600)


class HttpError(Exception):
    """An error reply: a status code and JSON payload, raised to the handler."""

    def __init__(self, status, payload, headers=None):
        super().__init__(str(status))
        self.status, self.payload, self.headers = status, payload, headers or {}


def check_token(headers):
    """The bearer token must be signed by the issuer, minted for this audience, and carry the scope."""
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.startswith("Bearer "):
        raise HttpError(401, {"error": "invalid_request", "error_description": "Missing bearer token"},
                        {"WWW-Authenticate": f'Bearer resource_metadata="{AUDIENCE}'
                                             f'/.well-known/oauth-protected-resource"'})
    token = auth[7:].strip()
    try:
        key = _jwks.get_signing_key_from_jwt(token).key
        claims = jwt.decode(token, key, algorithms=["RS256", "ES256"],
                            issuer=ISSUER.rstrip("/"), audience=AUDIENCE)
    except Exception as exc:  # any validation failure is a 401
        raise HttpError(401, {"error": "invalid_token",
                              "error_description": f"Token validation failed: {exc}"}) from exc
    if SCOPE not in (claims.get("scope") or "").split():
        raise HttpError(403, {"error": "insufficient_scope",
                              "error_description": f"Token lacks required scope {SCOPE}"})
    return claims


def protected_resource():
    """RFC 9728 metadata: what a client needs to know to get a token for this server."""
    return {"resource": AUDIENCE, "resource_name": "Demo todo MCP server",
            "authorization_servers": [ISSUER], "bearer_methods_supported": ["header"],
            "scopes_supported": [SCOPE]}
