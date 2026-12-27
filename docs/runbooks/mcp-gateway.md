# MCP gateway

Agents reach homelab services at `https://mcp.<internal_domain>/mcp` (`apps/mcp-gateway/`, ADR 0035). Each agent has its own API key. Rules in `gateway-config.yaml` decide which backends a key can use; a key with no rule sees no tools.

## Backends

| Backend | Signs in as | Limited by |
|---|---|---|
| `grafana` | Grafana user `mcp-grafana`, created by `auth.proxy` on first use | Viewer role, and write and admin tools disabled |
| `context7` | Nobody, it is a public service | Public library documentation |
| `kubernetes` | ServiceAccount `mcp-kubernetes` | ClusterRole `mcp-kubernetes-read`: no Secrets, ConfigMaps, exec or writes |
| `paperless` | View-only Paperless user | That user's permissions, and five listed read operations |

## Set up Paperless (owner)

1. In Paperless, create a user with only the **View** permissions for documents, tags, correspondents and document types. It sees documents that have no owner or are shared with it, so keep anything sensitive owned by you and unshared.
2. Create an API token for that user.
3. Store the token:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/mcp-paperless-token \
  --value '{"token":"<token>"}'
```

## Connect an agent

Read the agent's key (owner):

```bash
kubectl --context live -n mcp-gateway get secret mcp-agent-claude-code -o jsonpath='{.data.key}' | base64 -d
```

```bash
claude mcp add --transport http homelab https://mcp.<internal_domain>/mcp \
  --header "Authorization: Bearer <key>"
```

## Keys

| Secret | Agent |
|---|---|
| `mcp-agent-claude-code` | Interactive Claude Code sessions |
| `mcp-agent-alert-poller` | Alert diagnosis runs |
| `mcp-agent-household` | Household assistant |
| `mcp-agent-private` | Private documents |

- Add an agent: a Secret in `generated-secrets.yaml`, an env entry in `helmrelease.yaml`, an `apiKey` entry and rules in `gateway-config.yaml`.
- Revoke an agent: merge a PR that removes those entries.
- Rotate a key: delete the Secret (owner). secret-generator creates a new value when Flux reapplies it, and Reloader restarts the gateway.

## Login through Authelia instead of API keys

Not done. It needs all of the following, and the first restarts Authelia:

- A public client in `apps/authelia/helmrelease.yaml` with PKCE, `redirect_uris` of `http://localhost:<port>/callback`, `access_token_signed_response_alg: RS256` (the default issues opaque tokens) and the gateway URL in `audience`. Authelia 4.39 has no dynamic client registration, so Claude Code needs `--client-id` and `--callback-port`.
- `mcpAuthentication` in the gateway config instead of `apiKey`, with rules on token claims.
- Egress from the gateway to fetch Authelia's signing keys.
- An end-to-end test of the login from Claude Code, including which audience and resource values Authelia grants.
- A way to log in for agents with no browser: the `client_credentials` grant with a `headersHelper` script, which is again one static secret per agent.

## When an alert fires

- `McpGatewayBackendFailing`: the gateway could not use that backend and hid its tools. It is raised from the gateway log, so it appears only when an agent connects. Find the reason in Loki: `{namespace="mcp-gateway"} |= "failed"`.
- `CanaryCheckFailure` on a canary named `mcp-<backend>-login`: that backend refuses the stored login or cannot be reached. Replace the login using its set-up steps here.
