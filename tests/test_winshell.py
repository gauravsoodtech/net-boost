import base64
import subprocess

import pytest

from core import winshell


def _fake_run(stdout=b"", stderr=b"", returncode=0, calls=None):
    def run(args, **kwargs):
        if calls is not None:
            calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, returncode, stdout, stderr)
    return run


def test_returns_parsed_json_and_hides_the_window():
    calls = []
    data = winshell.run_powershell_json("@{a=1} | ConvertTo-Json", run=_fake_run(b'{"a": 1}', calls=calls))
    assert data == {"a": 1}
    args, kwargs = calls[0]
    assert args[0] == "powershell" and "-EncodedCommand" in args
    assert kwargs["creationflags"] == winshell.CREATE_NO_WINDOW
    script = base64.b64decode(args[-1]).decode("utf-16-le")
    assert "@{a=1} | ConvertTo-Json" in script
    assert "try {" in script and "catch" in script


def test_ignores_bom_and_noise_around_the_json():
    out = "﻿some noise {\"a\": 2} tail".encode("utf-8")
    assert winshell.run_powershell_json("x", run=_fake_run(out)) == {"a": 2}


def test_raises_powershell_error_message():
    run = _fake_run(b'{"error": "Access is denied."}', returncode=1)
    with pytest.raises(RuntimeError, match="Access is denied"):
        winshell.run_powershell_json("x", run=run)


def test_raises_stderr_when_there_is_no_json():
    with pytest.raises(RuntimeError, match="boom"):
        winshell.run_powershell_json("x", run=_fake_run(b"", b"boom", returncode=1))


def test_raises_when_output_is_not_json():
    with pytest.raises(RuntimeError):
        winshell.run_powershell_json("x", run=_fake_run(b"{not json}"))
