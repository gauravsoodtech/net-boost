import json
import os

import pytest

from core import wifi_fix

# What his AX211 reported on 4 Dec 2026.
HIS_CARD = {
    "RoamAggressiveness": "2",
    "MIMOPowerSaveMode": "0",
    "*PacketCoalescing": "0",
    "uAPSDSupport": "0",
    "ThroughputBoosterEnabled": "0",
}
BEST = {k: best for k, (_, best, _) in wifi_fix.SETTINGS.items()}


class FakePs:
    """Stands in for run_powershell_json: returns queued props, records scripts."""

    def __init__(self, *responses, on_call=None):
        self.responses = list(responses)
        self.scripts = []
        self.on_call = on_call

    def __call__(self, script, timeout=30):
        self.scripts.append(script)
        if self.on_call:
            self.on_call(script)
        return {"props": self.responses.pop(0)}


def test_pending_changes_on_his_card():
    assert wifi_fix.pending_changes(HIS_CARD) == {"RoamAggressiveness": "0", "MIMOPowerSaveMode": "3"}


def test_pending_changes_skips_settings_the_card_lacks():
    assert wifi_fix.pending_changes({"RoamAggressiveness": "0"}) == {}
    assert wifi_fix.pending_changes({}) == {}


def test_describe_values():
    assert wifi_fix.describe("RoamAggressiveness", "0") == "Lowest"
    assert wifi_fix.describe("MIMOPowerSaveMode", "3") == "No SMPS"
    assert wifi_fix.describe("MIMOPowerSaveMode", "9") == "9"


def test_read_settings_keeps_only_managed_keys():
    assert wifi_fix.read_settings(FakePs(HIS_CARD)) == {
        k: v for k, v in HIS_CARD.items() if k in wifi_fix.SETTINGS
    }


def test_fix_saves_backup_before_changing_then_verifies(tmp_path):
    backup = str(tmp_path / "wifi_backup.json")
    seen = {}

    def check_backup_first(script):
        if "Set-NetAdapterAdvancedProperty" in script:
            seen["backup"] = json.load(open(backup, encoding="utf-8"))

    ps = FakePs(HIS_CARD, {**HIS_CARD, **BEST}, on_call=check_backup_first)
    result = wifi_fix.fix(backup, ps)

    assert seen["backup"] == {"RoamAggressiveness": "2", "MIMOPowerSaveMode": "0"}
    assert result["ok"] and result["failed"] == {}
    assert result["changed"] == {"RoamAggressiveness": ("2", "0"), "MIMOPowerSaveMode": ("0", "3")}
    apply_script = ps.scripts[1]
    assert "-RegistryKeyword 'RoamAggressiveness' -RegistryValue '0' -NoRestart" in apply_script
    assert "-RegistryKeyword 'MIMOPowerSaveMode' -RegistryValue '3' -NoRestart" in apply_script
    assert apply_script.count("Restart-NetAdapter") == 1
    assert "PacketCoalescing" not in apply_script.split("Restart-NetAdapter")[0]


def test_fix_does_nothing_when_already_best(tmp_path):
    backup = tmp_path / "wifi_backup.json"
    ps = FakePs(BEST)
    result = wifi_fix.fix(str(backup), ps)
    assert result == {"ok": True, "changed": {}, "failed": {}}
    assert len(ps.scripts) == 1 and not backup.exists()


def test_fix_keeps_the_true_originals_from_an_older_backup(tmp_path):
    backup = tmp_path / "wifi_backup.json"
    backup.write_text(json.dumps({"RoamAggressiveness": "4"}), encoding="utf-8")
    wifi_fix.fix(str(backup), FakePs(HIS_CARD, {**HIS_CARD, **BEST}))
    assert json.loads(backup.read_text(encoding="utf-8")) == {
        "RoamAggressiveness": "4", "MIMOPowerSaveMode": "0",
    }


def test_fix_reports_values_the_driver_did_not_keep(tmp_path):
    readback = {**HIS_CARD, "RoamAggressiveness": "0"}   # MIMO stayed at 0
    result = wifi_fix.fix(str(tmp_path / "b.json"), FakePs(HIS_CARD, readback))
    assert not result["ok"]
    assert result["failed"] == {"MIMOPowerSaveMode": "0"}
    assert result["changed"] == {"RoamAggressiveness": ("2", "0")}


def test_apply_refuses_unknown_keywords_and_odd_values():
    with pytest.raises(ValueError):
        wifi_fix._apply({"Evil": "1"}, FakePs())
    with pytest.raises(ValueError):
        wifi_fix._apply({"RoamAggressiveness": "0; Remove-Item C:\\"}, FakePs())


def test_undo_restores_old_values_and_deletes_backup(tmp_path):
    backup = tmp_path / "wifi_backup.json"
    backup.write_text(json.dumps({"RoamAggressiveness": "2", "MIMOPowerSaveMode": "0"}), encoding="utf-8")
    ps = FakePs({**HIS_CARD, **BEST}, HIS_CARD)
    result = wifi_fix.undo(str(backup), ps)
    assert result["ok"]
    assert result["changed"] == {"RoamAggressiveness": ("0", "2"), "MIMOPowerSaveMode": ("3", "0")}
    assert not backup.exists()


def test_undo_with_no_backup_does_nothing(tmp_path):
    ps = FakePs()
    assert wifi_fix.undo(str(tmp_path / "none.json"), ps) == {"ok": True, "changed": {}, "failed": {}}
    assert ps.scripts == []


def test_undo_skips_restart_when_values_are_already_back(tmp_path):
    backup = tmp_path / "wifi_backup.json"
    backup.write_text(json.dumps({"RoamAggressiveness": "2"}), encoding="utf-8")
    ps = FakePs(HIS_CARD)
    result = wifi_fix.undo(str(backup), ps)
    assert result["ok"] and result["changed"] == {}
    assert len(ps.scripts) == 1 and not backup.exists()


def test_undo_keeps_backup_when_it_fails(tmp_path):
    backup = tmp_path / "wifi_backup.json"
    backup.write_text(json.dumps({"RoamAggressiveness": "2"}), encoding="utf-8")
    ps = FakePs({**HIS_CARD, **BEST}, {**HIS_CARD, **BEST})   # driver kept 0
    result = wifi_fix.undo(str(backup), ps)
    assert not result["ok"] and result["failed"] == {"RoamAggressiveness": "0"}
    assert backup.exists()


def test_load_backup_ignores_bad_files_and_entries(tmp_path):
    path = tmp_path / "b.json"
    assert wifi_fix.load_backup(str(path)) == {}
    path.write_text("[1, 2]", encoding="utf-8")
    assert wifi_fix.load_backup(str(path)) == {}
    path.write_text(json.dumps({"RoamAggressiveness": "2", "Evil": "1", "uAPSDSupport": "x"}),
                    encoding="utf-8")
    assert wifi_fix.load_backup(str(path)) == {"RoamAggressiveness": "2"}
    os.remove(path)
