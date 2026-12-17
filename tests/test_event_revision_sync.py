"""Disposable sessions and mocked QTM only; no live clinical recordings are opened."""
import copy
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from app.services import event_service as svc
from app.services import event_sync_service as sync
from app.services.event_store import EventStore, EventRevisionConflict, measurement_path
from app.services.frame_coordinates import frame_to_time, FRAME_CONVENTION
from app.services.qtm_event_protocol import guarded_event_command, event_signature


def events(frame=431):
    return [{"frame": frame, "label": "RSTRIKE", "side": "R", "type": "STRIKE", "custom": {"keep": True}},
            {"frame": frame + 37, "label": "ROFF", "side": "R", "type": "OFF"}]


@pytest.fixture
def remote(tmp_path, monkeypatch):
    session = tmp_path / "PatientA" / "Session"
    session.mkdir(parents=True)
    for name in ("Dynamic 1.qtm", "Dynamic 5.qtm", "Dynamic 10.qtm", "Dynamic 20.qtm"):
        (session / name).write_bytes(b"untouched native recording")
    timelines = {measurement_path(session, name): [] for name in ("Dynamic 5.qtm", "Dynamic 20.qtm")}
    state = SimpleNamespace(session=session, timelines=timelines, active=measurement_path(session, "Dynamic 20.qtm"),
                            calls=[], inserts=0, fail=False, persist=False, crash=False)

    class EventAPI:
        def get_events(self):
            return copy.deepcopy(state.timelines[state.active])

        def add_event(self, event):
            state.inserts += 1
            state.timelines[state.active].append({**event, "id": state.inserts + 1000})

        def delete_event(self, ident):
            state.timelines[state.active] = [e for e in state.timelines[state.active] if e["id"] != ident]

    qtm = SimpleNamespace(file=SimpleNamespace(get_path=lambda: state.active))
    timeline = SimpleNamespace(get_frequency=lambda: 120.0, get_measured_range=lambda: {"start": 300, "end": 999},
                               get_frame_count=lambda: 700)

    def rpc(command, args=None, port=50052):
        state.calls.append(command)
        if state.fail and command == "ApplyEventRevision":
            raise OSError("simulated QTM disconnect")
        result = guarded_event_command(qtm, EventAPI(), timeline, command, args or {})
        result["persistent"] = state.persist
        if state.crash and command == "ApplyEventRevision":
            raise KeyboardInterrupt("crash after QTM application, before SQLite commit")
        return result

    state.rpc = rpc
    monkeypatch.setattr(sync, "event_rpc", rpc)
    return state


def detect(state, frame=431):
    return svc.save_trial_events(state.session, "Dynamic 5.qtm", events(frame),
                                 {"frame_rate": 120, "recording_start_frame": 301, "frame_convention": FRAME_CONVENTION},
                                 provenance="auto_label")


FIVE, TWENTY = "Dynamic 5.qtm", "Dynamic 20.qtm"


def open_in_qtm(state, name=FIVE, timeline=None):
    state.active = measurement_path(state.session, name)
    if timeline is not None:
        state.timelines[state.active] = timeline


def qtm_events(*items):
    return [{"id": i, "label": label, "time": frame_to_time(frame, 120)} for i, (label, frame) in enumerate(items)]


def test_push_targets_only_the_matching_trial_and_never_duplicates(remote):
    other = qtm_events(("LOFF", 241))
    open_in_qtm(remote, TWENTY, copy.deepcopy(other))
    info = detect(remote)
    assert info["total_events"] == 2 and info["events"][0]["relative_frame"] == 130
    ok, message = sync.push_saved_events(remote.session, FIVE)
    assert not ok and "dynamic 20.qtm" in message and remote.inserts == 0
    open_in_qtm(remote)
    for _ in range(3):
        assert sync.push_saved_events(remote.session, FIVE)[0]
    assert remote.calls.count("ApplyEventRevision") == 1 and remote.inserts == 2
    assert remote.timelines[measurement_path(remote.session, TWENTY)] == other
    saved = svc.load_trial_events(remote.session, FIVE)
    assert saved["meta"]["event_sync_status"] == "Save in QTM Required"
    assert saved["events"][0]["custom"] == {"keep": True}
    assert all(p.read_bytes() == b"untouched native recording" for p in remote.session.glob("*.qtm"))


