"""
fps_booster.py — FPS and system-level optimizer for NetBoost.

Applies power plan changes, P-core affinity, timer resolution, Game DVR
disabling, SysMain service stopping, visual-effects suppression, and
fullscreen optimization disabling for a target game process.

All operations use graceful try/except fallbacks so that a failure in one
step does not block the rest.  Requires administrator privileges for most
operations.
"""

import ctypes
import ctypes.wintypes
import logging
import os
import subprocess
import winreg

import psutil

from core import apply_report

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

ULTIMATE_PERF_GUID = "e9a42b02-d5df-448d-aa00-03f14749eb61"
PROCESS_ALL_ACCESS = 0x1F0FFF

# Registry paths
_GAME_DVR_KEY      = r"Software\Microsoft\Windows\CurrentVersion\GameDVR"
_APP_COMPAT_LAYERS = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"

# ctypes / Win32 constants
_SPI_GETANIMATION = 0x0048
_SPI_SETANIMATION = 0x0049


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _get_process_path(pid: int) -> str:
    """Return the executable path of process *pid* via psutil."""
    return psutil.Process(pid).exe()


def _parse_logical_proc_info_ex(raw: bytes, total_length: int,
                                ptr_size: int | None = None) -> int | None:
    """Parse a ``GetLogicalProcessorInformationEx(RelationProcessorCore)``
    buffer and return the combined affinity mask of all logical processors
    that belong to cores with the highest ``EfficiencyClass``.

    Returns ``None`` when the CPU is not hybrid (single efficiency class),
    when fewer than two cores are reported, or when the resulting mask is
    zero. The ``ptr_size`` parameter exists for tests on systems where
    ``ctypes.c_size_t`` differs from the buffer's KAFFINITY width.
    """
    if ptr_size is None:
        ptr_size = ctypes.sizeof(ctypes.c_size_t)

    # SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX layout (RelationProcessorCore):
    #   DWORD Relationship   @ +0
    #   DWORD Size           @ +4
    #   PROCESSOR_RELATIONSHIP:
    #     BYTE  Flags             @ +8
    #     BYTE  EfficiencyClass   @ +9
    #     BYTE  Reserved[20]      @ +10..+29
    #     WORD  GroupCount        @ +30
    #     GROUP_AFFINITY[]        @ +32 (KAFFINITY + WORD Group + WORD[3] Reserved)
    cores: list[tuple[int, int]] = []  # (efficiency_class, group0_mask)
    offset = 0
    while offset < total_length:
        size = int.from_bytes(raw[offset + 4:offset + 8], "little")
        if size <= 0:
            break
        efficiency = raw[offset + 9]
        group_count = int.from_bytes(raw[offset + 30:offset + 32], "little")

        mask_off = offset + 32
        core_mask = 0
        for _ in range(group_count):
            grp_mask = int.from_bytes(raw[mask_off:mask_off + ptr_size], "little")
            grp_id = int.from_bytes(raw[mask_off + ptr_size:mask_off + ptr_size + 2], "little")
            if grp_id == 0:
                core_mask |= grp_mask
            mask_off += ptr_size + 8  # KAFFINITY + WORD + WORD[3]

        cores.append((efficiency, core_mask))
        offset += size

    if len(cores) < 2:
        return None

    eff_classes = {c[0] for c in cores}
    if len(eff_classes) < 2:
        # Same efficiency class everywhere → CPU is not hybrid.
        return None

    max_eff = max(eff_classes)
    p_mask = 0
    for eff, m in cores:
        if eff == max_eff:
            p_mask |= m

    return p_mask or None


