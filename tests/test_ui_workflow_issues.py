"""UI issues from testing: Overview patient, sidebar Dynamic Analysis, Static field (no processing / QTM)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QWidget

from app.models.data_models import AppSettings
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


def make_session(root, patient="P0042", name="Jane Doe", pid="42"):
    folder = root / "Data" / patient / "2026-11-17_1"
    folder.mkdir(parents=True)
    xml = folder / "session.xml"
    xml.write_text(f'<Session><Fields><Name>{name}</Name><ID>{pid}</ID></Fields>'
                   '<Measurement Filename="Static 1.qtm"/></Session>')
    for f in ("Static 1.qtm", "Static 1.c3d", "Static 2.qtm", "Dynamic 1.qtm", "Dynamic 2.qtm"):
        (folder / f).touch()
    return xml


def test_app_opens_on_overview(window):
    assert window._pages.currentWidget() is window._dashboard


def test_static_session_fills_overview_patient(window, tmp_path):
    xml = make_session(tmp_path)
    window._on_calibration_session_selected(str(xml))
    assert window._dashboard.patient_card._value_label.text() == "P0042"
    window._navigate_to("dashboard")  # navigating must not reset it
    assert window._dashboard.patient_card._value_label.text() == "P0042"


def test_unnamed_patient_folder_uses_subject(window, tmp_path):
    xml = make_session(tmp_path, patient="_", name="MU_VOLUNTEER", pid="1027")
    window._on_calibration_session_selected(str(xml))
    assert window._dashboard.patient_card._value_label.text() == "MU_VOLUNTEER (ID 1027)"


def test_static_field_updates_when_calibration_completes(window, tmp_path):
    xml = make_session(tmp_path)
    window._static_page._session_path = str(xml)
    window._static_page._filename = "Static 2.qtm"
    window._static_page.calibration_completed.emit(str(xml))
    row = window._patients.session_rows[0]
    assert os.path.normcase(row.session_info.directory) == os.path.normcase(str(xml.parent.resolve()))
    assert row.static_combo.currentText() == "Static 2.qtm"


def test_sidebar_dynamic_analysis_loads_static_session(window, tmp_path, monkeypatch):
    xml = make_session(tmp_path)
    loaded = []
    monkeypatch.setattr(window._dynamic_page, "load_session", lambda path: loaded.append(path))
    window._static_page._session_path = str(xml)
    window._static_page._filename = "Static 1.qtm"
    window._static_page.calibration_completed.emit(str(xml))
    window._sidebar.page_selected.emit("dynamic_analysis")
    assert loaded == [str(xml)]
    assert window._pages.currentWidget() is window._dynamic_page
    assert "static_analysis" in window._workflow_bar._completed_stages


def test_sidebar_dynamic_analysis_without_static_session_just_opens(window, monkeypatch):
    loaded = []
    monkeypatch.setattr(window._dynamic_page, "load_session", lambda path: loaded.append(path))
    window._sidebar.page_selected.emit("dynamic_analysis")
    assert loaded == []
    assert window._pages.currentWidget() is window._dynamic_page
