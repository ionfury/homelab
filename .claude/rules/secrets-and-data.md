---
paths:
  - "kubernetes/**/database/**"
  - "kubernetes/**/*secret*.yaml"
  - "kubernetes/**/*credentials*.yaml"
  - "kubernetes/**/*-cluster.yaml"
  - "kubernetes/**/garage*.yaml"
  - "kubernetes/platform/config/garage/**"
  - "kubernetes/clusters/live/config/authelia-prereqs/**"
  - "infrastructure/units/*-secrets/**"
  - "infrastructure/modules/app-secrets/**"
---

# Secrets, databases and object storage

`kubernetes/clusters/live/config/authelia-prereqs/` uses all three secret mechanisms and is the exemplar. Replica type and source allowlists are checked by `task k8s:validate`.

## Secrets

- Generated: a secret-generator Secret. Use `secret-generator.v1.mittwald.de/encoding: hex` for anything that ends up in a URI or DSN (#268, #624).
- From SSM: an ExternalSecret with `apiVersion: external-secrets.io/v1`, `secretStoreRef.name: aws-ssm` (kind ClusterSecretStore) and `metadata.namespace` set (#1186). Parameters live at `/homelab/kubernetes/${cluster_name}/<name>`. Older docs saying `v1beta1` or `aws-parameter-store` are wrong.
- SSM parameters Claude cannot create by hand go in an `infrastructure/units/<app>-secrets` unit using the `app-secrets` module (`prevent_destroy`, `ignore_changes = [value]`, local backup at `~/.secrets/homelab/<app>-secrets.json`). Exemplar: `infrastructure/units/lldap-secrets/`. The owner applies it.
- `ClusterSecretStore not ready` means checking `external-secrets-access-key` in `kube-system`. Other ExternalSecret failures are a missing SSM parameter or JSON key.

## Databases

- Shared cluster: role and database go in `kubernetes/clusters/live/config/database/{role-secrets,databases,cluster-roles-patch}.yaml`, not under `kubernetes/platform/config/database/`. Each app gets its own role, because PgBouncer authenticates with SASL per user (#260, #279). PG15+ needs explicit schema and table grants (#269, #283).
- An app with several databases keeps one role: one Database CR per database, all with the same `owner` (`sonarr-main` and `sonarr-log` in `databases.yaml`).
- The app gets a replica `<app>-db-credentials.yaml` with `replicate-from: database/<app>-role-password` and `type: Opaque`. Empty `basic-auth` secrets deadlock the Flux dry-run and the type is immutable (#510, #532, #571).
- Dedicated cluster: only for custom extensions or isolation. It needs `inheritedMetadata` replication annotations. Exemplars: `kubernetes/clusters/live/config/immich/immich-cluster.yaml`, `kubernetes/clusters/live/config/home-assistant/hass-database-cluster.yaml`.
- The superuser secret never leaves the `database` namespace.
- `failoverDelay` and backup settings interact; see #1591→#1614 before changing them.

## Garage S3

An app needs three resources plus a label (#1350, #1380):

- `GarageBucket` in namespace `garage`.
- `GarageKey` in the app namespace. It writes the `<app>-s3-credentials` secret.
- `GarageReferenceGrant` `allow-<app>` in `kubernetes/platform/config/garage/reference-grant-<app>.yaml`, listed in that kustomization.
- `access.network-policy.homelab/garage-s3: "true"` on the app namespace.

Without the grant the webhook denies the key with `cross-namespace reference from GarageKey ... is not permitted: create a GarageReferenceGrant in namespace "garage"`. CNPG backup buckets need a quota (#1573).

App env: `S3_REGION: garage`, `S3_FORCE_PATH_STYLE: "true"`, `S3_ENDPOINT: http://${garage_s3_endpoint}`.
