# -*- coding: utf-8 -*-
"""
Clinical reference helpers shared by the Case Presentation page and the PDF export.

* One user-selected normative GCD, shared by all activities.
  The default is ``MAC_CasePresentation/TD_Ave.GCD``.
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
    kind: str  # "shared"
    notice: str = ""  # shown to the user when the expected norm is unavailable

    @property
    def label(self) -> str:
        if not self.path:
            return "No normative data"
        return f"Norm: {self.path.name}"


def resolve_norm_reference(activity: str | None = "", settings=None) -> NormReference:
    """Resolve the single configured reference, regardless of session activity.

    Use TD_Ave.GCD only when no path is configured. A missing custom file
    produces a notice instead of silently selecting a different reference.
    """
    if settings is None:
        try:
            from app.services.settings_service import SettingsService
            settings = SettingsService().load_app_settings()
        except Exception:  # pragma: no cover - settings are optional here
            settings = None

    configured = getattr(settings, "norm_ave_gcd_filename", "") or ""
    path = Path(configured.strip()) if configured.strip() else _MAC_DIR / "TD_Ave.GCD"
    if not path.is_absolute():
        path = _MAC_DIR / path
    path = path.resolve()
    if path.is_file():
        return NormReference(path, "shared")
    notice = (
        f"No normative data: {path} was not found. "
        "Select the reference file under Norm GCD in Settings."
    )
    logger.warning(notice)
    return NormReference(None, "shared", notice)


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
