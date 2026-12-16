"""Show loading feedback until the complete trial list is available."""
import os
import time
from threading import Event

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QThreadPool
from PySide6.QtWidgets import QApplication
from app.ui.pages import dynamic_analysis_page as module


def wait(app, condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert condition()


def test_indicator_precedes_complete_list(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    entered, release = Event(), Event()
    def metadata(*args):
        entered.set()
        assert release.wait(5)
        return [{"filename": "Dynamic 1.c3d", "stem": "Dynamic 1"}]
    monkeypatch.setattr(module, "get_session_dynamic_trials", metadata)
    monkeypatch.setattr(module, "detect_plate_sides", lambda *a: None)
    monkeypatch.setattr(module, "load_trial_events", lambda *a: None)
    page = module.DynamicAnalysisPage()
    try:
        page.load_session(str(tmp_path / "session.xml"))
        wait(app, entered.is_set)
        assert not page._trial_load_panel.isHidden()
        assert page._trial_load_bar.maximum() == 0
        assert not page._trial_rows
        assert not page._process_btn.isEnabled()
        generation = page._analysis_generation
        page._on_session_load_progress((generation, 1, 2))
        assert page._trial_load_bar.value() == 1
        assert "1 of 2" in page._trial_load_label.text()
        release.set()
        wait(app, lambda: not page._loading_trials)
        assert page._trial_load_panel.isHidden()
        assert list(page._trial_rows) == ["Dynamic 1.c3d"]
        assert page._process_btn.isEnabled()
        page.clear_session()
        page._on_session_load_progress((generation, 2, 2))
        assert page._trial_load_panel.isHidden()
        assert not page._trial_rows
    finally:
        release.set()
        assert QThreadPool.globalInstance().waitForDone(5000)
        page.clear_session()
        page.close()


def test_failure_empty_session_and_retry_reset_indicator(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    page = module.DynamicAnalysisPage()
    page._on_session_loaded({"generation": page._analysis_generation, "error": "read failed"})
    assert not page._trial_load_panel.isHidden()
    assert page._trial_load_bar.isHidden()
    assert "Unable" in page._trial_load_label.text()
    monkeypatch.setattr(module, "get_session_dynamic_trials", lambda *a: [])
    try:
        page.load_session(str(tmp_path / "session.xml"))
        assert not page._trial_load_bar.isHidden()
        assert QThreadPool.globalInstance().waitForDone(5000)
        app.processEvents()
        assert not page._loading_trials
        assert not page._trial_load_panel.isHidden()
        assert page._trial_load_bar.isHidden()
        assert "No dynamic files" in page._trial_load_label.text()
    finally:
        page.clear_session()
        page.close()
