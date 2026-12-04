from collections import namedtuple

from core import match_check as mc

Battery = namedtuple("Battery", "percent secsleft power_plugged")

NVIDIA_SMI = """
GPU 00000000:01:00.0
    Temperature
        GPU Current Temp                               : 44.38 C
        GPU Shutdown T.Limit Temp Specification        : -5 C
        GPU Target Temperature Specification           : 80 C
"""
NETSH_OK = """
There is 1 interface on the system:

    Name                   : Wi-Fi
    State                  : connected
    SSID                   : home_5
    Radio type             : 802.11ax
    Band                   : 5 GHz
    Channel                : 36
    Receive rate (Mbps)    : 573.5
    Signal                 : 88%
"""
NETSH_NO_LOCATION = (
    "Network shell commands need location permission to access WLAN information.\n"
    "Function WlanQueryInterface returns error 5:"
)
HIS_GPUS = [
    {"name": "NVIDIA GeForce RTX 4060 Laptop GPU", "refresh": 165},
    {"name": "Intel(R) UHD Graphics", "refresh": 0},
]
HIS_PROPS = {"RoamAggressiveness": "2", "MIMOPowerSaveMode": "0",
             "*PacketCoalescing": "0", "uAPSDSupport": "0"}


def test_check_power():
    assert mc.check_power(None).status == mc.OK
    assert mc.check_power(Battery(81, -2, True)).status == mc.OK
    assert mc.check_power(Battery(50, 100, None)).status == mc.UNKNOWN
    item = mc.check_power(Battery(43.2, 3600, False))
    assert item.status == mc.BAD and "43%" in item.title


def test_check_ghelper():
    assert mc.check_ghelper(None).status == mc.UNKNOWN
    assert mc.check_ghelper({"performance_mode": 2}).status == mc.BAD
    assert mc.check_ghelper({"performance_mode": 0}).title == "G-Helper: Balanced"
    assert mc.check_ghelper({"performance_mode": 1}).title == "G-Helper: Turbo"
    assert mc.check_ghelper({"performance_mode": 7}).status == mc.OK


def test_check_gpu_mode():
    ok = mc.check_gpu_mode(HIS_GPUS)
    assert ok.status == mc.OK and "165 Hz" in ok.detail
    standard = mc.check_gpu_mode([{"name": "NVIDIA RTX", "refresh": 0},
                                  {"name": "Intel(R) UHD Graphics", "refresh": 165}])
    assert standard.status == mc.WARN and "Intel" in standard.detail
    assert mc.check_gpu_mode(None).status == mc.UNKNOWN
    assert mc.check_gpu_mode([{"name": "NVIDIA RTX", "refresh": 0}]).status == mc.UNKNOWN
    single = mc.check_gpu_mode({"name": "NVIDIA RTX", "refresh": 144})   # PowerShell unwraps 1-item arrays
    assert single.status == mc.OK


def test_parse_gpu_target_and_heat_limit():
    assert mc.parse_gpu_target(NVIDIA_SMI) == 80
    assert mc.parse_gpu_target("garbage") is None
    assert mc.parse_gpu_target(None) is None
    assert mc.check_gpu_heat_limit(80).status == mc.OK
    bad = mc.check_gpu_heat_limit(87)
    assert bad.status == mc.BAD and "87 C" in bad.title and "G-Helper" in bad.detail
    assert mc.check_gpu_heat_limit(None).status == mc.UNKNOWN


def test_check_downloads():
    assert mc.check_downloads(None, set()).status == mc.UNKNOWN
    assert mc.check_downloads(50_000, {"steam.exe"}).status == mc.OK
    busy = mc.check_downloads(12_400_000, {"steam.exe", "onedrive.exe", "explorer.exe"})
    assert busy.status == mc.WARN and "12.4 MB/s" in busy.title
    assert "OneDrive, Steam" in busy.detail
    assert "Windows Update" in mc.check_downloads(5_000_000, set()).detail


