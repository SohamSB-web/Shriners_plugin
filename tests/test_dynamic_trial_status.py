"""Trial status is derived from saved events and the trial's own GCD, never from a stored flag."""
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtWidgets import QApplication

from app.models.data_models import ProcessingStatus
from app.services.event_service import load_trial_events, save_trial_events
from app.ui.pages import dynamic_analysis_page as module
from app.ui.pages.dynamic_analysis_page import DynamicAnalysisPage

T1, T2 = "Dynamic 1.qtm", "Dynamic 2.qtm"
EVENTS = [{"frame": 100, "label": "RSTRIKE"}, {"frame": 160, "label": "ROFF"}]


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def session(tmp_path):
    (tmp_path / "session.xml").write_text("<Session/>")
    for name in (T1, T2):
        (tmp_path / name).touch()
    return tmp_path


@pytest.fixture
def open_page(app):
    """Opening a page again on the same folder is what an application restart does."""
    pages = []

    def open_(folder):
        page = DynamicAnalysisPage()
        pages.append(page)
        page.load_session(str(folder / "session.xml"))
        assert wait(lambda: not page._loading_trials)
        return page

    yield open_
    for page in pages:
        page._processing_queue.clear()
        page.clear_session()
        page.deleteLater()
    QThreadPool.globalInstance().waitForDone(2000)
    app.processEvents()