def _detect_p_cores_winapi() -> int | None:
    """Detect P-core affinity via ``GetLogicalProcessorInformationEx``.

    Returns the combined affinity mask of all cores with the highest
    ``EfficiencyClass`` in group 0, or ``None`` when the CPU is not hybrid
    or the Win32 call fails. Multi-group (server) systems return ``None``
    because we only consider group 0.
    """
    try:
        kernel32 = ctypes.windll.kernel32
        RelationProcessorCore = 0

        length = ctypes.wintypes.DWORD(0)
        kernel32.GetLogicalProcessorInformationEx(
            RelationProcessorCore, None, ctypes.byref(length)
        )
        if length.value == 0:
            return None

        buf = (ctypes.c_byte * length.value)()
        if not kernel32.GetLogicalProcessorInformationEx(
            RelationProcessorCore, buf, ctypes.byref(length)
        ):
            return None

        p_mask = _parse_logical_proc_info_ex(bytes(buf), length.value)
        if p_mask is None:
            return None

        logger.info("detect_p_cores_winapi: P-core mask=0x%X", p_mask)
        return p_mask

    except Exception as exc:
        logger.debug("_detect_p_cores_winapi failed: %s", exc)
        return None


def detect_hybrid_cpu_p_core_mask() -> int:
    """
    Return a CPU affinity bitmask that covers only Performance (P) cores.

    Layered detection:
      1. Win32 ``GetLogicalProcessorInformationEx`` — authoritative on all
         Windows 10+ hybrid CPUs. Reads per-core ``EfficiencyClass``.
      2. Per-logical-processor ``~MHz`` registry grouping — works when the
         OS hasn't reported distinct efficiency classes but cores idle at
         different frequencies (rare; older systems).

    Falls back to ``0xFFFFFFFF`` (sentinel meaning "no detection") when
    every path fails. Callers MUST clamp the returned mask to the live
    system affinity mask before passing it to ``SetProcessAffinityMask``,
    or Win32 will reject the call — the sentinel is wider than any real
    CPU's logical-processor count.
    """
    winapi_mask = _detect_p_cores_winapi()
    if winapi_mask is not None:
        return winapi_mask

    _PROC_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor"

    try:
        # Read ~MHz for each logical processor.
        freqs: list[tuple[int, int]] = []  # (logical_index, mhz)
        i = 0
        while True:
            try:
                mhz = _read_hklm(f"{_PROC_KEY}\\{i}", "~MHz")
                if mhz is None:
                    break
                freqs.append((i, int(mhz)))
                i += 1
            except Exception:
                break

        if len(freqs) < 2:
            logger.debug("detect_hybrid_cpu: fewer than 2 logical processors found")
            return 0xFFFFFFFF

        # Group by frequency.
        freq_values = [f[1] for f in freqs]
        max_freq = max(freq_values)
        min_freq = min(freq_values)

        # If all cores run at the same frequency, this is not a hybrid CPU
        # (or the E-cores are same-clocked, which is rare).
        if max_freq - min_freq < 100:
            logger.debug(
                "detect_hybrid_cpu: uniform frequency (%d MHz) — not hybrid or same-clocked",
                max_freq,
            )
            return 0xFFFFFFFF

        # Threshold: anything within 200 MHz of the max is a P-core.
        threshold = max_freq - 200
        p_core_indices = [idx for idx, mhz in freqs if mhz > threshold]

        if not p_core_indices:
            logger.debug("detect_hybrid_cpu: no P-cores above threshold")
            return 0xFFFFFFFF

        mask = 0
        for idx in p_core_indices:
            mask |= (1 << idx)

        logger.info(
            "detect_hybrid_cpu: %d P-core threads (of %d total), mask=0x%X "
            "(P-core: %d MHz, E-core: %d MHz)",
            len(p_core_indices), len(freqs), mask, max_freq, min_freq,
        )
        return mask

    except Exception as exc:
        logger.debug("detect_hybrid_cpu_p_core_mask: detection failed: %s", exc)
        return 0xFFFFFFFF


