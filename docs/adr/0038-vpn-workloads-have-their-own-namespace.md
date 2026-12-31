---
Status: accepted
---

# VPN workloads have their own namespace

qBittorrent and its Gluetun sidecar (ADR 0019) run in the `vpn` namespace. Gluetun needs `NET_ADMIN`, which only the privileged Pod Security level admits, and that level applies to a whole namespace. Keeping it in `media` would leave every media app in a namespace that admits privileged pods.

The apps in `media` still import finished downloads from the same Longhorn RWX volume. A claim cannot cross namespaces, so `vpn` binds a static PersistentVolume with reclaim policy Retain to the same volume handle.

## Considered Options

- Move only Gluetun and proxy qBittorrent through it: needs no shared volume, but Gluetun's HTTP proxy carries TCP only, so DHT and UDP trackers stop working.

## Consequences

- `media/qbittorrent-downloads` owns the volume. If it is ever recreated, `volumeHandle` in `qbittorrent-downloads-volume.yaml` must be updated to the new volume name.
- `qbittorrent.media.svc.cluster.local` stays as an alias, because the media apps store that address in their own settings.
