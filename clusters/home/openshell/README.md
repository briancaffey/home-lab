# OpenShell — sandbox runtime for AI agents

[NVIDIA OpenShell](https://docs.nvidia.com/openshell/latest/) runs an agent in
a sandbox and checks every file access and network connection against a YAML
policy, from outside the agent process. This directory installs the gateway on
the cluster and runs a sandboxed Hermes Agent beside the original one in
`clusters/home/hermes` (which is unchanged).

```
values.yaml            Helm values for the gateway (Argo app home-openshell, chart 0.1.11)
agent-sandbox/         kubernetes-sigs Agent Sandbox CRD + controller (Argo app home-agent-sandbox)
helpers/               namespace openshell-helpers (Argo app home-openshell-helpers)
  kube-api.yaml          kubectl-proxy holding the agent's RBAC; no token in the sandbox
  hermes-bridge.yaml     nginx front door for the sandbox API (:8642) and dashboard (:9119) + tailnet Ingress
  networkpolicy.yaml     only sandbox supervisors may reach kube-api
hermes/
  policy.yaml            THE policy: files, and which program may reach which host
  boot.sh                main process inside the sandbox (seeds config, supervises gateway + dashboard)
  profiles/              provider profiles (credential + the one host it may be sent to)
  skills/                skills uploaded into the sandbox (how the sandbox works, for the agent)
scripts/
  cli-connect.sh         point the local `openshell` CLI at the cluster gateway
  hermes-sandbox.sh      create / re-create the Hermes sandbox, provider and services
```

## What is GitOps and what is not

Argo CD owns the gateway, the Agent Sandbox controller and the helpers. The
sandbox itself, its provider and its exposed services are created through the
gateway API by `scripts/hermes-sandbox.sh`; their state lives in the gateway's
database (PVC `openshell-data-openshell-0` on a3) and in the sandbox's
workspace PVC.

## Out-of-band objects (never in git)

| Object | Namespace | Purpose |
| --- | --- | --- |
| Secret `openshell-kek` | openshell | Encrypts provider credentials in the gateway DB (see values.yaml) |
| Secret `hermes-sandbox-secrets` | openshell-helpers | Hermes API bearer key + dashboard login (created by hermes-sandbox.sh; copy into Vaultwarden) |
| ConfigMap `openshell-gateway-ca` | openshell-helpers | Public CA cert the bridge uses to verify the gateway |
| `~/.config/openshell/gateways/homelab/mtls` | admin Mac | Client certificate = gateway admin |

## Day to day

```sh
scripts/cli-connect.sh
openshell term                                              # live view, approve / deny
openshell logs hermes --since 10m --source sandbox | grep DENIED
$EDITOR hermes/policy.yaml
openshell policy set hermes --policy hermes/policy.yaml --wait   # network changes: seconds, no restart
openshell sandbox upload hermes ./file /sandbox/work/
openshell sandbox download hermes /sandbox/outbox ./outbox
scripts/hermes-sandbox.sh --recreate                        # filesystem/process changes; deletes /sandbox
```

## Constraints worth knowing (all hit while building this)

- No "allow all hosts" rule exists, and a forward proxy is rejected by the
  supervisor. The agent reads the public web through Firecrawl.
- Sandboxes cannot hold ServiceAccount tokens and the API server port is
  blocked; hence `helpers/kube-api.yaml`.
- `.lan` hosts use the mkcert CA: `tls: skip` on those endpoints.
- npm needs `allow_encoded_slash: true` on `registry.npmjs.org`.
- A request body containing a credential placeholder is refused; never paste
  the placeholder text into prompts, skills or memory.
- Hermes needs `security.fake_ip_ranges: ["198.18.0.0/15"]` so its own URL
  guard accepts the placeholder DNS answers OpenShell gives for unlisted hosts.
