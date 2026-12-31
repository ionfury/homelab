---
Status: accepted
---

# The VPN pod has an explicit egress deny

The qBittorrent pod must reach the internet only through its Gluetun tunnel (ADR 0019). `media-qbittorrent-egress-deny` denies it every internet port except the WireGuard port, and denies it cluster DNS, so Cilium enforces the same limit as Gluetun's firewall and neither depends on the other. This is a single exception to ADR 0016, which still holds everywhere else: the property that ADR avoids, a deny that overrides every allow, is what a kill switch needs, and the policy selects one pod.

## Considered Options

- Exclude the pod from the `standard` profile and the DNS baseline: closes the same paths today, but any later allow that selects the pod would reopen them.

## Consequences

- No allow policy can open a denied path for this pod, including the network policy escape hatch.
- A VPN server or protocol on another port needs a change to both the allow and the deny policy.
