# 24 — Kubernetes Secrets encrypted at rest (a3)

**Date:** 2026-12-10 · **Tracking:** Forgejo `brian/home-lab#168` · **Finding:** `a3.k3s.secrets-plaintext` (cluster health report)

## What changed

k3s on a3 now encrypts every Kubernetes `Secret` before writing it to the
cluster datastore (the SQLite file behind kine). Before this, all ~215 Secrets
sat in the DB file as readable bytes, and so did every copy of that file.

| | before | after |
|---|---|---|
| `k3s secrets-encrypt status` | `Disabled, no configuration file found` | `Enabled` |
| Secrets stored with the `k8s:enc:aescbc:v1:` prefix | 0 of 215 | 215 of 215 |
| Provider | none | AES-CBC (k3s default), one active key |

Only `Secret` objects are covered. ConfigMaps and everything else are stored
as before.

## What it protects, and what it does not

- **Protects:** a copy of the datastore without the key file. Backups of
  `state.db`, a pulled disk, a stray `cp` of the DB no longer hand out every
  token in the cluster.
- **Does not protect:** anyone with root on a3 (the key file is on the same
  machine) or anyone with API access allowed to read Secrets. This is
  encryption of the file, not access control.

## Where things live

| What | Where |
|---|---|
| Switch | `secrets-encryption: true` in `/etc/rancher/k3s/config.yaml` on a3 |
| Key file | `/mnt/d/k3s-data/server/cred/encryption-config.json` (root-only; a3's data-dir is not the default `/var/lib/rancher/k3s`) |
| Datastore | `/opt/k3s-db/state.db` (SSD, bind-mounted into the data-dir) |

**The key file is now part of what a restore needs.** A datastore backup
without it restores a cluster in which no Secret can be read. Keep one copy
of the key file somewhere that is not next to the DB backups (Vaultwarden is
the intended place). Never commit it: it is a credential.

## How it was enabled (existing cluster, single server)

This is the k3s procedure for a cluster that was started without
`--secrets-encryption` (available since the March 2026 k3s releases). Run on
a3; each restart is a control-plane blip of well under a minute and does not
touch running pods.

1. Check the starting point: `k3s secrets-encrypt status` reports `Disabled`.
2. `k3s secrets-encrypt enable` (the server must be running).
3. Stop k3s, take a cold copy of the DB directory, add
   `secrets-encryption: true` to `config.yaml`, start k3s. Status now shows
   `Disabled`, stage `start`, hashes match.
4. `k3s secrets-encrypt rotate-keys` generates the key and re-encrypts every
   existing Secret, then restart k3s. Status shows `Enabled`.
5. Verify (below).

### What went wrong on the day, and the fix

Step 4 stopped part-way with `secret-encrypt error ID 99002 … secrets
"sh.helm.release.v1.gateway-api-crd.v566" not found`: 127 of 215 Secrets had
been re-encrypted. The re-encryption walks a list of Secrets, and one of them
was deleted underneath it.

The deleted Secret belonged to a second problem, introduced by the k3s 1.37.3
upgrade earlier the same day: the new packaged `gateway-api-crd` chart was
failing and retrying every ~8 seconds (upstream bug k3s-io/k3s#15100 /
#15101), creating and pruning a Helm release Secret each time. That loop is
stopped by `clusters/home/traefik/gateway-api-crd-helmchartconfig.yaml`; see
the comment in that file for when to remove it.

A second `rotate-keys` was refused (`error ID 72065: invalid hash`), so the
remaining Secrets were rewritten through the API instead, which is the
upstream Kubernetes method and stores each one with the active key:

```bash
kubectl get secrets -A -o json | kubectl replace -f -
```

Lesson: before `rotate-keys`, make sure nothing is creating and deleting
Secrets in a tight loop (`kubectl get jobs -A` should be quiet), and do not
restart k3s while the stage is `reencrypt_active`.

## Verifying

```bash
sudo k3s secrets-encrypt status          # Encryption Status: Enabled
```

To prove it against the raw file, count current Secret rows that do not start
with the encryption prefix (expect 0). Run on a3 as root:

```bash
sudo python3 - <<'PY'
import sqlite3
c = sqlite3.connect('file:/opt/k3s-db/state.db?mode=ro', uri=True)
rows = c.execute("""select substr(k.value,1,18) from kine k join
  (select name, max(id) id from kine where name like '/registry/secrets/%' group by name) m
  on k.id = m.id where k.deleted = 0""").fetchall()
print(len(rows), 'secrets,', sum(1 for r in rows if not bytes(r[0]).startswith(b'k8s:enc:')), 'in plain text')
PY
```

The health report checks the same thing through `secrets-encrypt status`.

## Leftovers to know about

- **Old revisions.** kine keeps a short history of every object, so the
  superseded plain-text revisions of the 88 Secrets rewritten last stay in
  `state.db` until kine's compaction passes them (it trails the newest
  revision by 1,000, roughly an hour on this cluster). SQLite here runs with
  `secure_delete` on, so compacted rows are zeroed, not just unlinked. To
  confirm they are gone, count Secret rows of any age without the prefix
  (expect 0):
  `select count(*) from kine where name like '/registry/secrets/%' and length(value) > 0 and substr(value,1,8) <> cast('k8s:enc:' as blob);`
- **The DB file grew.** The helm retry loop took `state.db` from about 0.8 GB
  to 1.2 GB plus a 1.1 GB WAL. It is harmless; an offline `VACUUM` (stop k3s
  first) reclaims it.
- **Older copies of the DB are still plain text.** Anything copied before
  2026-12-10 21:30 EST — the pre-upgrade copies under
  `a3:/mnt/d/k3s-backups/` — predates encryption. Delete them once the
  cluster has proved stable.
- **The cluster DB is not in the nightly restic backups.** Those cover
  application data (Forgejo, Vaultwarden, Immich, Paperless, Stow, Hermes).
  When the datastore is added, the key file must travel separately from it.
- **The VPS** runs its own k3s and has the same finding
  (`vps.k3s.secrets-plaintext`); the same procedure applies there.

## Rotating the key later

`sudo k3s secrets-encrypt rotate-keys`, wait for stage `reencrypt_finished`,
restart k3s, then update the stored copy of the key file. Do it after anyone
who could have read the key file loses access to a3.

## Turning it off again

`sudo k3s secrets-encrypt disable`, restart k3s, then
`sudo k3s secrets-encrypt reencrypt --force --skip`, and remove
`secrets-encryption: true` from `config.yaml`.