def test_sync_imports_additions_and_deletions_without_writing_to_qtm(remote):
    detect(remote)
    trials = [FIVE, TWENTY]
    open_in_qtm(remote, timeline=qtm_events(("RSTRIKE", 431)))
    result = sync.sync_qtm_events_to_session(remote.session, trials)
    assert (result.status, result.trial, result.previous_count, result.info["total_events"]) == ("updated", FIVE, 2, 1)
    assert result.info["meta"]["provenance"] == "qtm_sync"
    assert EventStore(remote.session).read(FIVE)["job"] is None
    projected = json.loads((remote.session / "Events/auto_event_Dynamic 5_results.json").read_text())
    assert len(projected["events"]) == 1
    remote.timelines[remote.active] = qtm_events(("RSTRIKE", 431), ("LOFF", 440), ("ROFF", 470))
    assert sync.sync_qtm_events_to_session(remote.session, trials).info["total_events"] == 3
    again = sync.sync_qtm_events_to_session(remote.session, trials)
    assert again.status == "unchanged" and again.info["meta"]["event_revision"] == 3
    assert set(remote.calls) == {"GetEventSnapshot"} and remote.inserts == 0
    assert svc.load_trial_events(remote.session, TWENTY) is None


def test_sync_imports_into_an_unlabeled_trial(remote):
    open_in_qtm(remote, timeline=[])
    assert sync.sync_qtm_events_to_session(remote.session, [FIVE]).status == "unchanged"
    assert svc.load_trial_events(remote.session, FIVE) is None
    remote.timelines[remote.active] = qtm_events(("RSTRIKE", 431))
    result = sync.sync_qtm_events_to_session(remote.session, [FIVE])
    assert result.status == "updated" and result.info["events"][0]["relative_frame"] == 130


@pytest.mark.parametrize("confirmed", [False, True])
def test_empty_qtm_timeline_removes_events_only_when_confirmed(remote, confirmed):
    detect(remote)
    open_in_qtm(remote, timeline=[])
    asked = []
    result = sync.sync_qtm_events_to_session(remote.session, [FIVE],
                                             confirm_empty=lambda *a: asked.append(a) or confirmed)
    assert asked == [(FIVE, 2)]
    saved = svc.load_trial_events(remote.session, FIVE)
    assert result.status == ("updated" if confirmed else "kept")
    assert saved["total_events"] == (0 if confirmed else 2)
    assert saved["meta"]["intentional_deletion"] is confirmed


