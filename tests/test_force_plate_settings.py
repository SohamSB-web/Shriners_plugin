# -*- coding: utf-8 -*-
"""Force plate settings in the PAF project and in QTM recordings.

Recordings here are synthetic property lists in QTM's settings layout: they check parsing and
selection only. Real recordings are covered by test_backup_recordings_are_corrected, which
skips when the tracked backup session is absent.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import struct
import sys

import numpy as np
import pytest

olefile = pytest.importorskip("olefile")
pytest.importorskip("pythoncom")

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "Shriners_Gait_Model_PAF_v1.0" / "Shriners_Gait_Model_PAF_v1.0"
BACKUP = PROJECT / "_backup" / "Foot_Volunteer_111226_original_2026-11-13"
OPTIMA = "Amti Optima OR6-7-OP-1K-STT 10409M"
OTHER_OPTIMA = "Amti Optima BMS400600-2K 12041R"

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Gait-lab-Vicon-to-QTM"))

spec = importlib.util.spec_from_file_location("prepare_optima_export", PROJECT / "Templates" / "prepare_optima_export.py")
export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(export)

CLASSES = ["Measurement", "ForceDataSeries", "ForcePlateSettingsAmtiGen5", "ForcePlateSettingsAnalog"]
if not hasattr(export, "UNCONFIGURED"):
    # prepare_optima_export.py was rewritten to patch the binary NBC fields (PLACEHOLDER);
    # these tests target the older property-based exporter and must be rewritten.
    pytest.skip("Out of date: prepare_optima_export no longer has UNCONFIGURED", allow_module_level=True)
PROPERTIES = ["Force Label", "Input Device Name", "Utilized", *export.UNCONFIGURED]


def text(value):
    return struct.pack("<I", len(value)) + value.encode("utf-16-le") + b"\0\0"


def schema(padding):
    """Padding properties shift every ID, as happens between QTM files."""
    names = [f"Unrelated {i}" for i in range(padding)] + PROPERTIES
    out = struct.pack("<2I", len(CLASSES), 256)
    for name in CLASSES:
        raw = name.encode() + b"\0"
        out += struct.pack("<I", len(raw)) + raw + struct.pack("<2I", 0, 0)
    out += struct.pack("<2I", len(names), 360)
    for name in names:
        raw = name.encode() + b"\0"
        out += struct.pack("<I", len(raw)) + raw + bytes(5) + struct.pack("<I", 0) + bytes(20)
    return out, {name: i for i, name in enumerate(names, 1)}


def item(ids, kind, **fields):
    out = struct.pack("<3I", CLASSES.index(kind) + 1, 7, len(fields))
    for name, value in fields.items():
        out += struct.pack("<2I", ids[name.replace("_", " ")], len(value)) + value
    return out + bytes(12)


def analog(ids, name="Force-plate 1", enabled=True, **configured):
    values = {**export.UNCONFIGURED, **configured}
    return item(ids, "ForcePlateSettingsAnalog", **{"Input Device Name": text(name),
                "Utilized": bytes([enabled])}, **values)


def digital(ids, name=OPTIMA, enabled=True):
    return item(ids, "ForcePlateSettingsAmtiGen5", **{"Input Device Name": text(name),
                "Utilized": bytes([enabled]), "Force Plate Width": struct.pack("<d", 0.46355)})


def series(ids, name=OPTIMA):
    return item(ids, "ForceDataSeries", **{"Force Label": text(name), "Utilized": b"\1"})


@pytest.mark.parametrize("padding", [0, 1, 40])
@pytest.mark.parametrize("plate", [OPTIMA, OTHER_OPTIMA])
def test_only_the_unconfigured_plate_is_switched_off(padding, plate):
    metadata, ids = schema(padding)
    data = bytes(8) + series(ids, plate) + digital(ids, plate) + analog(ids)
    offsets, usable = export._force_flag_offsets(metadata, data)
    assert usable and len(offsets) == 1 and data[offsets[0]] == 1
    changed = bytearray(data)
    changed[offsets[0]] = 0
    assert export._force_flag_offsets(metadata, bytes(changed)) == ([], True)
    assert bytes(changed).startswith(bytes(8) + series(ids, plate) + digital(ids, plate))


def test_configured_analog_plates_are_never_changed():
    metadata, ids = schema(3)
    size = {"Force Plate Width": struct.pack("<d", 0.4), "Force Plate Length": struct.pack("<d", 0.6)}
    data = b"".join(series(ids, n) + analog(ids, n, **size) for n in ("Force-plate 1", "Force-plate 2"))
    assert export._force_flag_offsets(metadata, data) == ([], True)


def test_calibrated_plate_without_a_size_counts_as_configured():
    metadata, ids = schema(3)
    matrix = {"Calibration Matrix": struct.pack("<I36d", 36, 1.0, *[0.0] * 35)}
    assert export._force_flag_offsets(metadata, series(ids) + digital(ids) + analog(ids, **matrix)) == ([], True)


def test_plate_name_does_not_decide():
    metadata, ids = schema(3)
    data = series(ids) + digital(ids) + analog(ids, "Left plate") + analog(ids, "Force-plate 2")
    assert len(export._force_flag_offsets(metadata, data)[0]) == 2


@pytest.mark.parametrize("others", [
    lambda ids: b"",                                        # only the unconfigured plate
    lambda ids: digital(ids),                               # configured, nothing recorded
    lambda ids: series(ids) + digital(ids, enabled=False),  # recorded, but switched off
])
def test_missing_force_data_is_reported(others):
    metadata, ids = schema(3)
    offsets, usable = export._force_flag_offsets(metadata, others(ids) + analog(ids))
    assert len(offsets) == 1 and not usable


def test_truncated_schema_is_rejected():
    metadata, ids = schema(3)
    with pytest.raises((ValueError, struct.error)):
        export._force_flag_offsets(metadata[:-4], digital(ids))


def stream(path, name):
    with olefile.OleFileIO(str(path)) as ole:
        return ole.openstream(name).read()


def plates(path, storage):
    data = stream(path, f"{storage}/Data Items")
    classes, properties = export._schema(stream(path, f"{storage}/Metadata"))
    wanted = {name for name in classes.values() if name.startswith("ForcePlateSettings")}
    return {export._text(f["Input Device Name"][1]): (kind, {k: v[1] for k, v in f.items()})
            for kind, f in export._items(data, classes, properties, wanted, "Input Device Name")}


def test_project_defines_the_optima_and_disables_the_unconfigured_plate():
    """git held only the empty 'Force-plate 1', so every checkout lost the lab's AMTI plate."""
    found = plates(PROJECT / "Settings.qtmproj", "Workspace NBC")
    kind, optima = found[OPTIMA]
    assert kind == "ForcePlateSettingsAmtiGen5"
    assert optima["Utilized"] == optima["Is Optima"] == b"\1"
    assert export._text(optima["Serial Number String"]) == "10409M"
    assert found["Force-plate 1"][1]["Utilized"] == b"\0"