def wait(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return condition()


def label(folder, trial=T1):
    save_trial_events(folder, trial, EVENTS, {"frame_rate": 100.0})


def unlabel(folder, trial=T1):
    meta = dict(load_trial_events(folder, trial)["meta"])
    return save_trial_events(folder, trial, [], meta, expected_revision=meta["event_revision"])


def gcd(folder, name="Dynamic 1.GCD", sub="GCD"):
    path = folder / sub / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!DST")
    return path


def status(page, trial=T1):
    row = page._trial_rows[trial]
    assert row._status_pill.text() == row._status
    return row._status


@pytest.mark.parametrize("events,has_gcd,expected", [
    (False, False, "PENDING"), (True, False, "EVENTS LABELED"),
    (True, True, "COMPLETE"), (False, True, "REVIEW REQUIRED")])
@pytest.mark.parametrize("sub", ["GCD", ""])
def test_table_on_load(session, open_page, events, has_gcd, expected, sub):
    if events:
        label(session)
    if has_gcd:
        gcd(session, sub=sub)
    page = open_page(session)
    assert status(page) == expected
    assert status(page, T2) == "PENDING"
    button = page._trial_rows[T1]._events_btn
    assert not button.isHidden() and button.isEnabled()
    assert button.text().strip() == ("2 Events" if events else "Auto-Label")
    page._trial_rows[T1].set_selected(False)
    page._trial_rows[T1].set_selected(True)
    assert status(page) == expected


@pytest.mark.parametrize("whole_folder", [False, True])
def test_external_gcd_deletion_downgrades_live_and_after_restart(session, open_page, whole_folder):
    label(session)
    path = gcd(session)
    page = open_page(session)
    assert status(page) == "COMPLETE"
    shutil.rmtree(path.parent) if whole_folder else path.unlink()
    assert wait(lambda: status(page) == "EVENTS LABELED")  # watcher, no polling
    assert status(open_page(session)) == "EVENTS LABELED"
    gcd(session)  # GCD folder may have been recreated
    assert wait(lambda: status(page) == "COMPLETE")


def test_external_changes_seen_on_focus_show_and_reopen(session, open_page, monkeypatch):
    label(session)
    path = gcd(session)
    page = open_page(session)
    page._fs_watcher.removePaths(page._fs_watcher.files() + page._fs_watcher.directories())
    page.show()
    path.unlink()
    page._on_application_state_changed(Qt.ApplicationInactive)
    assert status(page) == "COMPLETE"
    QApplication.instance().applicationStateChanged.emit(Qt.ApplicationActive)
    assert status(page) == "EVENTS LABELED"
    unlabel(session)  # another process removed the events
    QApplication.instance().applicationStateChanged.emit(Qt.ApplicationActive)
    assert status(page) == "PENDING"
    page.hide()
    gcd(session)
    page.show()
    assert status(page) == "REVIEW REQUIRED"
    label(session)
    page.load_session(str(session / "session.xml"))  # same patient/session reopened
    assert status(page) == "REVIEW REQUIRED"  # that GCD was written while the trial had no events
    gcd(session)
    page.load_session(str(session / "session.xml"))
    assert status(page) == "COMPLETE"


def test_event_edits_update_status(session, open_page):
    label(session)
    gcd(session)
    page = open_page(session)
    page._on_trial_events_updated(T1, unlabel(session))
    assert status(page) == "REVIEW REQUIRED"
    label(session)
    page._on_trial_events_updated(T1, load_trial_events(session, T1))
    assert status(page) == "COMPLETE"


def test_gcd_of_another_trial_never_counts(tmp_path, open_page):
    (tmp_path / "session.xml").write_text("<Session/>")
    names = ("Dynamic 1.qtm", "Dynamic 1.5.qtm", "Dynamic 10.qtm")
    for name in names:
        (tmp_path / name).touch()
        label(tmp_path, name)
    gcd(tmp_path)
    page = open_page(tmp_path)
    assert [status(page, n) for n in names] == ["COMPLETE", "EVENTS LABELED", "EVENTS LABELED"]


def start(page, monkeypatch, task="dynamic"):
    monkeypatch.setattr(page._service, "process_dynamic", lambda *a, **k: None)
    monkeypatch.setattr(page._service, "run_auto_event_labeling", lambda *a, **k: None)
    page._processing_queue = [(task, T1)]
    page._process_next_in_queue()


def test_processing_then_complete(session, open_page, monkeypatch):
    label(session)
    page = open_page(session)
    start(page, monkeypatch)
    assert status(page) == "PROCESSING"
    gcd(session)
    page._refresh_trial_statuses(reload_events=True)  # e.g. focus regained mid-run
    assert status(page) == "PROCESSING" and status(page, T2) == "PENDING"
    page._on_trial_finished(ProcessingStatus(step="complete", completed=True))
    assert status(page) == "COMPLETE"


def test_changed_events_mark_the_gcd_for_review_until_reprocessed(session, open_page, monkeypatch):
    label(session)
    page = open_page(session)
    start(page, monkeypatch)
    label_info = load_trial_events(session, T1)
    edited = save_trial_events(session, T1, EVENTS[:1], label_info["meta"])  # edited while processing runs
    gcd(session)
    page._on_trial_finished(ProcessingStatus(step="complete", completed=True))
    assert status(page) == "REVIEW REQUIRED" and page._trial_rows[T1]._status_pill.toolTip()
    assert status(open_page(session)) == "REVIEW REQUIRED"  # survives a restart
    page._on_trial_events_updated(T1, save_trial_events(session, T1, EVENTS, edited["meta"]))
    assert status(page) == "COMPLETE" and not page._trial_rows[T1]._status_pill.toolTip()


@pytest.mark.parametrize("how", ["exit-code", "no-gcd", "launch-error"])
def test_failed_is_kept_until_something_changes(session, open_page, monkeypatch, how):
    label(session)
    page = open_page(session)
    start(page, monkeypatch)
    if how == "launch-error":
        page._on_trial_error("conda missing")
    else:
        page._on_trial_finished(ProcessingStatus(step="complete" if how == "no-gcd" else "error",
                                                 completed=how == "no-gcd"))
    assert status(page) == "FAILED"
    page._refresh_trial_statuses(reload_events=True)
    assert status(page) == "FAILED"
    start(page, monkeypatch)
    assert status(page) == "PROCESSING"
    page._on_trial_error("again")
    gcd(session)
    page._refresh_trial_statuses()
    assert status(page) == "COMPLETE"


def test_cancel_is_not_a_failure(session, open_page, monkeypatch):
    label(session)
    page = open_page(session)
    start(page, monkeypatch)
    page._on_cancel_processing()
    assert status(page) == "EVENTS LABELED"
    page._on_trial_finished(ProcessingStatus(step="cancelled"))  # late worker signal
    assert status(page) == "EVENTS LABELED" and page._processed_error_count == 0


def test_auto_label_outcomes(session, open_page, monkeypatch):
    page = open_page(session)
    start(page, monkeypatch, "auto_event")
    page._on_trial_finished(ProcessingStatus(step="complete", completed=True))
    assert status(page) == "PENDING"  # ran, but found no events
    page._process_next_in_queue()
    assert "found no gait events" in page._completion_label.text()
    page._begin_auto_label_run()
    start(page, monkeypatch, "auto_event")
    label(session)
    page._on_trial_finished(ProcessingStatus(step="complete", completed=True))
    page._process_next_in_queue()
    assert status(page) == "EVENTS LABELED"
    assert "fresh detection found 2 events" in page._completion_label.text()
    page._begin_auto_label_run()
    start(page, monkeypatch, "auto_event")
    page._on_trial_finished(ProcessingStatus(step="error", errors=["Detecting", "[STAGE 1] FAILED: C3D missing", "[end]"]))
    page._process_next_in_queue()
    assert status(page) == "FAILED" and "C3D missing" in page._trial_rows[T1]._status_pill.toolTip()
    assert "C3D missing. The 2 saved events were kept" in page._completion_label.text()
    assert "2 Events" in page._trial_rows[T1]._events_btn.text()


@pytest.mark.parametrize("dark", [False, True])
def test_pill_colours(app, dark):
    from app.ui.widgets.trial_row import TrialRowWidget
    row = TrialRowWidget(name=T1)
    row.apply_theme(dark=dark)
    styles = {}
    for name in (*module.TRIAL_STATUS.values(), "PROCESSING", "FAILED"):
        row.set_status(name)
        styles[name] = row._status_pill.styleSheet()
    assert styles["FAILED"] == styles["REVIEW REQUIRED"]
    assert len(set(styles.values())) == 5
