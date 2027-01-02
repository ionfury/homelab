# Alert triage

`apps/alert-triage/` reads firing alerts from Alertmanager, investigates each one with the local model on Strata, and opens a Discord thread on Alertmanager's own post for that alert. It never changes the cluster. Alertmanager posts every alert by itself, so a broken triage service hides nothing.

A 👀 on the post means the alert is queued or being investigated. The thread name is the action to take, and the message inside adds one line of cause. When no matching post is found, triage posts its own message.

Every firing post from the last 13 hours ends up with a thread of its own or a reply that points to an existing one:

- The analysis opens a thread on the post, or a repeat or related alert gets a reply with the thread.
- A post still without either after 10 minutes, with no analysis of that alert waiting, gets a reply with the newest thread for the same alert and namespace from the last day.
- If there is none, the alert cleared or was silenced before triage started. Triage opens a `⚪ Not analysed` thread on it.

Links to threads are Discord mentions (`<#id>`), which show the thread name. Masked links with an emoji in the text show as raw markdown.

The model reads metrics, logs and alert rules through the MCP gateway with its own key (`mcp-agent-triage`), and reads this repository from a clone. It has no other access.

## Set up Discord (owner)

1. Create an application with a bot at `https://discord.com/developers/applications`, and turn on **Message Content Intent**.
2. Invite it with the scope `bot` and these permissions: View Channels, Send Messages, Send Messages in Threads, Create Public Threads, Read Message History, Add Reactions.
3. Give it access to the channel that Alertmanager posts to. Threads quote log lines, so everyone who sees that channel sees them, and the hiding of passwords and tokens in them is best effort.
4. Store the token and the channel id:

```bash
aws ssm put-parameter --type SecureString \
  --name /homelab/kubernetes/live/discord-triage-bot \
  --value '{"token":"<token>","channel_id":"<id>"}'
```

## Repeats and related alerts

- **Same alert again within a day of clearing**, or Alertmanager's 12-hour repeat: no new investigation. Triage replies to the new post with a link to the existing thread.
- **Same alert after a day**, or a warning that turns critical: a new investigation, with a link to the earlier one. A warning whose note already said act now is not investigated again.
- **A different alert that shares a workload, volume, node, disk or namespace** with one from the last day: the model is asked whether one fault explains both. Only a clear yes links it to that thread without an investigation. A critical alert is still investigated unless the earlier note said act now.
- **A linked alert that still fires an hour after the original cleared** gets its own investigation.

Each thread keeps one line, edited in place, with how often the alert fired and which alerts share its cause.

## Read results and feedback

```bash
kubectl --context live -n alert-triage port-forward svc/alert-triage 28090:8080
curl -s http://127.0.0.1:28090/incidents
curl -s http://127.0.0.1:28090/incidents/<id>
```

The second address returns the whole investigation with its evidence, the votes and the thread replies.

## When it stops

- `AlertTriageFailing`: read the pod log, then check Strata (`ai`) and the MCP gateway.
- The `http-check-alert-triage` canary fails when no poll has worked for 10 minutes. A poll needs both Alertmanager and Discord.
