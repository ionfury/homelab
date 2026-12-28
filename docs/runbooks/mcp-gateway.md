# MCP gateway

Agents reach homelab services at `https://mcp.<internal_domain>/mcp` (`apps/mcp-gateway/`, ADR 0035). Each agent has its own API key. Rules in `gateway-config.yaml` decide which backends a key can use; a key with no rule sees no tools.

## Backends

| Backend | Signs in as | Limited by |
|---|---|---|
| `sure` | `MCP_USER_EMAIL` through the token Sure generates, replicated into `mcp-gateway` | Gateway rules that list only reading tools. The token itself can write |
| `grafana` | Grafana user `mcp-grafana`, created by `auth.proxy` on first use | Viewer role, and write and admin tools disabled |
| `context7` | Nobody, it is a public service | Public library documentation |
| `kubernetes` | ServiceAccount `mcp-kubernetes` | ClusterRole `mcp-kubernetes-read`: no Secrets, ConfigMaps, exec or writes |
| `github` | Fine-grained GitHub token | Read-only permissions on `ionfury/homelab`, and GitHub's read-only endpoint |

## Set up GitHub (owner)

1. Create a fine-grained personal access token limited to `ionfury/homelab`, with **read-only** access to Actions, Contents, Issues and Pull requests. Set an expiry date.
2. Store the token:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/mcp-github-token \
  --value '{"token":"<token>"}'
```

When it expires, repeat both steps with `--overwrite`.
| `unifi` | Local UniFi account | View Only role, the server's read-only mode, and gateway rules that hide its write tools |

## Set up UniFi (owner)

1. In UniFi, open Settings > Admins & Users > Create New. Choose **Restrict to Local Access Only** and the **View Only** role. Do not use an API key: the View Only role does not limit one.
2. Store the login:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/mcp-unifi-credentials \
  --value '{"username":"<name>","password":"<password>"}'
```
| `seerr` | The admin API key, acting as a limited Seerr user | That user's permissions and quota, and six listed operations |

## Set up Seerr (owner)

1. In Seerr, create a local user for the assistant with only the **Request** permission. Add **Auto-Approve** only if its requests should download without you approving them, and set a quota if you want a limit.
2. Note the user's id, the number in its profile URL. Do not use id 1, which is the admin.
3. Store the id with the API key from Settings > General:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/mcp-seerr-credentials \
  --value '{"api_key":"<key>","user_id":"<id>"}'
```
| `home-assistant` | Non-admin Home Assistant user | Entities exposed to Assist |

## Set up Home Assistant (owner)

1. Add the **Model Context Protocol Server** integration in Settings > Devices & services.
2. In Settings > Voice assistants > Expose, leave only what the assistant may control. Remove locks, garage doors and alarms.
3. Create a user that is **not** an administrator, sign in as it, and create a long-lived access token from its profile.
4. Store the token:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/mcp-home-assistant-token \
  --value '{"token":"<token>"}'
```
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

## Alert poller

The poller reads its key from the keychain (owner):

```bash
security add-generic-password -U -s homelab-alert-poller -a mcp-key \
  -w "$(kubectl --context live -n mcp-gateway get secret mcp-agent-alert-poller -o jsonpath='{.data.key}' | base64 -d)"
```

It still port-forwards to Alertmanager and runs `.claude/scripts/`, so it keeps using your kubeconfig for those. The diagnosis itself has no raw `kubectl`.

## Keys

| Secret | Agent |
|---|---|
| `mcp-agent-claude-code` | Interactive Claude Code sessions |
| `mcp-agent-alert-poller` | Alert diagnosis runs |
| `mcp-agent-household` | Household assistant |
| `mcp-agent-private` | Private documents and finances |
| `mcp-agent-canary` | The `mcp-backends` canary, limited to one read tool per backend |

- Add an agent: a Secret in `generated-secrets.yaml`, an env entry in `helmrelease.yaml`, an `apiKey` entry and rules in `gateway-config.yaml`.
- Revoke an agent: merge a PR that removes those entries.
- Rotate a key: delete the Secret (owner). secret-generator creates a new value when Flux reapplies it, and Reloader restarts the gateway.

## Outside dev agent

An agent outside the cluster uses a separate public gateway, `https://mcp.<external_domain>/mcp` (`apps/mcp-external/`, ADR 0036). It has metrics from Grafana and a narrow read-only view of Kubernetes, nothing else. Its key does not work on the internal gateway, and internal keys do not work on it.

Read the key (owner):

```bash
kubectl --context live -n mcp-external get secret mcp-agent-dev -o jsonpath='{.data.key}' | base64 -d
```

For Claude Code cloud sessions, save it in the environment's settings as a network secret for `mcp.<external_domain>`, header `Authorization`, prefix `Bearer`. The proxy adds it to requests, so the agent never sees it. Do not put it in an environment variable.

- Open the logs of another namespace: add a RoleBinding in `rbac.yaml`. Anything that namespace logs becomes readable with the key.
- Shut it off quickly: merge a PR that removes `route` from its `helmrelease.yaml`.
- `McpExternalRejectedKeys`: many wrong keys. Check that the dev agent has the current key, then look at the callers in the external gateway's log.

## Login through Authelia instead of API keys

Not done. It needs all of the following, and the first restarts Authelia:

- A public client in `apps/authelia/helmrelease.yaml` with PKCE, `redirect_uris` of `http://localhost:<port>/callback`, `access_token_signed_response_alg: RS256` (the default issues opaque tokens) and the gateway URL in `audience`. Authelia 4.39 has no dynamic client registration, so Claude Code needs `--client-id` and `--callback-port`.
- `mcpAuthentication` in the gateway config instead of `apiKey`, with rules on token claims.
- Egress from the gateway to fetch Authelia's signing keys.
- An end-to-end test of the login from Claude Code, including which audience and resource values Authelia grants.
- A way to log in for agents with no browser: the `client_credentials` grant with a `headersHelper` script, which is again one static secret per agent.

## When an alert fires

- `McpGatewayBackendFailing`: the gateway could not use that backend and hid its tools. It is raised from the gateway log, so it appears only when an agent connects. Find the reason in Loki: `{namespace="mcp-gateway"} |= "failed"`.
- `CanaryCheckFailure` on `mcp-backends`: the failing check names a backend whose tools are missing from the list. A new backend needs a check in `backends-canary.yaml` and a `canary` rule in `gateway-config.yaml`.
- `CanaryCheckFailure` on a canary named `mcp-<backend>-login`: that backend refuses the stored login or cannot be reached. Replace the login using its set-up steps here.