def _read_hklm(subkey: str, value_name: str):
    """Read a registry value from HKLM.  Returns the value or None."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_QUERY_VALUE
        ) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return value
    except OSError:
        return None


def _write_hkcu(subkey: str, value_name: str, value: int,
                value_type: int = winreg.REG_DWORD) -> None:
    """Write a registry value to HKCU, creating the key if needed."""
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, value_name, 0, value_type, value)
    logger.info("fps_booster: HKCU\\%s\\%s = %r", subkey, value_name, value)


def _read_hkcu(subkey: str, value_name: str):
    """Read a registry value from HKCU.  Returns (value, type) or None."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_QUERY_VALUE
        ) as key:
            return winreg.QueryValueEx(key, value_name)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("fps_booster: HKCU read %s: %s", value_name, exc)
        return None


def _delete_hkcu(subkey: str, value_name: str) -> bool:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, value_name)
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        logger.warning("fps_booster: HKCU delete %s: %s", value_name, exc)
        return False


# ---------------------------------------------------------------------------
# Affinity & timer
# ---------------------------------------------------------------------------

def set_p_core_affinity(pid: int) -> int:
    """
    Set P-core affinity on *pid* via ``SetProcessAffinityMask``.

    Returns the old affinity mask.  Raises ``OSError`` on failure.

    The detected P-core mask is always intersected with the live system
    affinity mask before being passed to Win32 — ``SetProcessAffinityMask``
    rejects any mask that includes bits outside the system mask, and the
    ``0xFFFFFFFF`` "unknown" sentinel from ``detect_hybrid_cpu_p_core_mask``
    is wider than every real CPU's logical-processor count.
    """
    mask = detect_hybrid_cpu_p_core_mask()
    kernel32 = ctypes.windll.kernel32

    handle = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
    if not handle:
        raise OSError(f"OpenProcess failed for PID {pid}")

    try:
        old_mask = ctypes.c_size_t(0)
        system_mask = ctypes.c_size_t(0)

        if not kernel32.GetProcessAffinityMask(
            handle,
            ctypes.byref(old_mask),
            ctypes.byref(system_mask),
        ):
            raise OSError(f"GetProcessAffinityMask failed for PID {pid}")

        effective = mask & system_mask.value
        if effective == 0:
            # Detection produced no overlap with the system — leave affinity
            # untouched rather than blanking it to zero (which Win32 also
            # rejects).
            logger.warning(
                "fps_booster: PID %d affinity unchanged — detected mask 0x%X "
                "has no overlap with system mask 0x%X",
                pid, mask, system_mask.value,
            )
            return old_mask.value

        if effective == old_mask.value:
            logger.info(
                "fps_booster: PID %d affinity already 0x%X — no change",
                pid, effective,
            )
            return old_mask.value

        if not kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(effective)):
            raise OSError(
                f"SetProcessAffinityMask failed for PID {pid} "
                f"(mask=0x{effective:X}, system=0x{system_mask.value:X})"
            )

        logger.info(
            "fps_booster: PID %d affinity set to 0x%X (was 0x%X, system 0x%X)",
            pid, effective, old_mask.value, system_mask.value,
        )
        return old_mask.value
    finally:
        kernel32.CloseHandle(handle)


def set_timer_resolution(interval_100ns: int) -> None:
    """
    Set the Windows timer resolution to *interval_100ns* (units of 100 ns).

    Calls ``ntdll.NtSetTimerResolution``.  A value of 5000 gives ~0.5 ms.
    """
    ntdll = ctypes.windll.ntdll
    current = ctypes.c_ulong(0)
    status = ntdll.NtSetTimerResolution(
        ctypes.c_ulong(interval_100ns),
        ctypes.c_bool(True),
        ctypes.byref(current),
    )
    if status != 0:
        raise OSError(f"NtSetTimerResolution failed with NTSTATUS 0x{status:08X}")
    logger.info("fps_booster: timer resolution set to %d × 100ns.", interval_100ns)


# ---------------------------------------------------------------------------
# Power plan helpers
# ---------------------------------------------------------------------------

