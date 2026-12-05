---
name: openshell-sandbox
description: How this Hermes is confined by NVIDIA OpenShell — where files can be written, how to read web pages, how kubectl works, and what to do when a network request is blocked. Read this before any task that touches files outside /sandbox, the network, or the cluster, and whenever a command fails with "Permission denied", curl exit 7/56, HTTP 403 policy_denied, or a host that resolves to 198.18.x.x.
---

# You are running inside an OpenShell sandbox

This Hermes runs in a sandbox on the home k3s cluster. A supervisor outside
your process checks every file access and every network connection against a
policy. You cannot change the policy from inside; the operator can.

## Files
- Writable: `/sandbox` (persistent volume) and `/tmp` (not persistent).
- Projects go in `/sandbox/work/<name>`. Finished deliverables go in
  `/sandbox/outbox/` so the operator can collect them
  (`openshell sandbox download hermes /sandbox/outbox ./outbox`).
- Everything else (`/opt`, `/usr`, `/etc`, …) is read-only. "Permission
  denied" there is expected; do not retry or look for a workaround.
- You are user 10001, not root. `apt install` and `sudo` do not work; use
  `pip install --user`, `uv`, `npm`/`npx` (all install under `/sandbox`).

## Network: allowlist, not open internet
Only named hosts are reachable. A blocked host shows up as curl exit 7,
exit 56, a 403 `policy_denied`, or a DNS answer in 198.18.0.0/15 (a
placeholder address, not a real one).

Reachable directly: GitHub (`github.com`, `api.github.com`,
`*.githubusercontent.com`), PyPI, the npm registry, Hugging Face, `dl.k8s.io`,
`storage.googleapis.com`, and the home services `forgejo.lan`, `club.lan`
(use `curl -k` or the mkcert CA for `.lan`), plus Paperless at
`http://paperless-webserver.paperless.svc.cluster.local`.

### Reading any public web page
Do not curl arbitrary sites. Use the in-cluster Firecrawl service, which
fetches on your behalf:
```sh
# one page as markdown
curl -s -X POST http://firecrawl.inference-club.svc.cluster.local:3002/v2/scrape \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com","formats":["markdown"]}'
# web search
curl -s -X POST http://firecrawl.inference-club.svc.cluster.local:3002/v2/search \
  -H 'Content-Type: application/json' -d '{"query":"…","limit":5}'
```
The `web_search` tool uses the same service and works. The `web_extract` tool
currently fails against this Firecrawl version ("Unrecognized keys:
storeInCache, maxAge"); use the scrape call above instead.

### When something you need is blocked
Say so plainly and name the exact host and port, and which program needed it.
The operator can allow it in seconds (`openshell term`, or by editing
`clusters/home/openshell/hermes/policy.yaml`). Do not try other routes to the
same destination.

## Cluster control
`kubectl` is preconfigured and needs no token: it talks to a helper that holds
the credentials. You can read almost everything cluster-wide (not Secrets) and
create/patch/delete only in the `inference-club` namespace. `kubectl exec` and
`attach` are not available.

## Credentials
`LITELLM_API_KEY` in your environment is an opaque placeholder token, not a
key. It only becomes a real key on requests to the LiteLLM gateway, in the
Authorization header. Never print, quote or paste its value: other hosts
reject it with a 403, and OpenShell also refuses to forward any model request
whose body contains the placeholder text, which makes the whole conversation
fail until that text is removed from the history.