def test_sync_failures_keep_local_events_and_explain(remote, tmp_path, monkeypatch):
    detect(remote)
    before = EventStore(remote.session).read(FIVE)
    other = tmp_path / "PatientB" / "Session"
    other.mkdir(parents=True)
    for active, expected in ((measurement_path(remote.session, TWENTY), "dynamic 20.qtm"),
                             (measurement_path(other, FIVE), "session 'session'"),
                             ("", "No measurement is open")):
        remote.active = active
        remote.timelines.setdefault(active, [])
        result = sync.sync_qtm_events_to_session(remote.session, [FIVE])
        assert result.status == "unavailable" and expected in result.message

    class Unreachable(Exception):
        def code(self):
            return SimpleNamespace(name="UNAVAILABLE")

    with monkeypatch.context() as patch:
        patch.setattr(sync, "event_rpc", lambda *a, **k: (_ for _ in ()).throw(Unreachable("socket detail")))
        result = sync.sync_qtm_events_to_session(remote.session, [FIVE])
        assert result.status == "unavailable" and "not reachable" in result.message
        assert "socket" not in result.message
    open_in_qtm(remote, timeline=qtm_events(("LOFF", 440)))
    with monkeypatch.context() as patch:
        patch.setattr(svc, "save_trial_events", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
        result = sync.sync_qtm_events_to_session(remote.session, [FIVE])
        assert result.status == "failed" and "disk full" in result.message
    after = EventStore(remote.session).read(FIVE)
    assert after["revision"] == before["revision"] and after["payload"] == before["payload"]


def test_new_detection_after_sync_pushes_without_a_false_conflict(remote):
    detect(remote)
    open_in_qtm(remote, timeline=qtm_events(("RSTRIKE", 431)))
    sync.sync_qtm_events_to_session(remote.session, [FIVE])
    detect(remote)
    assert sync.push_saved_events(remote.session, FIVE)[0]
    assert len(remote.timelines[remote.active]) == 2
    # A QTM edit made after the last sync must be reviewed, not overwritten.
    remote.timelines[remote.active] = qtm_events(("LOFF", 440))
    detect(remote, 500)
    assert not sync.push_saved_events(remote.session, FIVE)[0]
    assert svc.load_trial_events(remote.session, FIVE)["meta"]["event_sync_status"] == "QTM Conflict"
    assert remote.timelines[remote.active] == qtm_events(("LOFF", 440))


def test_gcd_is_compared_with_the_revision_it_was_generated_from(remote):
    store = EventStore(remote.session)
    now = lambda offset=0: int((time.time() + offset) * 1e9)
    assert not svc.gcd_is_outdated(remote.session, FIVE, now())  # no saved events to compare with
    detect(remote)
    assert svc.gcd_is_outdated(remote.session, FIVE, now(-60))  # GCD predates the only, non-imported revision
    time.sleep(0.01)
    generated = now()
    assert not svc.gcd_is_outdated(remote.session, FIVE, generated)
    time.sleep(0.01)
    detect(remote, 500)
    assert svc.gcd_is_outdated(remote.session, FIVE, generated)
    late = now(60)  # written after revision 2, but its processing had started from revision 1
    assert not svc.gcd_is_outdated(remote.session, FIVE, late)
    store.record_gcd_source(FIVE, 1, late)
    assert svc.gcd_is_outdated(remote.session, FIVE, late)
    detect(remote)  # the same events as revision 1 again
    assert not svc.gcd_is_outdated(remote.session, FIVE, late)
    assert not svc.gcd_is_outdated(remote.session, FIVE, generated)


def test_events_imported_from_an_already_processed_session_match_its_gcd(remote):
    svc.save_trial_events(remote.session, FIVE, events(), {"frame_rate": 120}, provenance="legacy_import", enqueue=False)
    old = int((time.time() - 86400) * 1e9)
    assert not svc.gcd_is_outdated(remote.session, FIVE, old)
    detect(remote, 500)
    assert svc.gcd_is_outdated(remote.session, FIVE, old)


@pytest.mark.parametrize("choice", ["local", "qtm"])
def test_conflicting_edits_require_explicit_choice(remote, choice):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    remote.timelines[remote.active] = [{"id": 4, "label": "LSTRIKE", "time": 4.0}]
    sync.push_saved_events(remote.session, FIVE)
    assert remote.inserts == 0
    record = EventStore(remote.session).read("Dynamic 5.qtm")
    assert record["job"]["state"] == "conflict"
    snapshot = remote.rpc("GetEventSnapshot")
    result = sync.resolve_event_conflict(remote.session, "Dynamic 5.qtm", choice, record["revision"], snapshot)
    assert result["total_events"] == (2 if choice == "local" else 1)
    assert result["meta"]["event_sync_status"] == "Save in QTM Required"


def test_accept_native_empty_deletion_creates_explicit_revision(remote):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    snapshot = remote.rpc("GetEventSnapshot")
    info = sync.resolve_event_conflict(remote.session, "Dynamic 5.qtm", "qtm", 1, snapshot)
    assert info["total_events"] == 0 and info["meta"]["intentional_deletion"]
    assert info["meta"]["event_revision"] == 2


def test_cross_patient_and_prefix_names_cannot_receive_events(remote, tmp_path):
    detect(remote)
    for name in ("Dynamic 1.qtm", "Dynamic 10.qtm", "Dynamic 2.qtm", "Dynamic 20.qtm"):
        remote.active = measurement_path(remote.session, name)
        remote.timelines.setdefault(remote.active, [])
        assert not sync.push_saved_events(remote.session, FIVE)[0]
    other = tmp_path / "PatientB" / "Session"
    other.mkdir(parents=True)
    remote.active = measurement_path(other, "Dynamic 5.qtm")
    remote.timelines[remote.active] = []
    assert not sync.push_saved_events(remote.session, FIVE)[0]
    assert remote.inserts == 0
    with pytest.raises(RuntimeError, match="mismatch"):
        remote.rpc("ApplyEventRevision", {"measurement_path": measurement_path(remote.session, "Dynamic 5.qtm"),
                                          "expected_events": [], "events": events()})


def test_crash_after_apply_recovers_without_duplicate_events(remote):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    remote.crash = True
    with pytest.raises(KeyboardInterrupt):
        sync.push_saved_events(remote.session, FIVE)
    assert EventStore(remote.session).read("Dynamic 5.qtm")["job"]["state"] == "pending"
    assert remote.inserts == 2
    remote.crash = False
    assert sync.push_saved_events(remote.session, FIVE)[0]
    assert remote.inserts == 2
    assert EventStore(remote.session).read("Dynamic 5.qtm")["job"]["state"] == "timeline"


def test_failed_push_reports_why_and_is_not_retried_on_its_own(remote):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    remote.fail = True
    ok, message = sync.push_saved_events(remote.session, FIVE)
    assert not ok and "disconnect" in message
    record = EventStore(remote.session).read("Dynamic 5.qtm")
    assert remote.calls.count("ApplyEventRevision") == 1
    assert record["job"]["state"] == "failed" and "disconnect" in record["job"]["diagnostic"]
    assert len(record["payload"]["events"]) == 2


def test_acid_rollback_revision_cas_and_concurrent_edits(remote):
    detect(remote)
    store = EventStore(remote.session)
    with store.transaction() as db:
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        db.execute("CREATE TRIGGER abort_audit BEFORE INSERT ON event_audit_log BEGIN SELECT RAISE(ABORT,'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        svc.save_trial_events(remote.session, "Dynamic 5.qtm", events(510), expected_revision=1)
    assert store.read("Dynamic 5.qtm")["revision"] == 1
    with store.transaction() as db:
        db.execute("DROP TRIGGER abort_audit")

    def edit(frame):
        try:
            svc.save_trial_events(remote.session, "Dynamic 5.qtm", events(frame), expected_revision=1)
            return "committed"
        except EventRevisionConflict:
            return "stale"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(edit, [500, 600])) == ["committed", "stale"]
    assert store.read("Dynamic 5.qtm")["revision"] == 2
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM event_revisions").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM trial_events").fetchone()[0] == 2


