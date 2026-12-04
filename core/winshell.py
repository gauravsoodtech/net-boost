"""
core/winshell.py
Run a PowerShell script with no console window and get JSON back.

The script goes in as -EncodedCommand (base64 UTF-16), so quotes and paths
never need escaping on the command line. Errors come back as {"error": ...}
inside a try/catch, so the caller gets a clean message instead of CLIXML.
"""
import base64
import json
import subprocess

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PREFIX = (
    "$ProgressPreference = 'SilentlyContinue'; "
    "$WarningPreference = 'SilentlyContinue'; "
    "$ErrorActionPreference = 'Stop'; "
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; "
)


def run_powershell_json(script: str, timeout: float = 30, run=subprocess.run) -> dict:
    """Run *script* (which must print one JSON object) and return it as a dict.

    Raises RuntimeError with PowerShell's own message when the script fails.
    """
    wrapped = (
        _PREFIX
        + "try { " + script + " } catch { "
        + "@{ error = [string]$_.Exception.Message } | ConvertTo-Json -Compress; exit 1 }"
    )
    encoded = base64.b64encode(wrapped.encode("utf-16-le")).decode("ascii")
    proc = run(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-EncodedCommand", encoded],
        capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
    )
    out = (proc.stdout or b"").decode("utf-8", "replace").lstrip("﻿")
    start, end = out.find("{"), out.rfind("}")
    data = None
    if 0 <= start < end:
        try:
            data = json.loads(out[start:end + 1])
        except ValueError:
            data = None
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(data["error"])
    if proc.returncode != 0 or not isinstance(data, dict):
        err = (proc.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(err[:300] or f"PowerShell exited with code {proc.returncode}")
    return data
