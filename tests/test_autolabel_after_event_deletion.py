"""Regression: Auto-Label must re-detect gait events after they were deleted.

Root cause (fixed): ``auto_event_trigger.process_trial`` returned before any
detection when the saved revision was an intentional deletion, and it searched
only the frame span of the events that were still saved. Synthetic trials and
a stubbed QTM transport only; no live QTM or clinical recording is touched.
"""
import os
import sys
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
GAIT = ROOT / "Gait-lab-Vicon-to-QTM"
# Same lookup order as the trigger itself: its own folder (gait gapi) first.
for path in (str(ROOT / "QTM-GRPC"), str(ROOT), str(GAIT)):
    if path in sys.path:
        sys.path.remove(path)
    sys.path.insert(0, path)

ezc3d = pytest.importorskip("ezc3d")

RATE = 100.0
N_FRAMES = 700
STRIDE_S = 1.10
MARKERS = ["Sacrum", "Left_Heel", "Right_Heel", "Left_Toe", "Right_Toe"]


def _walking_points(walking=True):
    """Sacrum moving in +X with heels/toes oscillating about it (Zeni-detectable)."""
    t = np.arange(N_FRAMES) / RATE
    w = 2 * np.pi / STRIDE_S
    sac_x = 1200.0 * t if walking else np.zeros(N_FRAMES)
    amp = 1.0 if walking else 0.0
    pts = np.ones((4, len(MARKERS), N_FRAMES))
    ph = 2 * np.pi * 0.45
    rows = [
        (sac_x, 0.0, np.full(N_FRAMES, 950.0)),
        (sac_x + amp * 350 * np.sin(w * t), 90.0, 60 + amp * 55 * (1 - np.cos(w * t))),
        (sac_x + amp * 350 * np.sin(w * t + np.pi), -90.0, 60 + amp * 55 * (1 - np.cos(w * t + np.pi))),
        (sac_x + amp * 300 * np.sin(w * t - ph), 100.0, 30 + amp * 45 * (1 - np.cos(w * t - ph))),
        (sac_x + amp * 300 * np.sin(w * t + np.pi - ph), -100.0, 30 + amp * 45 * (1 - np.cos(w * t + np.pi - ph))),
    ]
    for i, (x, y, z) in enumerate(rows):
        pts[0, i, :], pts[1, i, :], pts[2, i, :] = x, y, z
    return pts


def _write_session(folder, trials):
    for name, walking in trials.items():
        record = ezc3d.c3d()
        record["parameters"]["POINT"]["RATE"]["value"] = [RATE]
        record["parameters"]["POINT"]["LABELS"]["value"] = list(MARKERS)
        record["parameters"]["POINT"]["UNITS"]["value"] = ["mm"]
        record["data"]["points"] = _walking_points(walking)
        record.write(str(folder / f"{name}.c3d"))
        (folder / f"{name}.qtm").write_bytes(b"native recording placeholder")
    rows = "\n".join(f'  <Measurement Filename="{n}.qtm" Type="Dynamic"/>' for n in trials)
    (folder / "session.xml").write_text(f'<?xml version="1.0" encoding="utf-8"?>\n<Session>\n{rows}\n</Session>\n')


@pytest.fixture
def session(tmp_path, monkeypatch):
    from app.services import event_sync_service

    def no_qtm(*args, **kwargs):
        raise OSError("QTM is not available in tests")

    # A real QTM may be listening locally; tests must never talk to it.
    monkeypatch.setattr(event_sync_service, "event_rpc", no_qtm)
    monkeypatch.setattr(event_sync_service, "event_rpc_raw", no_qtm)
    folder = tmp_path / "Patient" / "Session"
    folder.mkdir(parents=True)
    _write_session(folder, {"Walk 1": True, "Walk 2": True, "Standing": False})
    return folder


@pytest.fixture
def trigger():
    import auto_event_trigger
    return auto_event_trigger


def _events(folder, trial):
    from app.services.event_service import load_trial_events
    info = load_trial_events(folder, trial)
    return info, [(e["label"], e["frame"]) for e in info["events"]] if info else None


def _remove_all(folder, trial):
    from app.services.event_service import load_trial_events, save_trial_events
    meta = dict(load_trial_events(folder, trial)["meta"])
    return save_trial_events(folder, trial, [], meta, expected_revision=meta["event_revision"])