def test_projection_failure_recovers_from_committed_revision(remote, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(svc.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
        info = detect(remote)
    assert info["total_events"] == 2 and "disk full" in info["meta"]["projection_error"]
    assert svc.project_trial_events(remote.session, "Dynamic 5.qtm", 1)
    projected = json.loads((remote.session / "Events/auto_event_Dynamic 5_results.json").read_text())
    assert projected["meta"]["event_revision"] == 1
    assert not svc.load_trial_events(remote.session, "Dynamic 5.qtm")["meta"]["projection_error"]


def test_migration_preserves_contradictory_original_jsons(remote):
    folder = remote.session
    (folder / "Events").mkdir()
    root = folder / "auto_event_Dynamic 5_results.json"
    canonical = folder / "Events/auto_event_Dynamic 5_results.json"
    root.write_text(json.dumps({"events": events(500), "meta": {"manual_override": True}}))
    canonical.write_text(json.dumps({"events": events(), "meta": {"manual_override": True}}))
    before = [p.read_bytes() for p in (root, canonical)]
    info = svc.load_trial_events(folder, "Dynamic 5.qtm")
    assert info["meta"]["migration_conflicts"] and info["meta"]["event_sync_status"] == "QTM Conflict"
    assert before == [p.read_bytes() for p in (root, canonical)]
    assert EventStore(folder).read("Dynamic 5.qtm")["job"] is None


def test_bridge_preserves_non_gait_events_and_rechecks_remote_state(remote):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    remote.timelines[remote.active] = [{"id": 30, "label": "Operator Note", "time": 2.0}]
    sync.push_saved_events(remote.session, FIVE)
    assert any(e["label"] == "Operator Note" for e in remote.timelines[remote.active])
    with pytest.raises(RuntimeError, match="Conflict"):
        remote.rpc("ApplyEventRevision", {"measurement_path": remote.active, "expected_events": [], "events": events()})


def test_persistent_status_requires_explicit_verification(remote):
    detect(remote)
    remote.active = measurement_path(remote.session, "Dynamic 5.qtm")
    remote.persist = True  # Mocked capability only; production bridge reports False.
    sync.push_saved_events(remote.session, FIVE)
    assert svc.load_trial_events(remote.session, "Dynamic 5.qtm")["meta"]["event_sync_status"] == "QTM Synced"


def test_page_imports_qtm_edits_only_when_sync_is_clicked(remote, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.ui.pages.dynamic_analysis_page import DynamicAnalysisPage
    from app.models.data_models import ProcessingStatus
    from PySide6.QtCore import Qt
    app = QApplication.instance() or QApplication([])
    xml = remote.session / "session.xml"
    xml.write_text("<Session/>")
    monkeypatch.setattr(DynamicAnalysisPage, "_schedule", lambda *args: None)
    monkeypatch.setattr("app.ui.pages.dynamic_analysis_page.get_session_dynamic_trials",
                        lambda _: [{"filename": n, "stem": Path(n).stem} for n in ("Dynamic 5.qtm", "Dynamic 20.qtm")])
    page = DynamicAnalysisPage()
    page.load_session(str(xml))
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(2000)
    app.processEvents()
    calls, shown = [], []
    for kind in ("information", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda parent, title, text, *a: shown.append(text))

    def detector(*args, **kwargs):
        calls.append(args[1])
        detect(remote)
        page._on_trial_finished(ProcessingStatus(step="complete", completed=True))
        page._process_next_in_queue()

    monkeypatch.setattr(page._service, "run_auto_event_labeling", detector)
    try:
        page._on_single_trial_auto_label("Dynamic 5.qtm")
        row = page._trial_rows["Dynamic 5.qtm"]
        assert "2 Events" in row._events_btn.text()
        assert calls == [FIVE] and remote.calls == []  # labeling never contacts QTM
        open_in_qtm(remote, timeline=qtm_events(("RSTRIKE", 431)))
        page.show()
        page.hide()
        page.show()
        page.load_session(str(xml))  # reopened
        page._on_application_state_changed(Qt.ApplicationActive)
        app.processEvents()
        assert "2 Events" in row._events_btn.text() and remote.calls == []
        (remote.session / "Dynamic 5.GCD").write_text("from two events")
        page._refresh_trial_statuses()
        assert row._status == "COMPLETE"
        page._sync_qtm_btn.click()
        assert "1 Events" in row._events_btn.text() and "Imported 1 events" in shown[-1]
        assert row._status == "REVIEW REQUIRED" and "Events changed" in row._status_pill.toolTip()
        open_in_qtm(remote, TWENTY)
        page._on_single_trial_pull_from_qtm(FIVE)
        assert "dynamic 20.qtm" in shown[-1] and "1 Events" in row._events_btn.text()
        page._running_status[FIVE] = "PROCESSING"
        count = len(remote.calls)
        page._sync_qtm_btn.click()
        assert len(remote.calls) == count and "Wait for" in shown[-1]
    finally:
        page.clear_session()
        page.deleteLater()
        app.processEvents()


def test_native_empty_review_and_gui_remove_all_commit_revision(remote, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from app.ui.dialogs.event_details_dialog import EventDetailsDialog
    app = QApplication.instance() or QApplication([])
    info = detect(remote)
    dialog = EventDetailsDialog(trial_filename="Dynamic 5.qtm", events_info=info, frame_rate=120,
                               session_dir=remote.session)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    try:
        dialog._on_remove_all_events()
        saved = svc.load_trial_events(remote.session, "Dynamic 5.qtm")
        assert saved["total_events"] == 0 and saved["meta"]["intentional_deletion"]
        assert saved["meta"]["event_revision"] == 2 and remote.inserts == 0
        assert "Events Saved" in dialog._sync_badge.text()
    finally:
        dialog.deleteLater()
        app.processEvents()


def test_c3d_projection_round_trip_and_migration_leave_points_unchanged(remote):
    ezc3d = pytest.importorskip("ezc3d")
    import numpy as np
    path = remote.session / "Dynamic 5.c3d"
    source = ezc3d.c3d()
    source.add_parameter("POINT", "RATE", [120.])
    source.add_parameter("POINT", "LABELS", ["TEST"])
    source["data"]["points"] = np.ones((4, 1, 700))
    source.write(str(path))
    before = ezc3d.c3d(str(path))["data"]["points"].copy()
    info = detect(remote)
    assert not info["meta"]["projection_error"]
    np.testing.assert_array_equal(ezc3d.c3d(str(path))["data"]["points"], before)
    read = svc._read_c3d_event_projection(path)
    assert event_signature(read["events"]) == event_signature(events())


def test_detection_empty_and_stale_edits_cannot_replace_committed_events(remote):
    info = detect(remote)
    with pytest.raises(ValueError, match="previous saved revision"):
        svc.save_trial_events(remote.session, "Dynamic 5.qtm", [], provenance="auto_label")
    with pytest.raises(EventRevisionConflict):
        svc.save_trial_events(remote.session, "Dynamic 5.qtm", events(600), info["meta"], expected_revision=0)
    assert EventStore(remote.session).read("Dynamic 5.qtm")["revision"] == 1

