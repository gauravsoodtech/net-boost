import os
import subprocess
import sys

import pytest

from core import autostart


def test_command_from_source_runs_main_py_in_tray():
    program, args, folder = autostart.command()
    assert os.path.basename(program).lower() in ("pythonw.exe", "python.exe")
    assert args.endswith("--tray") and "main.py" in args
    assert os.path.isfile(os.path.join(folder, "main.py"))


def test_command_when_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Apps\NetBoost\NetBoost.exe")
    assert autostart.command() == (r"C:\Apps\NetBoost\NetBoost.exe", "--tray", r"C:\Apps\NetBoost")


def _fake_run(returncodes, calls):
    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, returncodes.pop(0), b"", b"")
    return run


def test_is_enabled_asks_task_scheduler():
    calls = []
    assert autostart.is_enabled(_fake_run([0], calls)) is True
    assert calls[0] == ["schtasks", "/Query", "/TN", "NetBoost"]
    assert autostart.is_enabled(_fake_run([1], [])) is False


def test_enable_registers_an_elevated_logon_task(monkeypatch):
    monkeypatch.setattr(autostart, "command",
                        lambda: (r"C:\It's here\NetBoost.exe", "--tray", r"C:\It's here"))
    scripts = []
    autostart.enable(lambda script, timeout=30: scripts.append(script) or {"ok": True})
    script = scripts[0]
    assert "-Execute 'C:\\It''s here\\NetBoost.exe'" in script     # quote doubled, not broken
    assert "-Argument '--tray'" in script
    assert "-RunLevel Highest" in script and "-AtLogOn" in script
    assert "-AllowStartIfOnBatteries" in script and "-DontStopIfGoingOnBatteries" in script
    assert "-ExecutionTimeLimit ([TimeSpan]::Zero)" in script
    assert "Register-ScheduledTask -TaskName 'NetBoost'" in script


def test_disable_deletes_the_task():
    calls = []
    autostart.disable(_fake_run([0, 1], calls))
    assert calls[0] == ["schtasks", "/Delete", "/TN", "NetBoost", "/F"]


def test_disable_raises_if_the_task_is_still_there():
    with pytest.raises(RuntimeError):
        autostart.disable(_fake_run([1, 0], []))
