# Chat workspaces are restricted pods, not sandboxed VMs

Models in Open WebUI run commands in a pod per chat, created by Open WebUI's Terminals service in the `ai-workspaces` namespace on `live`. The pods run under the restricted pod security level with no API token and egress to named hosts only. A Kata or gVisor runtime was left out because it needs a new Talos image, and the likely harm is a workspace reaching other services or credentials, not a kernel escape.