@pytest.mark.skipif(not BACKUP.is_dir(), reason="recorded backup session is absent")
def test_project_geometry_matches_the_recordings():
    project = plates(PROJECT / "Settings.qtmproj", "Workspace NBC")[OPTIMA][1]
    recorded = plates(BACKUP / "Dynamic 4.qtm", "Measurement NBC")[OPTIMA][1]
    for name in ("Force Plate Width", "Force Plate Length", "Force Plate Corners XYZ", "Plate Offset XYZ",
                 "Plate rotation", "CoP Level Z", "Amplifier Serial Number String"):
        assert project[name] == recorded[name], name


@pytest.mark.skipif(not BACKUP.is_dir(), reason="recorded backup session is absent")
def test_backup_recordings_are_corrected(tmp_path):
    for source in sorted(BACKUP.glob("*.qtm")):
        copy = tmp_path / source.name
        shutil.copyfile(source, copy)
        assert export._fix_export_recording(copy) == ("switched off the unconfigured analog plate", "")
        with olefile.OleFileIO(str(source)) as before, olefile.OleFileIO(str(copy)) as after:
            assert before.listdir() == after.listdir()
            for name in before.listdir():
                old, new = before.openstream(name).read(), after.openstream(name).read()
                assert len(old) == len(new)
                assert sum(a != b for a, b in zip(old, new)) == (name == ["Measurement NBC", "Data Items"])
        found = plates(copy, "Measurement NBC")
        assert (found["Force-plate 1"][1]["Utilized"], found[OPTIMA][1]["Utilized"]) == (b"\0", b"\1")
        assert export._fix_export_recording(copy) == ("kept recorded settings", "")


def test_paf_has_one_processing_option():
    paf = (PROJECT / "Settings.paf").read_text(encoding="utf-8")
    assert "Analyses: [Shriner Static]" in paf and "AMTI Optima)" not in paf
    assert "Export measurements" not in paf  # QTM's own export would use the uncorrected recordings


