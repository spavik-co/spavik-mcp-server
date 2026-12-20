# Access to the remote MCP server

The MCP is a relay. The Spavik REST API alone authenticates credentials and
checks permissions and quotas.

## Request flow

Discovery (`initialize`, tool descriptions, prompts) is public. It does not
verify a key and does not make an API request.

For tools and resources that call the API, the MCP forwards two incoming HTTP
headers unchanged: `Authorization` when its scheme is Bearer (the recommended
form, `Authorization: Bearer <key>`), and `X-Spavik-Api-Key`. Neither is converted
into the other. Other `Authorization` schemes (Basic and so on) are not forwarded.
The API decides whether a Bearer value is an API key or a session token, and
refuses two different keys in the same request with 400 `API_KEY_CONFLICT`.
The MCP does not inspect the key format, reject
admin prefixes or probe an authenticated route before executing the operation.
A missing header stays missing; `SPAVIK_API_KEY` in the MCP process is never a
fallback. The API accepts or refuses the actual operation.

API authentication and permission errors are returned through the normal MCP
error mechanism: `isError: true` for tools, resource errors for resources.
They do not trigger an OAuth flow or an HTTP authentication challenge from the MCP.

## Credential lifecycle

Each HTTP request has its own context. Its internal REST adapter and HTTP transport are
created lazily on the first API operation, reused only within that request,
and closed and released when the request ends, including on failure.
Concurrent requests have separate contexts. There is no cross-request client
cache, authentication-result cache, key persistence or database.

The HTTP transport sends only the incoming `Authorization` (Bearer) and
`X-Spavik-Api-Key` for authentication. It never reads `SPAVIK_API_KEY` from the
environment. There is no dependency on a Spavik SDK.

Every API request identifies this server using `X-Spavik-Client-Name: spavik-mcp`
and `X-Spavik-Client-Version` with its package version. These two headers describe
the MCP server itself; incoming values cannot override them. The incoming
`User-Agent` is forwarded unchanged, or defaults to `spavik-mcp/<version>` when
absent. It is descriptive metadata and is not used for access decisions. The API
resolves the connection IP and authenticated account. The MCP does not forward
IP headers or claim to preserve the original caller's IP.

## Transport

Streamable HTTP is stateless and returns JSON. Host and Origin guards remain:
unexpected hosts receive HTTP 421 and unexpected browser origins HTTP 403.
`GET /health` is public. TLS is terminated in front of the server (Cloud Run for `mcp.spavik.co`).

There is no MCP authorization server, protected-resource metadata endpoint,
local scope policy, or authentication bypass mode. `SPAVIK_MCP_RESOURCE` and
`SPAVIK_MCP_ALLOW_UNAUTHENTICATED` are no longer used.

The MCP has no per-caller rate limiter; the API's quotas apply to forwarded calls.