def test_remove_all_then_autolabel_regenerates_same_events(session, trigger):
    trial = "Walk 1.qtm"
    trigger.process_trial(str(session / trial))
    first, detected = _events(session, trial)
    assert detected, "synthetic walking trial must yield events"
    assert {label for label, _ in detected} == {"RSTRIKE", "ROFF", "LSTRIKE", "LOFF"}

    deleted = _remove_all(session, trial)
    assert deleted["total_events"] == 0 and deleted["meta"]["intentional_deletion"]

    # Bulk run (no replace flag) — this used to return before detection.
    trigger.process_trial(str(session / trial))
    again, redetected = _events(session, trial)
    assert redetected == detected
    assert again["meta"]["provenance"] == "auto_label"
    assert not again["meta"]["intentional_deletion"]
    assert again["meta"]["event_revision"] == deleted["meta"]["event_revision"] + 1
    assert len(redetected) == len(set(redetected))
    for event in again["events"]:
        assert event["side"] == event["label"][0]
        assert event["time"] == pytest.approx((event["frame"] - 1) / RATE)


def test_partial_deletion_is_kept_by_bulk_run_and_replaced_by_explicit_rerun(session, trigger):
    from app.services.event_service import save_trial_events
    trial = "Walk 1.qtm"
    trigger.process_trial(str(session / trial))
    info, detected = _events(session, trial)
    assert len(detected) > 2
    meta = dict(info["meta"])
    # Keep only the two earliest events: the extractor would narrow the search
    # range to their span, hiding the deleted later events from the detector.
    kept = save_trial_events(session, trial, info["events"][:2], meta, expected_revision=meta["event_revision"])

    assert trigger.process_trial(str(session / trial)) is True
    assert _events(session, trial)[1] == detected[:2]
    assert _events(session, trial)[0]["meta"]["event_revision"] == kept["meta"]["event_revision"]

    assert trigger.process_trial(str(session / trial), replace_existing=True) is True
    assert _events(session, trial)[1] == detected


def test_repeated_runs_do_not_duplicate_or_churn(session, trigger):
    trial = "Walk 2.qtm"
    trigger.process_trial(str(session / trial))
    info, detected = _events(session, trial)
    for _ in range(2):
        trigger.process_trial(str(session / trial))
    assert _events(session, trial)[0]["meta"]["event_revision"] == info["meta"]["event_revision"]
    for _ in range(2):
        trigger.process_trial(str(session / trial), replace_existing=True)
        assert _events(session, trial)[1] == detected
    for _ in range(2):
        _remove_all(session, trial)
        trigger.process_trial(str(session / trial))
        assert _events(session, trial)[1] == detected


def test_trials_stay_isolated(session, trigger):
    trigger.process_trial(str(session / "Walk 1.qtm"))
    trigger.process_trial(str(session / "Walk 2.qtm"))
    before = _events(session, "Walk 2.qtm")[1]
    _remove_all(session, "Walk 1.qtm")
    trigger.process_trial(str(session / "Walk 1.qtm"))
    assert _events(session, "Walk 2.qtm")[1] == before


def test_no_detectable_gait_keeps_deletion_and_reports(session, trigger, capsys):
    from app.services.event_service import save_trial_events
    trial = "Standing.qtm"
    save_trial_events(session, trial, [{"frame": 120, "label": "RSTRIKE"}], {"frame_rate": RATE})
    deleted = _remove_all(session, trial)
    assert trigger.process_trial(str(session / trial)) is True
    info, events = _events(session, trial)
    assert events == []
    assert info["meta"]["event_revision"] == deleted["meta"]["event_revision"]
    assert info["meta"]["intentional_deletion"]
    assert "no gait events detected" in capsys.readouterr().out


def test_failed_rerun_keeps_previous_events_and_reports(session, trigger, monkeypatch, capsys):
    from app.services.event_service import save_trial_events
    save_trial_events(session, "Standing.qtm", [{"frame": 120, "label": "RSTRIKE"}], {"frame_rate": RATE})
    assert trigger.process_trial(str(session / "Standing.qtm"), replace_existing=True) is False
    assert _events(session, "Standing.qtm")[1] == [("RSTRIKE", 120)]
    assert "FAILED: no gait events found" in capsys.readouterr().out
    trigger.process_trial(str(session / "Walk 1.qtm"))
    before = _events(session, "Walk 1.qtm")[1]
    monkeypatch.setattr(trigger.gait, "detect_bilateral_gait_events", lambda *a, **k: 1 / 0)
    assert trigger.process_trial(str(session / "Walk 1.qtm"), replace_existing=True) is False
    assert _events(session, "Walk 1.qtm")[1] == before
    assert "FAILED: auto detection error" in capsys.readouterr().out


