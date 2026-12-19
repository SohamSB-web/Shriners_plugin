"""Overview follows the local analysis workflow, without starting processing or QTM."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QThreadPool, Signal
from PySide6.QtWidgets import QApplication, QWidget

from app.models.data_models import AppSettings, ProcessingStatus
from app.services.qtm_metadata_service import list_dynamic_trial_files
from app.ui.main_window import MainWindow


class OfflineMonitor(QWidget):
    connection_changed = Signal(bool)


@pytest.fixture
def window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("app.ui.main_window.QTMMonitorPage", OfflineMonitor)
    monkeypatch.setattr("app.services.event_sync_service.start_event_observation", lambda *a: None)
    monkeypatch.setattr("app.ui.pages.dynamic_analysis_page.load_trial_events", lambda *a: None)
    widget = MainWindow(AppSettings())
    yield widget
    widget._dynamic_page.clear_session()
    widget._static_page.clear_session()
    widget.close()
    widget.deleteLater()
    app.processEvents()


def session(folder):
    folder.mkdir(parents=True)
    xml = folder / "session.xml"
    xml.write_text('<Session><Fields/><Measurement Filename="Static 1.qtm"/></Session>')
    for name in ("Dynamic 1.qtm", "Dynamic 1.c3d", "Dynamic 2.qtm", "Static 1.qtm",
                 "Dynamic 3.GCD", "Gait 4.qtm"):
        (folder / name).touch()
    return xml


def test_static_completion_and_dynamic_handoff(window, tmp_path, monkeypatch):
    xml = session(tmp_path / "A" / "Visit 1")
    static, dynamic, dashboard = window._static_page, window._dynamic_page, window._dashboard
    static.set_session(str(xml))
    static._on_finished(ProcessingStatus(step="error"))
    # The chosen static session is shown at once, marked as not yet calibrated.
    assert dashboard.session_card._value_label.text() == "Visit 1"
    assert dashboard.session_card._subtext_label.text() == "Static calibration pending"
    assert dashboard.trials_card._value_label.text() == "2"

    static._on_finished(ProcessingStatus(step="complete", completed=True))
    assert dashboard.session_card._value_label.text() == "Visit 1"
    assert dashboard.trials_card._value_label.text() == "2"
    assert not dynamic._session_path
    monkeypatch.setattr("app.services.qtm_metadata_service.extract_qtm_metadata",
                        lambda path: dict(frequency=100, frames=100, comment="right"))
    (xml.parent / "Dynamic 10.qtm").touch()
    static._on_continue_clicked()
    window._navigate_to("dashboard")
    assert QThreadPool.globalInstance().waitForDone(5000)
    QApplication.processEvents()
    assert dashboard.session_card.toolTip() == str(xml.parent)
    assert list(dynamic._trial_rows) == ["Dynamic 1.qtm", "Dynamic 2.qtm", "Dynamic 10.qtm"]
    dynamic._deselect_all_trials()
    assert dashboard.trials_card._value_label.text() == "3"
    dashboard.trials_card.clicked.emit()
    assert window._pages.currentWidget() is dynamic

    generation = dynamic._analysis_generation
    xml_b = session(tmp_path / "B" / "Visit 1")
    static.set_session(str(xml_b))
    dynamic._on_session_loaded({"generation": generation, "error": "late result"})
    # The late result of session A must not replace the newly chosen session B.
    assert dashboard.session_card.toolTip() == str(xml_b.parent.resolve())
    assert dashboard.session_card._subtext_label.text() == "Static calibration pending"
    assert dashboard.trials_card._value_label.text() == "2"


@pytest.mark.parametrize("outcome", ["success", "error", "cancel"])
def test_dynamic_activity_follows_queue_while_overview_is_open(window, tmp_path, monkeypatch, outcome):
    dynamic, dashboard = window._dynamic_page, window._dashboard
    dynamic._session_path = str(session(tmp_path / "A" / "Visit 1"))
    window._navigate_to("dashboard")
    service = dynamic._service

    def start(*args, **kwargs):
        service.processing_started.emit("test")

    monkeypatch.setattr(service, "process_dynamic", start)
    monkeypatch.setattr(service, "run_auto_event_labeling", start)
    monkeypatch.setattr(dynamic, "_schedule", lambda *args: None)
    dynamic._processing_queue = [("auto_event", "Dynamic 1.qtm"), ("dynamic", "Dynamic 2.qtm")]
    dynamic._process_next_in_queue()
    card = dashboard.processing_card
    assert card._value_label.text() == "Dynamic 1.qtm"
    assert "Labeling" in card._subtext_label.text()
    service.processing_finished.emit(ProcessingStatus(step="complete"))
    assert card._value_label.text() == "Queued"
    dynamic._process_next_in_queue()
    assert card._value_label.text() == "Dynamic 2.qtm"
    assert dashboard.processing_status._status == "processing"
    if outcome == "success":
        (tmp_path / "A" / "Visit 1" / "Dynamic 2.GCD").touch()
        service.processing_finished.emit(ProcessingStatus(step="complete"))
        assert dynamic._processed_success_count == 1
    elif outcome == "cancel":
        dynamic._on_cancel_processing()
    else:
        service.processing_error.emit("test error")
    assert card._value_label.text() == "Idle"
    assert dashboard.processing_status._status == "idle"
    assert not card.toolTip()
    card.clicked.emit()
    assert window._pages.currentWidget() is dynamic


def test_dynamic_load_failure_and_clear(window, tmp_path, monkeypatch):
    dynamic, dashboard = window._dynamic_page, window._dashboard

    def fail(*args):
        raise OSError("unreadable trial")

    monkeypatch.setattr("app.ui.pages.dynamic_analysis_page.get_session_dynamic_trials", fail)
    dynamic.load_session(str(session(tmp_path / "Visit 2")))
    assert QThreadPool.globalInstance().waitForDone(5000)
    QApplication.processEvents()
    assert dashboard.session_card._value_label.text() == "Visit 2"
    assert dashboard.trials_card._value_label.text() == "—"
    assert "Unable" in dashboard.trials_card._subtext_label.text()
    dynamic.clear_session()
    assert dashboard.trials_card._value_label.text() == "0"


def test_dynamic_discovery_uses_same_fallback_as_dynamic_analysis(tmp_path):
    (tmp_path / "Gait 1.c3d").touch()
    (tmp_path / "Gait 1.qtm").touch()
    (tmp_path / "Dynamic 10.c3d").mkdir()
    assert [p.name for p in list_dynamic_trial_files(tmp_path)] == ["Gait 1.qtm"]
    (tmp_path / "Dynamic 2.c3d").touch()
    assert list_dynamic_trial_files(tmp_path) == [tmp_path / "Dynamic 2.c3d"]


def test_blank_and_root_clear_patient_and_session_outputs(window, tmp_path):
    patients, dashboard = window._patients, window._dashboard
    session(tmp_path / "Patient A" / "Visit")
    patients.set_patients_data_root(str(tmp_path))
    for clear in (lambda: patients.patient_combo.setCurrentIndex(0),
                  patients.mrn_input.clear,
                  lambda: patients.mrn_input.setText(str(tmp_path)),
                  lambda: patients.session_rows[0].set_directory(str(tmp_path)),
                  lambda: patients.load_patient_by_path("Root", str(tmp_path))):
        patients.patient_combo.setCurrentIndex(1)
        patients.scan_patients()
        assert dashboard.patient_card._value_label.text() == "Patient A"
        assert patients.has_selected_patient()
        clear()
        window._navigate_to("dashboard")
        assert not patients.has_selected_patient()
        assert not window._header._patient_label.text()
        assert dashboard.patient_card._value_label.text() == "No patient selected"
        assert all(not row.directory for row in patients.get_all_sessions())
        assert dashboard.analysis_card._value_label.text() == "—"
        assert not dashboard.report_card.toolTip()


def test_session_results_and_latest_pdf_are_patient_specific(window, tmp_path, monkeypatch):
    patients, dashboard = window._patients, window._dashboard
    a = session(tmp_path / "Patient A" / "Visit").parent
    session(tmp_path / "Patient B" / "Visit")
    (a / "GCD").mkdir()
    (a / "GCD" / "Dynamic 1.GCD").write_bytes(b"result")
    (a / "Dynamic 1.GCD").write_bytes(b"duplicate")
    (a / "Dynamic 2.GCD").touch()
    (a / "TD_Run_Ave.GCD").write_bytes(b"reference")
    reports = a / "Reports"
    reports.mkdir()
    older, latest = reports / "older.pdf", reports / "latest.pdf"
    older.write_bytes(b"old")
    latest.write_bytes(b"new")
    os.utime(older, (1000000000, 1000000000))
    patients.set_patients_data_root(str(tmp_path))
    patients.patient_combo.setCurrentIndex(patients.patient_combo.findText("Patient A"))
    window._navigate_to("dashboard")
    assert dashboard.analysis_card._value_label.text() == "1 of 2 processed"
    assert dashboard.report_card._value_label.text() == "latest.pdf"
    assert dashboard.report_card._subtext_label.text().startswith("Saved ")
    opened = []
    monkeypatch.setattr("app.services.pdf_report_service.CasePresentationPdfService.open_pdf", opened.append)
    dashboard.report_card.clicked.emit()
    assert opened == [latest]
    (a / "Dynamic 2.GCD").write_bytes(b"second")
    window._dynamic_page.results_changed.emit()
    assert dashboard.analysis_card._value_label.text() == "2 of 2 processed"
    external = tmp_path / "custom.pdf"
    external.write_bytes(b"export")
    os.utime(latest, (1100000000, 1100000000))
    window._presentation_page.report_exported.emit(str(a), str(external))
    assert dashboard.report_card._value_label.text() == "custom.pdf"
    patients.patient_combo.setCurrentIndex(patients.patient_combo.findText("Patient B"))
    assert dashboard.analysis_card._value_label.text() == "0 of 2 processed"
    assert dashboard.report_card._value_label.text() == "No reports yet"
    assert not dashboard.report_card.toolTip()
    assert not (tmp_path / "Patient B" / "Visit" / "Reports").exists()
    patients.session_rows[1].set_directory(str(a))
    assert not patients.session_rows[0].session_info.directory
    assert dashboard.patient_card._value_label.text() == "Patient A"
    follow_up = session(tmp_path / "Patient A" / "Follow up").parent
    window._presentation_page.session_displayed.emit(str(follow_up))
    assert dashboard.report_card._value_label.text() == "No reports yet"