def get_active_power_plan() -> str:
    """
    Return the GUID of the currently active power plan.

    Parses the output of ``powercfg /getactivescheme``.
    """
    result = subprocess.run(
        ["powercfg", "/getactivescheme"],
        capture_output=True, text=True, timeout=10,
    )
    import re
    match = re.search(
        r"Power Scheme GUID:\s+([0-9a-fA-F\-]{36})",
        result.stdout,
    )
    if match:
        return match.group(1)
    return result.stdout.strip()


def set_power_plan(guid: str) -> None:
    """Activate the power plan identified by *guid*."""
    subprocess.run(
        ["powercfg", "/setactive", guid],
        check=True, capture_output=True, text=True, timeout=10,
    )
    logger.info("fps_booster: power plan set to %s.", guid)


def _ensure_ultimate_perf_plan() -> str:
    """
    Ensure the Ultimate Performance plan exists and return its GUID.

    Tries ``powercfg /duplicatescheme`` first; falls back to the built-in
    SCHEME_MIN (High Performance) if that fails.
    """
    try:
        result = subprocess.run(
            ["powercfg", "/duplicatescheme", ULTIMATE_PERF_GUID],
            capture_output=True, text=True, timeout=10,
        )
        import re
        match = re.search(r"([0-9a-fA-F\-]{36})", result.stdout)
        if match:
            new_guid = match.group(1)
            logger.info("fps_booster: Ultimate Performance plan duplicated: %s", new_guid)
            return new_guid
    except Exception as exc:
        logger.warning("fps_booster: could not duplicate Ultimate Performance plan: %s", exc)

    # Fall back to High Performance (SCHEME_MIN).
    return "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"


# ---------------------------------------------------------------------------
# SysMain (Superfetch) service
# ---------------------------------------------------------------------------

def _stop_sysmain() -> bool:
    """Stop the SysMain service.  Returns True if stopped successfully."""
    try:
        import win32service
        import win32serviceutil
        state = win32serviceutil.QueryServiceStatus("SysMain")[1]
        if state == win32service.SERVICE_STOPPED:
            return False  # Already stopped — nothing to undo.
        win32serviceutil.StopService("SysMain")
        logger.info("fps_booster: SysMain service stopped.")
        return True
    except Exception as exc:
        logger.warning("fps_booster: could not stop SysMain: %s", exc)
        return False


def _start_sysmain() -> bool:
    if _sysmain_is_stopped() is False:
        return True
    try:
        import win32serviceutil
        win32serviceutil.StartService("SysMain")
        logger.info("fps_booster: SysMain service started.")
        return True
    except Exception as exc:
        logger.warning("fps_booster: could not start SysMain: %s", exc)
        return False


def _sysmain_is_stopped() -> bool | None:
    """Return True/False if SysMain is stopped, or None if its status can't be read."""
    try:
        import win32service
        import win32serviceutil
        state = win32serviceutil.QueryServiceStatus("SysMain")[1]
        return state == win32service.SERVICE_STOPPED
    except Exception as exc:
        logger.warning("fps_booster: could not query SysMain status: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Visual effects
# ---------------------------------------------------------------------------

class _ANIMATIONINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("iMinAnimate", ctypes.c_int)]


def _get_animation_state() -> int:
    """Read the current iMinAnimate value (1 = animations on, 0 = off)."""
    ai = _ANIMATIONINFO()
    ai.cbSize = ctypes.sizeof(_ANIMATIONINFO)
    ctypes.windll.user32.SystemParametersInfoW(
        _SPI_GETANIMATION, ctypes.sizeof(_ANIMATIONINFO), ctypes.byref(ai), 0
    )
    return ai.iMinAnimate


def _disable_animations() -> int:
    """Suppress window animations. Returns previous iMinAnimate value."""
    prev = _get_animation_state()
    ai = _ANIMATIONINFO()
    ai.cbSize = ctypes.sizeof(_ANIMATIONINFO)
    ai.iMinAnimate = 0
    ctypes.windll.user32.SystemParametersInfoW(
        _SPI_SETANIMATION, ctypes.sizeof(_ANIMATIONINFO), ctypes.byref(ai), 3
    )
    logger.info("fps_booster: window animations disabled (was %d).", prev)
    return prev


