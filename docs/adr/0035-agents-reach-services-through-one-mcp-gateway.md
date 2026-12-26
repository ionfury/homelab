# Agents reach homelab services through one MCP gateway

AI agents reach homelab services through one internal MCP gateway that holds the service credentials and denies by default, so that an agent holds only its own revocable key. The gateway is agentgateway run standalone from a config file, chosen over ToolHive because Flux already deploys the MCP servers and agentgateway needs no operator or CRDs.
