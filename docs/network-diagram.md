# Network diagram

> Addressing is "last known" from the build notes. Items marked **(unverified)** are inferred from the addressing pattern and still need to be checked against fw01's interface list.

## Logical topology

```mermaid
flowchart TB
    internet(("Internet"))
    home["Upstream residential router<br/>(not administered by the lab)"]
    internet --- home

    subgraph edge["Edge"]
        fw01["fw01<br/>pfSense CE<br/>WAN: DHCP from upstream<br/>LAN gateway 172.20.10.1"]
    end
    home -- "WAN" --- fw01

    sw["Netgear GS308E<br/>managed switch, 802.1Q trunk"]
    fw01 -- "trunk" --- sw

    subgraph mgmt["LAN / Management: 172.20.10.0/24"]
        pve01["pve01<br/>Proxmox VE 9<br/>172.20.10.10"]
        agent01["AGENT01<br/>automation jump host<br/>(not domain-joined)"]
    end

    subgraph v20["VLAN 20 SERVERS: 172.20.20.0/24"]
        dc01["DC01<br/>AD DS + DNS<br/>Server 2025 Core<br/>172.20.20.10"]
        ca01["CA01<br/>Enterprise issuing CA<br/>172.20.20.11"]
        rootca["ROOTCA01<br/>offline root CA<br/>(powered off)"]
        mgmt01["MGMT01<br/>Tier 0 admin VM<br/>(planned)"]
    end

    subgraph v30["VLAN 30 CLIENTS: 172.20.30.0/24 (unverified)"]
        win11["WIN11-CLIENT<br/>domain-joined Windows 11"]
    end

    subgraph v40["VLAN 40 DMZ: 172.20.40.0/24 (unverified)"]
        web01["WEB-01<br/>Debian + nginx + Keycloak<br/>(planned)"]
    end

    subgraph wg["WireGuard: 172.20.99.0/24"]
        peers["Remote admin peers<br/>phone .2, tablet .3, laptop .4"]
    end

    sw --- mgmt
    sw --- v20
    sw --- v30
    sw --- v40
    peers -. "UDP 51820" .-> fw01

    win11 -. "TCP 80 CRL/AIA<br/>RPC 135 + dynamic: enrollment" .-> ca01
    win11 -. "AD auth, DNS" .-> dc01
    web01 -. "TCP 636 LDAPS only (planned)" .-> dc01
```

DC01, CA01, ROOTCA01, MGMT01 and WEB-01 are VMs on pve01. WIN11-CLIENT and AGENT01 are physical machines. The diagram groups everything by VLAN rather than by host, because the firewall enforces policy per VLAN.

## Address plan

| Network | Subnet | Gateway | Purpose |
|---|---|---|---|
| Lab supernet | 172.20.0.0/16 | | Everything in the lab |
| LAN / Management | 172.20.10.0/24 | 172.20.10.1 | Hypervisor, firewall GUI, jump host. DHCP pool .100 to .200, static mappings outside it |
| VLAN 20 SERVERS | 172.20.20.0/24 | fw01 | Domain controller, CAs, management VM |
| VLAN 30 CLIENTS | 172.20.30.0/24 **(unverified)** | | Domain workstations |
| VLAN 40 DMZ | 172.20.40.0/24 **(unverified)** | | Internet-facing services |
| WireGuard tunnel | 172.20.99.0/24 | | Remote admin peers |
| Reserved | 172.31.0.0/16 | | Future AWS VPC (site-to-site VPN) |

## Traffic policy (summary)

```mermaid
flowchart LR
    C["CLIENTS"] -- "80 CRL/AIA, RPC enrollment" --> CA["CA01"]
    C -- "AD / DNS" --> DC["DC01"]
    D["DMZ"] -- "636 LDAPS only (planned)" --> DC
    W["WireGuard peers"] -- "any to 172.20.0.0/16" --> L["Lab"]
    X["Any VLAN"] -. "anything else: blocked" .-> Y["Other VLANs"]
```

Default deny between VLANs, with explicit allow rules for each flow a service needs. See [architecture.md](architecture.md#firewall-and-segmentation).