def _restore_animations(prev_value: int) -> None:
    """Restore window animations to a previously saved iMinAnimate value."""
    ai = _ANIMATIONINFO()
    ai.cbSize = ctypes.sizeof(_ANIMATIONINFO)
    ai.iMinAnimate = prev_value
    ctypes.windll.user32.SystemParametersInfoW(
        _SPI_SETANIMATION, ctypes.sizeof(_ANIMATIONINFO), ctypes.byref(ai), 3
    )
    logger.info("fps_booster: window animations restored to %d.", prev_value)


# ---------------------------------------------------------------------------
# Fullscreen optimisation (AppCompatFlags)
# ---------------------------------------------------------------------------

def _set_fullscreen_opt(game_exe_path: str, disable: bool) -> str | None:
    """
    Add or remove DISABLEDXMAXIMIZEDWINDOWEDMODE from AppCompatFlags\\Layers.

    Returns the previous value string, or None if it was absent.
    """
    try:
        prev = _read_hkcu(_APP_COMPAT_LAYERS, game_exe_path)
        if disable:
            existing = prev[0] if prev else ""
            flag = "DISABLEDXMAXIMIZEDWINDOWEDMODE"
            if flag not in existing:
                new_val = (existing + " " + flag).strip()
                _write_hkcu(_APP_COMPAT_LAYERS, game_exe_path, new_val, winreg.REG_SZ)
            logger.info("fps_booster: fullscreen optimisation disabled for '%s'.", game_exe_path)
        return prev[0] if prev else None
    except Exception as exc:
        logger.warning("fps_booster: fullscreen opt change failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def apply(settings: dict, game_pid: int = None) -> dict:
    """
    Apply FPS and system optimizations according to *settings*.

    Settings keys consumed:
    - ``power_plan``        — switch to Ultimate Performance plan
    - ``pcores_affinity``   — set P-core affinity on *game_pid*
    - ``timer_resolution``  — set 0.5 ms timer resolution
    - ``game_dvr_off``      — disable Windows Game DVR
    - ``sysmain_off``       — stop SysMain service
    - ``visual_effects_off``— disable window animations
    - ``fullscreen_opt_off``— add DISABLEDXMAXIMIZEDWINDOWEDMODE for game exe

    Returns a *backup* dict suitable for :func:`restore`.
    """
    backup: dict = {"_verify": apply_report.new_report()}
    report = backup["_verify"]

    # --- Power plan ---
    if settings.get("power_plan"):
        try:
            current_plan = get_active_power_plan()
            backup["power_plan"] = current_plan
            target_guid = _ensure_ultimate_perf_plan()
            set_power_plan(target_guid)
            backup["power_plan_applied"] = target_guid
            active = get_active_power_plan()
            if active == target_guid:
                apply_report.record_verified(report, "power_plan")
            else:
                apply_report.record_failed(report, "power_plan", target_guid, active,
                                           "active scheme did not change")
        except Exception as exc:
            logger.error("fps_booster: power plan change failed: %s", exc)
            apply_report.record_failed(report, "power_plan", "ultimate", None, f"error: {exc}")

    # --- P-core affinity ---
    # Deliberately NOT added to the verification report: the affinity we set is
    # transient by design — Source 2 / many UE titles reset their own affinity a
    # few seconds into init (hence MainWindow's re-pin window). An immediate
    # read-back would "pass" yet not reflect steady state, so verifying it here
    # would be misleading rather than useful.
    if settings.get("pcores_affinity") and game_pid is not None:
        try:
            old_mask = set_p_core_affinity(game_pid)
            backup["affinity_pid"]  = game_pid
            backup["affinity_mask"] = old_mask
        except Exception as exc:
            logger.error("fps_booster: affinity change failed for PID %d: %s", game_pid, exc)

    # --- Timer resolution ---
    # Deliberately NOT added to the verification report: timer resolution is a
    # system-wide shared minimum — the value Windows grants reflects every
    # process's request, not just ours, so "did our 0.5 ms stick" is not a
    # meaningful per-apply check. set_timer_resolution already raises on a bad
    # NTSTATUS, which is the signal that matters.
    if settings.get("timer_resolution"):
        try:
            set_timer_resolution(5000)  # 0.5 ms
            backup["timer_resolution_applied"] = True
        except Exception as exc:
            logger.error("fps_booster: timer resolution change failed: %s", exc)

    # --- Game DVR ---
    if settings.get("game_dvr_off"):
        try:
            prev = _read_hkcu(_GAME_DVR_KEY, "AppCaptureEnabled")
            backup["game_dvr_prev"] = prev  # (value, type) or None
            _write_hkcu(_GAME_DVR_KEY, "AppCaptureEnabled", 0)
            actual = _read_hkcu(_GAME_DVR_KEY, "AppCaptureEnabled")
            actual_val = actual[0] if isinstance(actual, (tuple, list)) and actual else None
            if actual_val == 0:
                apply_report.record_verified(report, "game_dvr_off")
            else:
                apply_report.record_failed(report, "game_dvr_off", 0, actual_val, "readback mismatch")
        except Exception as exc:
            logger.error("fps_booster: Game DVR disable failed: %s", exc)
            apply_report.record_failed(report, "game_dvr_off", 0, None, f"error: {exc}")

    # --- SysMain ---
    if settings.get("sysmain_off"):
        try:
            was_running = _stop_sysmain()
            backup["sysmain_was_running"] = was_running
            stopped = _sysmain_is_stopped()
            if stopped is True:
                apply_report.record_verified(report, "sysmain_off")
            elif stopped is False:
                apply_report.record_failed(report, "sysmain_off", "stopped", "running",
                                           "service still running")
            # stopped is None -> status unreadable; record nothing either way
        except Exception as exc:
            logger.error("fps_booster: SysMain stop failed: %s", exc)
            apply_report.record_failed(report, "sysmain_off", "stopped", None, f"error: {exc}")

    # --- Visual effects ---
    if settings.get("visual_effects_off"):
        try:
            prev_animate = _disable_animations()
            backup["visual_effects_prev"] = prev_animate
            if _get_animation_state() == 0:
                apply_report.record_verified(report, "visual_effects_off")
            else:
                apply_report.record_failed(report, "visual_effects_off", 0,
                                           _get_animation_state(), "animations still enabled")
        except Exception as exc:
            logger.error("fps_booster: visual effects disable failed: %s", exc)
            apply_report.record_failed(report, "visual_effects_off", 0, None, f"error: {exc}")

    # --- Fullscreen optimisation ---
    if settings.get("fullscreen_opt_off") and game_pid is not None:
        try:
            game_exe = _get_process_path(game_pid)
            prev_layer = _set_fullscreen_opt(game_exe, disable=True)
            backup["fullscreen_opt_game_exe"] = game_exe
            backup["fullscreen_opt_prev"]     = prev_layer
            actual = _read_hkcu(_APP_COMPAT_LAYERS, game_exe)
            actual_str = actual[0] if isinstance(actual, (tuple, list)) and actual else ""
            if "DISABLEDXMAXIMIZEDWINDOWEDMODE" in (actual_str or ""):
                apply_report.record_verified(report, "fullscreen_opt_off")
            else:
                apply_report.record_failed(report, "fullscreen_opt_off",
                                           "DISABLEDXMAXIMIZEDWINDOWEDMODE", actual_str,
                                           "flag not present after write")
        except Exception as exc:
            logger.error("fps_booster: fullscreen opt disable failed: %s", exc)
            apply_report.record_failed(report, "fullscreen_opt_off",
                                       "DISABLEDXMAXIMIZEDWINDOWEDMODE", None, f"error: {exc}")

    logger.info("fps_booster: apply() complete.")
    return backup


def restore(backup: dict) -> bool:
    """
    Reverse all changes recorded in *backup* (as returned by :func:`apply`).

    Each operation is individually try/except guarded.
    """
    ok = True
    # --- Power plan ---
    if "power_plan" in backup:
        try:
            set_power_plan(backup["power_plan"])
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore power plan failed: %s", exc)

    # --- P-core affinity ---
    if "affinity_pid" in backup:
        try:
            pid      = backup["affinity_pid"]
            old_mask = backup.get("affinity_mask", 0xFFFFFFFF)
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, pid)
            if handle:
                changed = kernel32.SetProcessAffinityMask(handle, ctypes.c_size_t(old_mask))
                kernel32.CloseHandle(handle)
                if changed:
                    logger.info("fps_booster: PID %d affinity restored to 0x%X.", pid, old_mask)
                else:
                    ok = False
                    logger.error("fps_booster: restore affinity failed for PID %d.", pid)
            elif psutil.pid_exists(pid):
                ok = False
                logger.error("fps_booster: could not open PID %d to restore affinity.", pid)
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore affinity failed: %s", exc)

    # --- Timer resolution (restore to default 15.625 ms = 156250 × 100ns) ---
    if backup.get("timer_resolution_applied"):
        try:
            set_timer_resolution(156250)
        except Exception as exc:
            ok = False
            logger.warning("fps_booster: restore timer resolution failed: %s", exc)

    # --- Game DVR ---
    if "game_dvr_prev" in backup:
        try:
            prev = backup["game_dvr_prev"]
            if prev is None:
                if _delete_hkcu(_GAME_DVR_KEY, "AppCaptureEnabled") is False:
                    ok = False
            else:
                value, vtype = prev
                _write_hkcu(_GAME_DVR_KEY, "AppCaptureEnabled", value, vtype)
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore Game DVR failed: %s", exc)

    # --- SysMain ---
    if backup.get("sysmain_was_running"):
        if _start_sysmain() is False:
            ok = False

    # --- Visual effects ---
    if "visual_effects_prev" in backup:
        try:
            _restore_animations(backup["visual_effects_prev"])
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore visual effects failed: %s", exc)
    elif backup.get("visual_effects_disabled"):
        # Legacy backup format (pre-V2): assume animations were on
        try:
            _restore_animations(1)
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore visual effects failed: %s", exc)

    # --- Fullscreen optimisation ---
    if "fullscreen_opt_game_exe" in backup:
        try:
            game_exe = backup["fullscreen_opt_game_exe"]
            prev_val = backup.get("fullscreen_opt_prev")
            if prev_val is None:
                if _delete_hkcu(_APP_COMPAT_LAYERS, game_exe) is False:
                    ok = False
            else:
                _write_hkcu(_APP_COMPAT_LAYERS, game_exe, prev_val, winreg.REG_SZ)
        except Exception as exc:
            ok = False
            logger.error("fps_booster: restore fullscreen opt failed: %s", exc)

    logger.info("fps_booster: restore() complete (ok=%s).", ok)
    return ok


# ---------------------------------------------------------------------------
# FpsBooster class — object-oriented wrapper used by the UI
# ---------------------------------------------------------------------------

class FpsBooster:
    """Object-oriented interface for FPS/system optimization (wraps module functions)."""

    def apply(self, settings: dict, game_pid: int = None) -> dict:
        return apply(settings, game_pid=game_pid)

    def restore(self, backup: dict) -> bool:
        return restore(backup)

    def get_active_power_plan(self) -> str:
        return get_active_power_plan()

    def set_power_plan(self, guid: str) -> None:
        set_power_plan(guid)

    def set_p_core_affinity(self, pid: int) -> int:
        return set_p_core_affinity(pid)

    def set_timer_resolution(self, interval_100ns: int) -> None:
        set_timer_resolution(interval_100ns)
