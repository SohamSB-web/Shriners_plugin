# -*- coding: utf-8 -*-
"""
Clinical reference helpers shared by the Case Presentation page and the PDF export.

* Which normative (typically-developing) GCD to compare a session against.
  Walking trials must be compared with the *walking* norm (``TD_Ave.GCD``);
  the running norm (``TD_Run_Ave.GCD``) has toe-off near 37 % of the cycle and
  very different joint ranges, so it is never used silently for walking.
* Whether a processed trial (GCD) was computed with the static calibration of
  the session it sits in. A GCD processed against another session's static
  calibration produces meaningless joint angles.
* Windows extended-length paths, so reports can be written below deep patient
  folders (beyond the 260 character MAX_PATH limit).
"""

from __future__ import annotations

import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_MAC_DIR = Path(__file__).resolve().parent.parent.parent / "MAC_CasePresentation"


# ── Normative data ──────────────────────────────────────────────────────────

@dataclass
class NormReference:
    path: Optional[Path]
    kind: str  # "walking" | "running" | ""
    notice: str = ""  # shown to the user when the expected norm is unavailable

    @property
    def label(self) -> str:
        if not self.path:
            return "No normative data"
        return f"Norm: TD {self.kind} ({self.path.name})"


def is_running_activity(activity: str | None) -> bool:
    return "run" in (activity or "").lower()


def resolve_norm_reference(activity: str | None = "", settings=None) -> NormReference:
    """Pick the normative GCD for a session's activity.

    The paths come from Settings (``NormAveGCDFileName`` / ``NormRunAveGCDFileName``),
    falling back to ``MAC_CasePresentation``. When the matching norm file is
    missing, no norm is returned (instead of the other activity's norm).
    """
    if settings is None:
        try:
            from app.services.settings_service import SettingsService
            settings = SettingsService().load_app_settings()
        except Exception:  # pragma: no cover - settings are optional here
            settings = None

    running = is_running_activity(activity)
    kind = "running" if running else "walking"
    configured = getattr(settings, "norm_run_ave_gcd_filename" if running else "norm_ave_gcd_filename", "") or ""
    default = _MAC_DIR / ("TD_Run_Ave.GCD" if running else "TD_Ave.GCD")
    for candidate in (configured, str(default)):
        if candidate and Path(candidate).is_file():
            return NormReference(Path(candidate), kind)
    notice = (
        f"No {kind} normative data: {default.name} was not found. "
        f"Set the {kind} norm GCD in Settings to show the normal range."
    )
    logger.warning(notice)
    return NormReference(None, kind, notice)


def norm_toe_off(norm_data) -> Optional[float]:
    """Toe-off (% gait cycle) of a normative GCD, which stores ``FootOff`` without a side prefix."""
    if norm_data is None:
        return None
    for key in ("FootOff", "LeftFootOff", "RightFootOff"):
        data = norm_data.get_variable(key)
        if data:
            try:
                value = float(data[0])
            except (TypeError, ValueError):
                continue
            if 0 < value < 100:
                return value
    return None


# ── Calibration provenance ──────────────────────────────────────────────────

def _session_of_static(static_file: str) -> tuple[str, str]:
    """(patient folder, session folder) names that a static calibration file belongs to."""
    p = PureWindowsPath(static_file.strip()) if "\\" in static_file else Path(static_file.strip())
    folder = p.parent
    if folder.name.lower() == "calibration":
        folder = folder.parent
    return folder.parent.name, folder.name


def foreign_calibration(gcd, session_dir: str | Path) -> Optional[str]:
    """Return the static file a trial was processed with, if it belongs to another session.

    Folder *names* are compared (not full paths) so data copied between computers
    is still recognised as the same session.
    """
    if gcd is None or not session_dir:
        return None
    data = gcd.get_variable("StaticFileName")
    static_file = str(data[0]).strip() if data else ""
    if not static_file:
        return None
    patient, session = _session_of_static(static_file)
    sdir = Path(session_dir)
    if sdir.is_file():
        sdir = sdir.parent
    if session.casefold() == sdir.name.casefold() and patient.casefold() == sdir.parent.name.casefold():
        return None
    return static_file


def foreign_calibration_trials(trials: Dict[str, object], session_dir: str | Path) -> Dict[str, str]:
    """Map trial key -> foreign static file for every trial processed against another session."""
    out = {}
    for key, gcd in trials.items():
        static_file = foreign_calibration(gcd, session_dir)
        if static_file:
            out[key] = static_file
    return out


def describe_foreign_trials(foreign: Dict[str, str]) -> str:
    if not foreign:
        return ""
    keys = sorted(foreign, key=lambda k: (k[0], int(k[1:]) if k[1:].isdigit() else 0))
    sessions = sorted({_session_of_static(v)[1] for v in foreign.values()})
    return (
        f"Trials {', '.join(keys)} were processed with the static calibration of another "
        f"session ({', '.join(sessions)}). Their joint angles are not valid for this session — "
        f"reprocess them in Dynamic Analysis."
    )


# ── Long Windows paths ──────────────────────────────────────────────────────

def long_path(path: str | Path) -> str:
    r"""Absolute path usable for file I/O beyond MAX_PATH on Windows (``\\?\`` prefix)."""
    p = os.path.abspath(str(path))
    if sys.platform != "win32" or p.startswith("\\\\?\\"):
        return p
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def short_path(path: str | Path) -> str:
    """8.3 short form of an existing path on Windows, for shell APIs limited to MAX_PATH."""
    p = os.path.abspath(str(path))
    if sys.platform != "win32" or len(p) < 240:
        return p
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(long_path(p), buf, len(buf))
        if 0 < n < len(buf):
            result = buf.value
            return result[4:] if result.startswith("\\\\?\\") else result
    except Exception:  # pragma: no cover - best effort only
        pass
    return p
