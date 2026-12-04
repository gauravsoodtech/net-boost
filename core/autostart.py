"""
core/autostart.py
Start NetBoost with Windows, in the tray, with no UAC popup.

A logon scheduled task with "run with highest privileges" starts the app
already elevated. The task is set to also start on battery and to never be
stopped after 3 days (both are Task Scheduler defaults we must turn off).
"""
import os
import subprocess
import sys

from core.winshell import CREATE_NO_WINDOW, run_powershell_json

TASK_NAME = "NetBoost"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def command() -> tuple:
    """(program, arguments, working folder) that starts NetBoost in the tray."""
    if getattr(sys, "frozen", False):
        return sys.executable, "--tray", os.path.dirname(sys.executable)
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    program = pythonw if os.path.exists(pythonw) else sys.executable
    return program, f'"{os.path.join(_ROOT, "main.py")}" --tray', _ROOT


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def is_enabled(run=subprocess.run) -> bool:
    proc = run(["schtasks", "/Query", "/TN", TASK_NAME],
               capture_output=True, creationflags=CREATE_NO_WINDOW)
    return proc.returncode == 0


def enable(run_ps=run_powershell_json) -> None:
    """Create (or replace) the logon task. Needs admin. Raises RuntimeError."""
    program, args, folder = command()
    run_ps(
        f"$action = New-ScheduledTaskAction -Execute {_ps_quote(program)} "
        f"-Argument {_ps_quote(args)} -WorkingDirectory {_ps_quote(folder)}; "
        '$user = "$env:USERDOMAIN\\$env:USERNAME"; '
        "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user; "
        "$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive "
        "-RunLevel Highest; "
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) "
        "-MultipleInstances IgnoreNew; "
        f"Register-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Action $action "
        "-Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null; "
        "@{ ok = $true } | ConvertTo-Json -Compress"
    )


def disable(run=subprocess.run) -> None:
    """Remove the logon task. Raises RuntimeError if it is still there after."""
    run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
        capture_output=True, creationflags=CREATE_NO_WINDOW)
    if is_enabled(run):
        raise RuntimeError("Could not remove the NetBoost startup task.")