def test_parse_netsh():
    assert mc.parse_netsh(NETSH_OK) == {"signal": 88, "band": "5 GHz", "channel": "36"}
    assert mc.parse_netsh(NETSH_NO_LOCATION) == {"signal": None, "band": None, "channel": None}
    assert mc.parse_netsh(None)["signal"] is None


def test_check_wifi_link():
    assert mc.check_wifi_link(True, None, {}).status == mc.OK
    assert mc.check_wifi_link(False, None, {}).status == mc.BAD
    assert mc.check_wifi_link(False, {"status": "Disconnected", "rx_bps": 0}, {}).status == mc.BAD
    good = mc.check_wifi_link(False, {"status": "Up", "rx_bps": 650_000_000}, mc.parse_netsh(NETSH_OK))
    assert good.status == mc.OK and good.title == "Wi-Fi 650 Mbps, signal 88%, 5 GHz"
    assert "Location" not in good.detail
    hidden = mc.check_wifi_link(False, {"status": "Up", "rx_bps": 650_000_000}, mc.parse_netsh(""))
    assert hidden.status == mc.OK and "Location" in hidden.detail
    weak = mc.check_wifi_link(False, {"status": "Up", "rx_bps": 54_000_000},
                              {"signal": 40, "band": "2.4 GHz"})
    assert weak.status == mc.WARN
    assert "slow" in weak.detail and "weak" in weak.detail and "2.4 GHz" in weak.detail


def test_check_wifi_settings():
    assert mc.check_wifi_settings(None).status == mc.UNKNOWN
    assert mc.check_wifi_settings({}).status == mc.UNKNOWN
    best = {k: v[1] for k, v in mc.wifi_fix.SETTINGS.items()}
    assert mc.check_wifi_settings(best).status == mc.OK
    item = mc.check_wifi_settings(HIS_PROPS)
    assert item.status == mc.WARN and item.title == "2 Wi-Fi settings can be better"
    assert "Roaming Aggressiveness: Medium → Lowest" in item.detail
    assert "MIMO Power Save: Auto SMPS → No SMPS" in item.detail
    one = mc.check_wifi_settings({**best, "uAPSDSupport": "1"})
    assert one.title == "1 Wi-Fi setting can be better"


def test_gather_builds_every_item(monkeypatch):
    probe = {"gpus": HIS_GPUS, "wired": False,
             "wifi": {"status": "Up", "rx_bps": 650_000_000}, "props": HIS_PROPS}
    monkeypatch.setattr(mc, "run_powershell_json", lambda script, timeout=30: probe)
    monkeypatch.setattr(mc, "_run_text",
                        lambda args, timeout=10: NVIDIA_SMI if args[0] == "nvidia-smi" else NETSH_OK)
    monkeypatch.setattr(mc, "_read_ghelper", lambda: {"performance_mode": 1})
    monkeypatch.setattr(mc, "_running_names", lambda: {"valorant-win64-shipping.exe"})
    monkeypatch.setattr(mc, "_net_bytes", lambda: 1000)
    monkeypatch.setattr(mc.psutil, "sensors_battery", lambda: Battery(81, -2, True))

    items = mc.gather(sample_s=0)

    assert [i.key for i in items] == [
        "power", "ghelper", "gpu_mode", "gpu_heat", "downloads", "link", "wifi_settings"]
    assert [i.status for i in items] == [
        mc.OK, mc.OK, mc.OK, mc.OK, mc.OK, mc.OK, mc.WARN]


def test_gather_never_raises_when_everything_fails(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("nope")

    for name in ("run_powershell_json", "_run_text", "_read_ghelper", "_running_names", "_net_bytes"):
        monkeypatch.setattr(mc, name, boom)
    monkeypatch.setattr(mc.psutil, "sensors_battery", boom)

    items = mc.gather(sample_s=0)

    assert len(items) == 7
    assert all(i.status in (mc.UNKNOWN, mc.BAD) for i in items)