def test_detection_is_local_and_leaves_qtm_to_an_explicit_push(session, trigger, monkeypatch):
    from app.services import event_sync_service
    from app.services.event_store import EventStore
    calls = []
    monkeypatch.setattr(event_sync_service, "event_rpc", lambda *a, **k: calls.append(a))
    for replace in (False, True):
        trigger.process_trial(str(session / "Walk 1.qtm"), replace_existing=replace)
    record = EventStore(session).read("Walk 1.qtm")
    assert calls == [] and record["revision"] == 2
    assert record["job"] is None and record["sync_status"] == "Events Saved"


def test_unreadable_inputs_fail_with_message(session, trigger, capsys):
    (session / "Walk 1.c3d").unlink()
    assert trigger.process_trial(str(session / "Walk 1.qtm")) is False
    assert "FAILED" in capsys.readouterr().out
    assert trigger.process_trial(str(session / "Unknown.qtm")) is False


def test_cli_flag_and_exit_code(session, monkeypatch, trigger):
    calls = []
    monkeypatch.setattr(trigger, "process_trial", lambda path, replace_existing=False: calls.append(replace_existing) or False)
    monkeypatch.setattr(sys, "argv", ["auto_event_trigger.py", "-s", str(session / "session.xml"),
                                      "-f", "Walk 1.qtm", "-t", "BF", "--replace-existing"])
    with pytest.raises(SystemExit) as exit_info:
        trigger.main()
    assert exit_info.value.code == 1 and calls == [True]


def test_page_replaces_events_only_after_confirmation(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.ui.pages.dynamic_analysis_page import DynamicAnalysisPage
    from app.services.event_service import save_trial_events, load_trial_events
    app = QApplication.instance() or QApplication([])
    xml = tmp_path / "session.xml"
    xml.write_text("<Session/>")
    for name in ("Dynamic 1.qtm", "Dynamic 2.qtm"):
        (tmp_path / name).touch()
    save_trial_events(tmp_path, "Dynamic 1.qtm", [{"frame": 100, "label": "RSTRIKE"}], {"frame_rate": 100})
    monkeypatch.setattr(DynamicAnalysisPage, "_schedule", lambda *args: None)
    monkeypatch.setattr("app.ui.pages.dynamic_analysis_page.get_session_dynamic_trials",
                        lambda _: [{"filename": n, "stem": Path(n).stem} for n in ("Dynamic 1.qtm", "Dynamic 2.qtm")])
    page = DynamicAnalysisPage()
    page.load_session(str(xml))
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(2000)
    app.processEvents()
    calls = []
    monkeypatch.setattr(page._service, "run_auto_event_labeling",
                        lambda xml_path, name, condition="BF", replace_existing=False: calls.append((name, replace_existing)))
    try:
        page._trial_rows["Dynamic 1.qtm"].set_events_info(load_trial_events(tmp_path, "Dynamic 1.qtm"))
        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.No)
        page._on_single_trial_auto_label("Dynamic 1.qtm")
        assert calls == []  # declined: saved events are not replaced
        def finish():  # the stubbed jobs never report back
            page._running_status.clear()
            page._processing_queue.clear()
            page._proc_panel.hide()

        monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
        page._on_single_trial_auto_label("Dynamic 1.qtm")
        monkeypatch.setattr(QMessageBox, "information", lambda *a: calls.append("wait"))
        page._on_single_trial_auto_label("Dynamic 1.qtm")  # refused while the first job runs
        assert calls == [("Dynamic 1.qtm", True), "wait"]
        finish()
        monkeypatch.setattr(QMessageBox, "question", lambda *a: pytest.fail("nothing to replace"))
        page._on_single_trial_auto_label("Dynamic 2.qtm")  # no events: no confirmation needed
        finish()
        calls.clear()
        page._select_all_trials()
        for answer, expected in ((QMessageBox.Cancel, []), (QMessageBox.No, [("Dynamic 2.qtm", False)]),
                                 (QMessageBox.Yes, [("Dynamic 1.qtm", True), ("Dynamic 2.qtm", False)])):
            monkeypatch.setattr(QMessageBox, "question", lambda *a: answer)
            page._on_auto_label_clicked()
            while page._processing_queue:
                page._process_next_in_queue()
            assert calls == expected
            calls.clear()
            finish()
    finally:
        page._processing_queue.clear()
        page.clear_session()
        page.deleteLater()
        app.processEvents()
