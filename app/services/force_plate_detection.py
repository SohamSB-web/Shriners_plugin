# -*- coding: utf-8 -*-
"""
Automatic force-plate side detection.

For every force plate in a dynamic trial's C3D, find the main foot contact,
take the centre of pressure (COP) over mid-contact and compare it with the
left and right foot markers at the same instants. The plate is assigned to
the foot whose markers are clearly closest; ambiguous contacts (both feet
near the COP, or no foot near it) are left unassigned ("0") so the user can
set them in "Adjust Force Plates...".

The result uses the plate ids of the processing pipeline (``FP0``, ``FP1`` ...,
``"0"`` for none), matching ``Py3_Utils.ProcessForceplateData``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np

logger = logging.getLogger(__name__)

# Foot markers of the Shriners model (incl. the multi-segment foot) and the
# conventional gait model; matched case-insensitively, any that exist are used.
FOOT_MARKERS = {
    "Left": ("Left_Posterior_Calcaneus", "Left_Lateral_Calcaneus", "Left_Medial_Calcaneus", "Left_Heel",
             "Left_2nd3rd_MT_Head", "Left_5th_MT_Head", "Left_1st_MT_Head", "Left_Hallux", "Left_Toe",
             "Left_Lateral_Malleolus", "LHEE", "LTOE", "LANK", "L_FCC", "L_FM1", "L_FM2", "L_FM5"),
    "Right": ("Right_Posterior_Calcaneus", "Right_Lateral_Calcaneus", "Right_Medial_Calcaneus", "Right_Heel",
              "Right_2nd3rd_MT_Head", "Right_5th_MT_Head", "Right_1st_MT_Head", "Right_Hallux", "Right_Toe",
              "Right_Lateral_Malleolus", "RHEE", "RTOE", "RANK", "R_FCC", "R_FM1", "R_FM2", "R_FM5"),
}

CONTACT_FORCE_N = 50.0       # vertical force that counts as foot contact
MIN_CONTACT_S = 0.15         # shorter contacts are taps / noise
MAX_FOOT_DISTANCE_MM = 150.0 # COP must lie within this distance of a foot marker
AMBIGUITY_RATIO = 1.8        # the other foot must be at least this much farther away


@dataclass
class PlateContact:
    plate: str
    side: str = ""            # "Left" | "Right" | "" (unassigned)
    distance_mm: Dict[str, float] = field(default_factory=dict)
    contact_s: tuple = ()
    reason: str = ""


@dataclass
class PlateAssignment:
    left_plate: str = "0"
    right_plate: str = "0"
    contacts: List[PlateContact] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return self.left_plate != "0" or self.right_plate != "0"

    def as_config(self) -> dict:
        return {"left_plate": self.left_plate, "right_plate": self.right_plate, "auto_detected": True}

    def summary(self) -> str:
        parts = []
        if self.left_plate != "0":
            parts.append(f"Left={self.left_plate}")
        if self.right_plate != "0":
            parts.append(f"Right={self.right_plate}")
        return ", ".join(parts) if parts else "no clean foot contact"


def _longest_run(mask: np.ndarray) -> Optional[tuple]:
    best, start = None, None
    for i, value in enumerate(np.append(mask, False)):
        if value and start is None:
            start = i
        elif not value and start is not None:
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    return best


def detect_plate_sides(c3d_path: str | Path) -> Optional[PlateAssignment]:
    """Detect which foot struck each force plate. Returns ``None`` if the C3D has no usable plates."""
    path = Path(c3d_path)
    if not path.is_file():
        return None
    try:
        import ezc3d

        reader = ezc3d.c3d(str(path), extract_forceplat_data=True)
    except Exception as error:  # unreadable or no platform data
        logger.warning("Force plate detection: cannot read %s: %s", path, error)
        return None

    platforms = reader["data"].get("platform", [])
    if not platforms:
        return None
    labels = [str(lbl).strip() for lbl in reader["parameters"]["POINT"]["LABELS"]["value"]]
    lookup = {lbl.casefold(): i for i, lbl in enumerate(labels)}
    points = reader["data"]["points"]  # 4 x markers x frames (mm)
    n_frames = points.shape[2]
    point_rate = float(reader["header"]["points"]["frame_rate"])
    analog_rate = float(reader["header"]["analogs"]["frame_rate"]) or point_rate
    feet = {side: [lookup[m.casefold()] for m in names if m.casefold() in lookup]
            for side, names in FOOT_MARKERS.items()}
    if not feet["Left"] or not feet["Right"]:
        logger.info("Force plate detection: no foot markers in %s", path.name)
        return None

    result = PlateAssignment()
    best: Dict[str, PlateContact] = {}
    for index, platform in enumerate(platforms):
        contact = PlateContact(plate=f"FP{index}")
        result.contacts.append(contact)
        fz = np.abs(np.asarray(platform["force"][2], dtype=float))
        run = _longest_run(np.nan_to_num(fz) > CONTACT_FORCE_N)
        if run is None or (run[1] - run[0]) / analog_rate < MIN_CONTACT_S:
            contact.reason = "no foot contact"
            continue
        contact.contact_s = (run[0] / analog_rate, run[1] / analog_rate)
        # Middle half of the contact: away from the noisy COP at strike and push-off.
        length = run[1] - run[0]
        samples = np.arange(run[0] + length // 4, run[1] - length // 4)
        cop = np.asarray(platform["center_of_pressure"], dtype=float)[:2, samples]
        frames = np.clip((samples * point_rate / analog_rate).astype(int), 0, n_frames - 1)
        for side, markers in feet.items():
            xy = points[:2][:, markers][:, :, frames]  # 2 x markers x samples
            dist = np.linalg.norm(xy - cop[:, None, :], axis=0)  # markers x samples
            nearest = np.nanmin(np.where(np.isfinite(dist), dist, np.nan), axis=0) if np.isfinite(dist).any() else None
            contact.distance_mm[side] = float(np.nanmedian(nearest)) if nearest is not None else float("inf")
        near_side = min(contact.distance_mm, key=contact.distance_mm.get)
        other = "Right" if near_side == "Left" else "Left"
        near, far = contact.distance_mm[near_side], contact.distance_mm[other]
        if not np.isfinite(near) or near > MAX_FOOT_DISTANCE_MM:
            contact.reason = "no foot over the centre of pressure"
        elif far < near * AMBIGUITY_RATIO:
            contact.reason = "both feet near the plate"
        else:
            contact.side = near_side
            if near_side not in best or near < best[near_side].distance_mm[near_side]:
                best[near_side] = contact
    if "Left" in best:
        result.left_plate = best["Left"].plate
    if "Right" in best:
        result.right_plate = best["Right"].plate
    return result
