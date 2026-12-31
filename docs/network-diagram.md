# Network diagram

> Addressing is taken from the build notes and fw01's interface configuration.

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
        win11["RWGCMD01<br/>management workstation, ThinkPad<br/>Windows 11, not domain-joined<br/>172.20.10.20"]
        console01["console01<br/>rack touchscreen, Raspberry Pi 5<br/>172.20.10.32 (planned)"]
        mon01["mon01<br/>Zabbix 8.0, Grafana, ops portal<br/>Debian LXC<br/>172.20.10.31"]
    end

    subgraph v20["VLAN 20 SERVERS: 172.20.20.0/24"]
        dc01["DC01<br/>AD DS + DNS<br/>Server 2025 Core<br/>172.20.20.10"]
        ca01["CA01<br/>Enterprise issuing CA<br/>172.20.20.11"]
        rootca["ROOTCA01<br/>offline root CA<br/>(powered off)"]
        mgmt01["MGMT01<br/>Tier 0 admin VM<br/>Server 2025<br/>172.20.20.12"]
        wazuh["Wazuh<br/>security monitoring<br/>(planned)"]
    end

    subgraph v30["VLAN 30 CLIENTS: 172.20.30.0/24"]
        testclient["Domain test client<br/>(VM planned)"]
    end

    subgraph v40["VLAN 40 DMZ: 172.20.40.0/24"]
        web01["WEB-01<br/>Debian + nginx + Keycloak<br/>(planned)"]
        changedev["change-dev01<br/>beta change portal, Ubuntu<br/>Cloudflare Tunnel out<br/>172.20.40.10 (planned)"]
    end

    subgraph wg["WireGuard: 172.20.99.0/24"]
        peers["Remote admin peers<br/>phone .2, tablet .3, laptop .4"]
    end

    subgraph cloud["Vultr"]
        gw01["gw01<br/>Debian, WireGuard + restic<br/>tunnel 172.20.98.2, VPC 172.31.20.3"]
        subgraph vpc["VPC lab-vpc 172.31.20.0/24"]
            dc02["DC02<br/>AD DS + DNS<br/>172.31.20.4<br/>no public interface"]
        end
        gw01 --- vpc
    end

    sw --- mgmt
    sw --- v20
    sw --- v30
    sw --- v40
    peers -. "UDP 51820" .-> fw01

    fw01 -. "WireGuard site-to-site, outbound from fw01<br/>tun_wg1 172.20.98.0/24" .-> gw01

    win11 -. "TCP 80 CRL/AIA" .-> ca01
    mon01 -. "TCP 80 check and CRLs" .-> ca01
    console01 -. "TCP 80 CRLs (planned)" .-> ca01
    mon01 -. "ICMP, TCP 389 check, TCP 636 cert expiry" .-> dc01
    dc01 -. "TCP 514 syslog" .-> mon01
    dc02 -. "TCP 514 syslog, via the tunnel" .-> mon01
    fw01 -. "UDP 514 syslog" .-> mon01
    ca01 -. "TCP 514 backup status" .-> mon01
    pve01 -. "TCP 22 SSH" .-> mgmt01
    mgmt01 -. "TCP 22 SSH" .-> dc02
    mgmt01 -. "TCP 22 SSH" .-> gw01
    web01 -. "TCP 636 LDAPS only (planned)" .-> dc01
    changedev -. "TCP 636 LDAPS only (planned)" .-> dc01
    dc01 <-. "AD replication only" .-> dc02
```

DC01, CA01, ROOTCA01, MGMT01, Wazuh, WEB-01 and change-dev01 are VMs on pve01, and mon01 is an LXC container there. RWGCMD01 is a physical ThinkPad; it took over the planned AGENT01 jump host's role [023]. gw01 and DC02 run on Vultr; public addresses are left out of this repo. The diagram groups everything by VLAN rather than by host, because the firewall enforces policy per VLAN.

## Address plan

| Network | Subnet | Gateway | Purpose |
|---|---|---|---|
| Lab supernet | 172.20.0.0/16 | | Everything in the lab |
| LAN / Management | 172.20.10.0/24 | 172.20.10.1 | Hypervisor (.10), firewall GUI (.1), management workstation (.20), monitoring server and ops portal (.31), rack console (.32, planned) [034]. Keep .30 free until the powered-off ops01 is destroyed, about 2027-01-05. DHCP pool .100 to .200, static mappings outside it |
| VLAN 20 SERVERS | 172.20.20.0/24 | fw01 | Domain controller, CAs, management VM, Wazuh (planned) |
| VLAN 30 CLIENTS | 172.20.30.0/24 | 172.20.30.1 | Domain workstations |
| VLAN 40 DMZ | 172.20.40.0/24 | 172.20.40.1 | Internet-facing services |
| WireGuard tunnel | 172.20.99.0/24 | | Remote admin peers |
| Cloud tunnel | 172.20.98.0/24 | | fw01 (.1, tun_wg1) to gw01 (.2), up since 2026-12-19 [018] |
| Vultr VPC (lab-vpc) | 172.31.20.0/24 | | gw01's private side (.3) and DC02 (.4) [018, 020] |
| Cloud reservation | 172.31.0.0/16 | | Cloud networks: Vultr lab-vpc now, AWS later |

## Traffic policy (summary)

```mermaid
flowchart LR
    C["CLIENTS"] -- "80 CRL/AIA, RPC enrollment" --> CA["CA01"]
    C -- "AD / DNS" --> DC["DC01"]
    D["DMZ"] -- "636 LDAPS only (planned)" --> DC
    W["WireGuard peers"] -- "any to 172.20.0.0/16" --> L["Lab"]
    M["mon01"] -- "80 check and CRLs" --> CA
    M -- "ICMP, 389 check, 636 cert expiry" --> DC
    DC -- "514 syslog" --> M
    CA -- "514 backup status" --> M
    G -- "514 syslog (DC02)" --> M
    F["fw01"] -- "WireGuard outbound" --> G["gw01 / DC02"]
    DC <-. "AD replication over the tunnel" .-> G
    P["pve01"] -- "22 SSH" --> T["MGMT01"]
    T -- "22 SSH" --> G
    R["RWGCMD01"] -. "22, 3389, 5985-5986: rejected" .-> T0["Tier 0 servers"]
    W -. "blocked" .-> G
    X["Any VLAN"] -. "anything else: blocked" .-> Y["Other VLANs"]
```

Default deny between VLANs, with explicit allow rules for each flow a service needs. See [architecture.md](architecture.md#firewall-and-segmentation).
