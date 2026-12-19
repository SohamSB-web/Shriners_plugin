# -*- coding: utf-8 -*-
"""Read the measurements a completed static calibration saved to its Static_*.py file.

The file is parsed as text (never executed). Only ``self.value<Name> = ...`` lines
holding a quoted string or an ``np.array([...])`` literal are read.
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from app.services.session_organizer import find_static_calibration_files

_LINE = re.compile(r"^\s*self\.value(\w+)\s*=\s*(.+?)\s*$")
_ARRAY = re.compile(r"^np\.array\((.*)\)$", re.S)
CALIBRATED_MARKER = "valueEPelvisAnatRelTech"


@dataclass
class MeasurementRow:
    name: str
    left: str = "—"
    right: str = "—"
    unit: str = ""
    note: str = ""


@dataclass
class MeasurementGroup:
    title: str
    rows: List[MeasurementRow] = field(default_factory=list)


@dataclass
class StaticResults:
    source: Path
    groups: List[MeasurementGroup]


def parse_static_values(text: str) -> Dict[str, object]:
    """Map value names (without the ``value`` prefix) to str or nested-list numbers."""
    values: Dict[str, object] = {}
    for line in text.splitlines():
        match = _LINE.match(line)
        if not match:
            continue
        name, raw = match.groups()
        raw = raw.split(" #", 1)[0].strip()
        array = _ARRAY.match(raw)
        try:
            values[name] = ast.literal_eval(array.group(1) if array else raw)
        except (ValueError, SyntaxError):
            continue
    return values


def find_calibrated_static_file(session_dir: str | Path, preferred: str | Path = "") -> Optional[Path]:
    """The most recently written calibrated Static_*.py of a session; the preferred file wins a tie."""
    def calibrated(path: Path) -> bool:
        try:
            return path.is_file() and CALIBRATED_MARKER in path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    candidates = ([Path(preferred)] if preferred else []) + find_static_calibration_files(session_dir)
    files = [f for f in candidates if calibrated(f)]
    if not files:
        return None
    return max(files, key=lambda f: (f.stat().st_mtime, bool(preferred) and f == Path(preferred)))


def _num(value: object) -> Optional[float]:
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _fmt(value: object, digits: int, scale: float = 1.0) -> str:
    number = _num(value)
    return "—" if number is None else f"{number * scale:.{digits}f}"


def _vector(value: object) -> Optional[List[float]]:
    if isinstance(value, (list, tuple)) and len(value) == 3:
        numbers = [_num(v) for v in value]
        if all(n is not None for n in numbers):
            return numbers  # type: ignore[return-value]
    return None


def _fmt_vector(value: object) -> str:
    vec = _vector(value)
    return "—" if vec is None else "(" + ", ".join(f"{v:.1f}" for v in vec) + ")"


def _rotation_angle(value: object) -> Optional[float]:
    """Angle (deg) of the rotation between the anatomical and technical frames."""
    if not (isinstance(value, (list, tuple)) and len(value) == 3
            and all(isinstance(r, (list, tuple)) and len(r) == 3 for r in value)):
        return None
    try:
        trace = sum(float(value[i][i]) for i in range(3))
    except (TypeError, ValueError):
        return None
    return math.degrees(math.acos(max(-1.0, min(1.0, (trace - 1.0) / 2.0))))


def _fmt_angle(value: object) -> str:
    angle = _rotation_angle(value)
    return "—" if angle is None else f"{angle:.1f}"


def _text(value: object) -> str:
    text = str(value).strip() if value is not None else ""
    return text or "—"


def _row(values, name, key_l, key_r, unit="", digits=3, scale=1.0, note="") -> MeasurementRow:
    return MeasurementRow(name, _fmt(values.get(key_l), digits, scale), _fmt(values.get(key_r), digits, scale), unit, note)


def build_groups(values: Dict[str, object]) -> List[MeasurementGroup]:
    v = values
    metres = str(v.get("MeasurementUnits", "m")).strip().lower() in ("", "m")
    length_unit, scale = ("mm", 1000.0) if metres else ("mm", 1.0)

    anthro = MeasurementGroup("Anthropometric inputs", [
        MeasurementRow("Body mass", _fmt(v.get("BodyMass"), 1), "", "kg"),
        MeasurementRow("Height", _fmt(v.get("Height"), 0, scale), "", length_unit),
        MeasurementRow("ASIS breadth", _fmt(v.get("ASISdist"), 0, scale), "", length_unit),
        _row(v, "Leg length", "LeftLegLength", "RightLegLength", length_unit, 0, scale),
        _row(v, "Knee width", "LeftKneeWidth", "RightKneeWidth", length_unit, 0, scale),
        _row(v, "Ankle width", "LeftAnkleWidth", "RightAnkleWidth", length_unit, 0, scale),
        _row(v, "ASIS to greater trochanter", "LeftASIStoGTdist", "RightASIStoGTdist", length_unit, 0, scale),
    ])

    hips = [_vector(v.get("LeftHipCenterPelvis")), _vector(v.get("RightHipCenterPelvis"))]
    inter_hjc = (f"{math.dist(hips[0], hips[1]):.1f}" if hips[0] and hips[1] else "—")
    centres = MeasurementGroup("Calculated joint centres (x, y, z in the parent segment frame)", [
        MeasurementRow("Hip centre in pelvis", _fmt_vector(v.get("LeftHipCenterPelvis")),
                       _fmt_vector(v.get("RightHipCenterPelvis")), "mm"),
        MeasurementRow("Knee centre in thigh", _fmt_vector(v.get("LeftKneeCenterThigh")),
                       _fmt_vector(v.get("RightKneeCenterThigh")), "mm"),
        MeasurementRow("Ankle centre in shank", _fmt_vector(v.get("LeftAnkleCenterShank")),
                       _fmt_vector(v.get("RightAnkleCenterShank")), "mm"),
        MeasurementRow("Distance between hip centres", inter_hjc, "", "mm"),
        MeasurementRow("Tibial torsion", _text(v.get("LeftTibialTorsion")),
                       _text(v.get("RightTibialTorsion")), "deg"),
    ])

    def frame(label: str, left_key: str, right_key: str = "") -> MeasurementRow:
        if right_key:
            return MeasurementRow(label, _fmt_angle(v.get(left_key)), _fmt_angle(v.get(right_key)), "deg")
        return MeasurementRow(label, _fmt_angle(v.get(left_key)), "", "deg")

    frames = MeasurementGroup("Anatomical segment frames (rotation from the marker-based frame)", [
        frame("Trunk", "ETrunkAnatRelTech"),
        frame("Pelvis", "EPelvisAnatRelTech"),
        frame("Thigh", "LeftEThighAnatRelTech", "RightEThighAnatRelTech"),
        frame("Shank, proximal", "LeftEShankProximalAnatRelTech", "RightEShankProximalAnatRelTech"),
        frame("Shank, distal", "LeftEShankDistalAnatRelTech", "RightEShankDistalAnatRelTech"),
        frame("Foot", "LeftEFootAnatRelTech", "RightEFootAnatRelTech"),
        frame("Foot, alternate", "LeftEFootAnat2RelTech", "RightEFootAnat2RelTech"),
        frame("Hindfoot", "LeftEHindfootAnatRelTech", "RightEHindfootAnatRelTech"),
        frame("Forefoot", "LeftEForefootAnatRelTech", "RightEForefootAnatRelTech"),
        frame("Hallux", "LeftEHalluxAnatRelTech", "RightEHalluxAnatRelTech"),
    ])
    frames.rows = [r for r in frames.rows if r.left != "—" or r.right not in ("—", "")]

    groups = [anthro, centres, frames]

    foot_rows = [
        MeasurementRow("2nd/3rd MT head in forefoot", _fmt_vector(v.get("Left23MetatarsalHeadMarkerForefoot")),
                       _fmt_vector(v.get("Right23MetatarsalHeadMarkerForefoot")), "mm"),
        MeasurementRow("1st MTP joint in forefoot", _fmt_vector(v.get("LeftFirstMetatarsoPhalangealJointMarkerForefoot")),
                       _fmt_vector(v.get("RightFirstMetatarsoPhalangealJointMarkerForefoot")), "mm"),
        _row(v, "Hindfoot varus", "LeftHindfootVarus", "RightHindfootVarus", "deg", 0),
        _row(v, "Calcaneal pitch", "LeftCalcanealPitch", "RightCalcanealPitch", "deg", 0),
        _row(v, "Hindfoot progression", "LeftHindfootProgression", "RightHindfootProgression", "deg", 0),
        _row(v, "1st metatarsal pitch", "LeftFirstMetatarsalPitch", "RightFirstMetatarsalPitch", "deg", 0),
    ]
    foot_rows = [r for r in foot_rows if r.left != "—" or r.right != "—"]
    if foot_rows:
        groups.append(MeasurementGroup("Foot model", foot_rows))
    return groups


def load_static_results(session_dir: str | Path, preferred: str | Path = "") -> Optional[StaticResults]:
    path = find_calibrated_static_file(session_dir, preferred)
    if path is None:
        return None
    try:
        values = parse_static_values(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None
    return StaticResults(path, build_groups(values))


def results_as_text(results: StaticResults) -> str:
    """Tab-separated copy of the results, for pasting into notes or a spreadsheet."""
    lines: List[str] = [f"Static calibration results\t{results.source}"]
    for group in results.groups:
        lines += ["", group.title, "Measurement\tLeft\tRight\tUnit"]
        lines += [f"{r.name}\t{r.left}\t{r.right}\t{r.unit}" for r in group.rows]
    return "\n".join(lines)
