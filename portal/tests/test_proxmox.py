import httpx
import respx

from app import proxmox
from app.settings import ProxmoxSettings

CFG = ProxmoxSettings(
    base_url="https://pve01.test:8006",
    node="pve01",
    token_id="portal@pve!readonly",
    token_secret="00000000-test",
    ca_bundle=None,
)
BASE = "https://pve01.test:8006/api2/json/nodes/pve01"
GIB = 1024**3


def mock_ok(tasks=None, local_lvm_used=66):
    respx.get(f"{BASE}/status").mock(
        return_value=httpx.Response(200, json={"data": {
            "cpu": 0.123, "uptime": 7200,
            "memory": {"used": 10 * GIB, "total": 23 * GIB},
        }})
    )
    respx.get(f"{BASE}/storage").mock(
        return_value=httpx.Response(200, json={"data": [
            {"storage": "local-lvm", "type": "lvmthin", "total": 348 * GIB,
             "used": local_lvm_used * GIB, "active": 1, "enabled": 1},
            {"storage": "local", "type": "dir", "total": 94 * GIB, "used": 32 * GIB,
             "active": 1, "enabled": 1},
            {"storage": "usb-backup", "type": "dir", "total": 0, "used": 0,
             "active": 0, "enabled": 1},
        ]})
    )
    respx.get(f"{BASE}/qemu").mock(
        return_value=httpx.Response(200, json={"data": [
            {"vmid": 102, "name": "CA01", "status": "running"},
            {"vmid": 101, "name": "DC01", "status": "running"},
            {"vmid": 103, "name": "ROOTCA01", "status": "stopped"},
        ]})
    )
    respx.get(f"{BASE}/lxc").mock(
        return_value=httpx.Response(200, json={"data": [
            {"vmid": 110, "name": "ops01", "status": "running"},
        ]})
    )
    if tasks is None:
        tasks = [
            {"starttime": 1000, "endtime": 1100, "status": "OK", "type": "vzdump"},
            {"starttime": 2000, "endtime": 2100, "status": "OK", "type": "vzdump"},
        ]
    return respx.get(f"{BASE}/tasks").mock(return_value=httpx.Response(200, json={"data": tasks}))


@respx.mock
async def test_status_parsed():
    route = mock_ok()
    s = await proxmox.check_proxmox(CFG)
    assert s.online and s.state == "ok"
    assert s.cpu_pct == 12.3
    assert (s.mem_used_gib, s.mem_total_gib) == (10.0, 23.0)
    assert [st.name for st in s.storage] == ["local", "local-lvm"]  # inactive one dropped
    assert [g.vmid for g in s.guests] == [101, 102, 103, 110]
    assert s.guests_running == 3
    assert s.last_backup.ok is True
    assert s.last_backup.finished.timestamp() == 2100
    assert route.calls.last.request.url.params["typefilter"] == "vzdump"


@respx.mock
async def test_sends_token_header():
    mock_ok()
    await proxmox.check_proxmox(CFG)
    sent = respx.calls.last.request.headers["Authorization"]
    assert sent == "PVEAPIToken=portal@pve!readonly=00000000-test"


@respx.mock
async def test_full_storage_and_failed_backup_are_critical():
    mock_ok(tasks=[{"starttime": 5, "endtime": 9, "status": "job errors"}], local_lvm_used=320)
    s = await proxmox.check_proxmox(CFG)
    assert s.state == "crit"
    lvm = next(st for st in s.storage if st.name == "local-lvm")
    assert lvm.state == "crit"
    assert s.last_backup.ok is False


@respx.mock
async def test_no_backups_is_a_warning():
    mock_ok(tasks=[])
    s = await proxmox.check_proxmox(CFG)
    assert s.last_backup is None
    assert s.state == "warn"


@respx.mock
async def test_api_error_does_not_leak_token():
    respx.get(f"{BASE}/status").mock(return_value=httpx.Response(401))
    mock_ok()
    respx.get(f"{BASE}/status").mock(return_value=httpx.Response(401))
    s = await proxmox.check_proxmox(CFG)
    assert not s.online
    assert s.state == "error"
    assert "401" in s.error
    assert "00000000-test" not in s.error


def test_not_configured():
    s = proxmox.not_configured()
    assert not s.configured and s.state == "warn"
