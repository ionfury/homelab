# An outside dev agent uses its own public MCP gateway with a key

A dev agent running outside the cluster can check its changes through a second MCP gateway on the external gateway, authenticated by one static key. This is an exception to ADR 0014, which gives applications without SSO no external route: cloud agents have no browser for an SSO login. The gateway is separate from the internal one of ADR 0035, so a public fault cannot reach the household and private logins held there, and it may only have read-only backends that hold no login of their own.

## Considered Options

- An external route to the internal gateway: one deployment, but a single wrong rule or gateway bug would expose Paperless, Home Assistant and every other stored login.
- Login through Authelia: no dynamic client registration, and unattended agents would still need a static secret.
- No external access: the agent cannot tell whether its merged change works.
