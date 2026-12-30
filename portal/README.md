# Lab ops portal

One read-only page that answers "is anything in the lab about to break?":

- **CRLs**: root, issuing base and issuing delta CRL, each with its own warning window. The root CRL (expires 1 June 2027, republish by 29 May) warns at 60 days and goes red at 30.
- **TLS certificates**: expiry of the fw01 and pve01 web UIs and DC01's LDAPS certificate.
- **Proxmox**: CPU, memory, storage (local and local-lvm), guests, and the result of the last backup job.

Status: running since 2026-12-16 (decision 016), on mon01 since 2026-12-29 (decision 025), at https://ops01.lab.rwglover.com.

## Design

| Choice | Why |
|---|---|
| Runs on mon01, the monitoring LXC on the **Management LAN** (172.20.10.31), not the DMZ | It's an internal admin page. pve01 is on the same network, so no new firewall hole into the hypervisor. |
| FastAPI + Jinja2 + HTMX, no build step | Small enough to read in one sitting. HTMX refreshes the cards every 60 s. |
| htmx served from `app/static`, no CDN | No outside JavaScript on an admin page, and a strict Content-Security-Policy. |
| Styled with the rwglover.com site theme (navy, cyan, amber, IBM Plex) | The portal looks like part of the same site. Fonts are served from `app/static/fonts` (SIL Open Font License), not Google Fonts, so the CSP stays `'self'`. |
| Caddy in front, basic auth for now | Keycloak doesn't exist yet. When it does, oauth2-proxy replaces basic auth and the app doesn't change. |
| App listens on 127.0.0.1 only | The only way in is through Caddy's login. |
| Read-only everywhere | Proxmox token with PVEAuditor; CRLs over plain HTTP; certificates read from a TLS handshake. |
| Results cached (PKI 5 min, Proxmox 30 s) | Refreshing the page doesn't hammer CA01 or the Proxmox API. |

What it checks is in [`targets.toml`](targets.toml). Secrets come from the environment ([`deploy/portal.env.example`](deploy/portal.env.example)).

## Run it locally

Bash (Linux, macOS, or WSL), from this folder:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
ruff check .
uvicorn app.main:app --reload    # http://127.0.0.1:8000 (checks fail off the lab network, which is fine)
```

Tests build their own throwaway CAs, CRLs and a local TLS listener, so they need no lab access.

## Deploy to mon01

First deployed on ops01 (its own LXC) on 2026-12-16, moved to mon01 on 2026-12-29 (decision 025). The name `ops01.lab.rwglover.com` stayed. The move itself is Part 9 of the [mon01 runbook](../docs/runbooks/mon01-zabbix.md). For a rebuild from nothing:

1. **Proxmox token** (bash on pve01):
   ```bash
   pveum user add portal@pve --comment "ops portal, read-only"
   pveum acl modify / --users portal@pve --roles PVEAuditor
   pveum user token add portal@pve readonly --privsep 1
   pveum acl modify / --tokens 'portal@pve!readonly' --roles PVEAuditor
   ```
   The last-but-one command prints the secret once. It goes in `/etc/portal/portal.env` on mon01, nowhere else.
2. **mon01**: built with the [mon01 runbook](../docs/runbooks/mon01-zabbix.md). The portal shares it with Zabbix, Grafana and rsyslog.
3. **Certificate**: CSR for `ops01.lab.rwglover.com`, signed on CA01 with the Web Server template, the same way as mon01's own (runbook Part 6). The current certificate dates from the ops01 build, so it also lists that box's old IP.
4. **Install**: `apt install python3-venv`, copy this folder to `/opt/portal`, make the venv, add a `portal` system user, create `/etc/portal/portal.env` from `deploy/portal.env.example` (root:portal, 0640), put the CA chain in `/etc/portal/lab-ca-chain.pem`, install `deploy/portal.service`, create `/etc/caddy/basic_auth.caddy` from the example, and add the `ops01.lab.rwglover.com` block from [`monitoring/mon01/Caddyfile`](../monitoring/mon01/Caddyfile).
5. **DNS**: pfSense host override `ops01.lab.rwglover.com` → 172.20.10.31.

### Firewall flows the portal needs

None needed a new rule on fw01.

| From | To | Port | Why |
|---|---|---|---|
| Management LAN + WireGuard | mon01 172.20.10.31 | TCP 443 | Open the page |
| mon01 | CA01 172.20.20.11 | TCP 80 | Download CRLs |
| mon01 | DC01 172.20.20.10 | TCP 636 | Read the LDAPS certificate's expiry |
| mon01 | pve01, fw01 | TCP 8006, 443 | Same subnet, no rule needed |

## Working on it with Claude

Read the repo's [`CLAUDE.md`](../CLAUDE.md) first. Before merging a change here, run the `qa-sec-auditor` subagent (`.claude/agents/qa-sec-auditor.md`).
