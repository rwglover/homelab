# Lab ops portal

One read-only page that answers "is anything in the lab about to break?":

- **CRLs**: root, issuing base and issuing delta CRL, each with its own warning window. The root CRL (expires 29 May 2027) warns at 60 days and goes red at 30.
- **TLS certificates**: expiry of the fw01 and pve01 web UIs and DC01's LDAPS certificate.
- **Proxmox**: CPU, memory, storage (local and local-lvm), guests, and the result of the last backup job.

Status: code and tests only. **Not deployed yet.**

## Design

| Choice | Why |
|---|---|
| Runs on ops01, a small Debian LXC on the **Management LAN** (172.20.10.30), not the DMZ | It's an internal admin page. pve01 is on the same network, so no new firewall hole into the hypervisor. |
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

## Deploy to ops01 (later)

Not done yet. The outline, so nothing surprises us on the day:

1. **Proxmox token** (bash on pve01):
   ```bash
   pveum user add portal@pve --comment "ops portal, read-only"
   pveum acl modify / --users portal@pve --roles PVEAuditor
   pveum user token add portal@pve readonly --privsep 1
   pveum acl modify / --tokens 'portal@pve!readonly' --roles PVEAuditor
   ```
   The last-but-one command prints the secret once. It goes in `/etc/portal/portal.env` on ops01, nowhere else.
2. **ops01 LXC**: Debian 13, unprivileged, 1 vCPU, 512 MB RAM, 8 GB on local-lvm, static 172.20.10.30/24, gateway 172.20.10.1.
3. **Certificate**: CSR on ops01 for `ops01.lab.rwglover.com` (SAN IP 172.20.10.30), signed on CA01 with the Web Server template, the same way as pve01 (decision 013).
4. **Install**: `apt install caddy python3-venv`, copy this folder to `/opt/portal`, make the venv, add a `portal` system user, install `deploy/portal.service` and `deploy/Caddyfile`, create `/etc/caddy/basic_auth.caddy` from the example.
5. **DNS**: pfSense host override `ops01.lab.rwglover.com` → 172.20.10.30.

### Firewall flows ops01 needs

Check each against fw01's rules before deploying. Add only what's missing.

| From | To | Port | Why |
|---|---|---|---|
| Management LAN + WireGuard | ops01 172.20.10.30 | TCP 443 | Open the page |
| ops01 | CA01 172.20.20.11 | TCP 80 | Download CRLs |
| ops01 | DC01 172.20.20.10 | TCP 636 | Read the LDAPS certificate's expiry |
| ops01 | DC01 172.20.20.10 | UDP/TCP 53 | Resolve `ad.rwglover.com` names (optional; targets use IPs) |
| ops01 | pve01, fw01 | TCP 8006, 443 | Same subnet, no rule needed |

## Working on it with Claude

Read the repo's [`CLAUDE.md`](../CLAUDE.md) first. Before merging a change here, run the `qa-sec-auditor` subagent (`.claude/agents/qa-sec-auditor.md`).