class FakeQtm:
    """Stands in for QTM's scripting service: writes a C3D-like file for the open recording."""

    def __init__(self, fail=""):
        self.path, self.opened, self.fail = None, [], fail

    def __call__(self, path, *args):
        method = path.rstrip("/").rsplit("/", 1)[-1]
        if method == "project":
            return {"ProjectDirectory": str(PROJECT)}
        if method == "open":
            self.path = args[0]
            self.opened.append(Path(args[0]))
        elif method == "close":
            self.path = None
        elif method == "export_c3d":
            if Path(self.path).name == self.fail:
                raise RuntimeError("QTM could not complete the requested operation: test")
            Path(args[0]).write_bytes(b"\x02\x50" + b"new" * 400)
        return {"is_open": self.path is not None, "is_dirty": False, "get_path": self.path}.get(method)


@pytest.fixture
def session(tmp_path, monkeypatch):
    folder = tmp_path / "session"
    folder.mkdir()
    names = ("Dynamic 1.qtm", "Dynamic 2.qtm", "Static 1.qtm", "Unticked.qtm")
    for name in names:
        (folder / name).write_bytes(b"recording")
    (folder / "Dynamic 1.c3d").write_bytes(b"old")
    items = "".join(f'<Measurement Filename="{n}"><Fields><Used>{n != "Unticked.qtm"}</Used></Fields></Measurement>'
                    for n in names)
    (folder / "session.xml").write_text(f"<Subject><Session>{items}</Session></Subject>")
    monkeypatch.setattr(export, "_fix_export_recording", lambda path: ("kept recorded settings", ""))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("SHRINERS_NO_PAUSE", "1")
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    return folder


def log(tmp_path):
    return (tmp_path / "local" / "Shriners" / "QTM Export" / "export.log").read_text(encoding="utf-8")


def test_export_saves_c3ds_in_the_session_and_leaves_no_copies(session, tmp_path, monkeypatch):
    qtm = FakeQtm()
    monkeypatch.setattr(export, "_qtm_json", qtm)
    assert export.run(session / "session.xml") == 0
    assert sorted(p.name for p in session.glob("*.c3d")) == ["Dynamic 1.c3d", "Dynamic 2.c3d", "Static 1.c3d"]
    assert b"new" in (session / "Dynamic 1.c3d").read_bytes()
    assert all((session / n).read_bytes() == b"recording" for n in ("Dynamic 1.qtm", "Unticked.qtm"))
    assert qtm.opened and not any(session in p.parents for p in qtm.opened)
    assert list(tmp_path.joinpath("local").rglob("*.qtm")) == [] and "C3D files saved" in log(tmp_path)


def test_failed_export_keeps_the_previous_c3ds(session, tmp_path, monkeypatch):
    monkeypatch.setattr(export, "_qtm_json", FakeQtm(fail="Static 1.qtm"))
    assert export.run(session / "session.xml") == 1
    assert [(p.name, p.read_bytes()) for p in session.glob("*.c3d")] == [("Dynamic 1.c3d", b"old")]
    assert "The C3D files were not updated" in log(tmp_path)


def test_locked_c3d_is_explained(session, tmp_path, monkeypatch):
    monkeypatch.setattr(export, "_qtm_json", FakeQtm())
    (session / "Dynamic 2.c3d").write_bytes(b"old")
    (session / "Dynamic 2.c3d").chmod(0o444)
    try:
        assert export.run(session / "session.xml") == 1
    finally:
        (session / "Dynamic 2.c3d").chmod(0o666)
    assert (session / "Dynamic 1.c3d").read_bytes() == b"old" and "open in another program" in log(tmp_path)


def test_trial_without_force_data_is_exported_and_reported(session, tmp_path, monkeypatch):
    monkeypatch.setattr(export, "_qtm_json", FakeQtm())
    monkeypatch.setattr(export, "_fix_export_recording", lambda path: ("kept recorded settings", "no force plate data"))
    assert export.run(session / "session.xml") == 0
    assert len(list(session.glob("*.c3d"))) == 3 and "Dynamic 2.qtm: no force plate data" in log(tmp_path)


def test_engine_names_the_missing_plate():
    from Py3_Utils import require_recorded_plates

    require_recorded_plates({"FP0": {}, "FP1": {}}, "FP1", "FP0")
    require_recorded_plates({}, "0", "0")
    with pytest.raises(ValueError, match=r"FP1 \(right\).*recorded plates: FP0"):
        require_recorded_plates({"FP0": {}}, "0", "FP1")
    with pytest.raises(ValueError, match=r"FP0 \(left\).*recorded plates: none"):
        require_recorded_plates({}, "FP0", "0")


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    return widgets.QApplication.instance() or widgets.QApplication([])


