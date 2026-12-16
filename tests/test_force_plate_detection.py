# -*- coding: utf-8 -*-
"""Force-plate side detection on synthetic C3D trials (no patient data needed)."""

import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

ezc3d = pytest.importorskip("ezc3d")

from app.services.force_plate_detection import detect_plate_sides  # noqa: E402

POINT_RATE, ANALOG_RATE, FRAMES = 100.0, 1000.0, 200
PLATE_CENTRE = np.array([250.0, 230.0, 0.0])


def _write_trial(path, left_xy, right_xy, contact=(50, 120), fz=600.0):
    """One AMTI-type (TYPE 2) plate; zero moments put the COP at the plate centre."""
    c = ezc3d.c3d()
    labels = ["Left_Posterior_Calcaneus", "Left_2nd3rd_MT_Head", "Right_Posterior_Calcaneus", "Right_2nd3rd_MT_Head"]
    pts = np.zeros((4, len(labels), FRAMES))
    pts[3] = 1.0
    for i, (x, y) in enumerate([left_xy, (left_xy[0] + 150, left_xy[1]), right_xy, (right_xy[0] + 150, right_xy[1])]):
        pts[0, i, :], pts[1, i, :] = x, y
    c["parameters"]["POINT"]["RATE"]["value"] = [POINT_RATE]
    c["parameters"]["POINT"]["LABELS"]["value"] = labels
    c["data"]["points"] = pts

    n = int(FRAMES * ANALOG_RATE / POINT_RATE)
    analogs = np.zeros((1, 6, n))
    a, b = (int(v * ANALOG_RATE / POINT_RATE) for v in contact)
    analogs[0, 2, a:b] = fz
    c["parameters"]["ANALOG"]["RATE"]["value"] = [ANALOG_RATE]
    c["parameters"]["ANALOG"]["LABELS"]["value"] = ["Fx", "Fy", "Fz", "Mx", "My", "Mz"]
    c["parameters"]["ANALOG"]["SCALE"]["value"] = [1.0] * 6
    c["parameters"]["ANALOG"]["OFFSET"]["value"] = [0] * 6
    c["parameters"]["ANALOG"]["UNITS"]["value"] = ["N", "N", "N", "Nmm", "Nmm", "Nmm"]
    c["data"]["analogs"] = analogs

    half = np.array([[250, -250, -250, 250], [230, 230, -230, -230], [0, 0, 0, 0]], dtype=float)
    corners = (half + PLATE_CENTRE[:, None])[:, :, None]
    c.add_parameter("FORCE_PLATFORM", "USED", 1)
    c.add_parameter("FORCE_PLATFORM", "TYPE", 2)
    c.add_parameter("FORCE_PLATFORM", "ZERO", [1, 0])
    c.add_parameter("FORCE_PLATFORM", "CORNERS", corners)
    c.add_parameter("FORCE_PLATFORM", "ORIGIN", np.zeros((3, 1)))
    c.add_parameter("FORCE_PLATFORM", "CHANNEL", [1, 2, 3, 4, 5, 6])
    channel = c["parameters"]["FORCE_PLATFORM"]["CHANNEL"]  # python ints are stored as REAL
    channel["type"], channel["value"] = 2, np.arange(1, 7).reshape(6, 1)
    c.add_parameter("FORCE_PLATFORM", "CAL_MATRIX", np.zeros((6, 6, 1)))
    c.write(str(path))


def _cop_x(path):
    reader = ezc3d.c3d(str(path), extract_forceplat_data=True)
    cop = np.asarray(reader["data"]["platform"][0]["center_of_pressure"])
    fz = np.abs(np.asarray(reader["data"]["platform"][0]["force"][2]))
    return cop[:2, fz > 50].mean(axis=1)


@pytest.fixture
def trial(tmp_path):
    def make(foot_on_plate):
        path = tmp_path / f"{foot_on_plate}.c3d"
        # Write once to learn where this ezc3d version puts the COP, then place the foot there.
        _write_trial(path, (0, 0), (2000, 2000))
        cop = _cop_x(path)
        heel = (cop[0] - 50, cop[1])
        away = (cop[0] - 50, cop[1] + 300)  # other foot ~30 cm to the side
        left, right = (heel, away) if foot_on_plate == "Left" else (away, heel)
        _write_trial(path, left, right)
        return path
    return make


def test_left_foot_on_plate(trial):
    result = detect_plate_sides(trial("Left"))
    assert result is not None and result.found
    assert (result.left_plate, result.right_plate) == ("FP0", "0")
    assert result.as_config()["auto_detected"] is True


def test_right_foot_on_plate(trial):
    result = detect_plate_sides(trial("Right"))
    assert (result.left_plate, result.right_plate) == ("0", "FP0")


def test_both_feet_near_plate_is_left_unassigned(tmp_path):
    path = tmp_path / "ambiguous.c3d"
    _write_trial(path, (0, 0), (2000, 2000))
    cop = _cop_x(path)
    _write_trial(path, (cop[0] - 50, cop[1] - 40), (cop[0] - 50, cop[1] + 40))
    result = detect_plate_sides(path)
    assert not result.found
    assert result.contacts[0].reason == "both feet near the plate"


def test_no_contact_and_missing_file(tmp_path):
    path = tmp_path / "static.c3d"
    _write_trial(path, (0, 0), (300, 0), fz=0.0)
    result = detect_plate_sides(path)
    assert not result.found and result.contacts[0].reason == "no foot contact"
    assert detect_plate_sides(tmp_path / "missing.c3d") is None