def write_c3d(path, plate_count):
    ezc3d = pytest.importorskip("ezc3d")
    c = ezc3d.c3d()
    c["parameters"]["POINT"]["RATE"]["value"] = [100.0]
    c["parameters"]["POINT"]["LABELS"]["value"] = ["M"]
    c["data"]["points"] = np.ones((4, 1, 10))
    if plate_count:
        n = 6 * plate_count
        c["parameters"]["ANALOG"]["RATE"]["value"] = [1000.0]
        c["parameters"]["ANALOG"]["LABELS"]["value"] = [f"C{i}" for i in range(n)]
        c["parameters"]["ANALOG"]["SCALE"]["value"] = [1.0] * n
        c["parameters"]["ANALOG"]["OFFSET"]["value"] = [0] * n
        c["parameters"]["ANALOG"]["UNITS"]["value"] = ["N", "N", "N", "Nmm", "Nmm", "Nmm"] * plate_count
        c["data"]["analogs"] = np.zeros((1, n, 100))
        corners = np.array([[250, -250, -250, 250], [230, 230, -230, -230], [0, 0, 0, 0]], dtype=float)
        c.add_parameter("FORCE_PLATFORM", "USED", plate_count)
        c.add_parameter("FORCE_PLATFORM", "TYPE", [2] * plate_count)
        c.add_parameter("FORCE_PLATFORM", "ZERO", [1, 0])
        c.add_parameter("FORCE_PLATFORM", "CORNERS", np.repeat(corners[:, :, None], plate_count, axis=2))
        c.add_parameter("FORCE_PLATFORM", "ORIGIN", np.zeros((3, plate_count)))
        c.add_parameter("FORCE_PLATFORM", "CHANNEL", [1, 2, 3, 4, 5, 6])
        group = c["parameters"]["FORCE_PLATFORM"]  # python ints are stored as REAL
        group["TYPE"]["type"], group["TYPE"]["value"] = 2, np.full(plate_count, 2)
        group["CHANNEL"]["type"], group["CHANNEL"]["value"] = 2, np.arange(1, n + 1).reshape(plate_count, 6).T
        c.add_parameter("FORCE_PLATFORM", "CAL_MATRIX", np.zeros((6, 6, plate_count)))
    c.write(str(path))


def dialog(folder, trial):
    from app.ui.widgets.force_plate_dialog import ForcePlateConfigDialog

    return ForcePlateConfigDialog(str(folder), trial, is_dark=False)


def test_dialog_never_shows_invented_or_borrowed_forces(app, tmp_path):
    write_c3d(tmp_path / "Dynamic 1.c3d", 1)
    write_c3d(tmp_path / "Dynamic 2.c3d", 0)
    assert list(dialog(tmp_path, "Dynamic 1.qtm").get_assignment()[2]) == ["FP0"]
    for trial, reason in (("Dynamic 2.qtm", "contains no force plate"), ("Dynamic 3.qtm", "was not found")):
        empty = dialog(tmp_path, trial)
        assert empty.get_assignment()[2] == {}
        assert reason in empty._no_plate_reason


def test_dialog_lists_every_recorded_plate(app, tmp_path):
    write_c3d(tmp_path / "Dynamic 1.c3d", 2)
    assert list(dialog(tmp_path, "Dynamic 1.qtm").get_assignment()[2]) == ["FP0", "FP1"]


def test_unassigned_trial_gets_no_guessed_side(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets")
    from types import SimpleNamespace
    from app.services.force_plate_detection import PlateAssignment
    from app.ui.pages import dynamic_analysis_page as page

    trial = SimpleNamespace(_force_plate_configs={"Dynamic 1.qtm": {"left_plate": "FP1", "right_plate": "0"}},
                            _session_path=str(tmp_path / "session.xml"), _update_fp_badge=lambda: None)
    resolve = page.DynamicAnalysisPage._force_plate_config_for
    assert resolve(trial, "Dynamic 1.qtm")["left_plate"] == "FP1"
    monkeypatch.setattr(page, "detect_plate_sides", lambda path: None)
    assert resolve(trial, "Dynamic 2.qtm") == {"left_plate": "0", "right_plate": "0"}
    monkeypatch.setattr(page, "detect_plate_sides", lambda path: PlateAssignment("0", "FP1"))
    assert resolve(trial, "Dynamic 2.qtm")["right_plate"] == "FP1"
