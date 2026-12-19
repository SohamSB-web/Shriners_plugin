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


CALIBRATED_PY = """self.valueBodyMass = '50.0'
self.valueHeight = '1.625'
self.valueLeftLegLength = '0.990'
self.valueRightLegLength = '0.980'
# Transformation Matrices
self.valueLeftHipCenterPelvis = np.array([-49.0,93.0,-86.0])
self.valueRightHipCenterPelvis = np.array([-49.0,-93.0,-86.0])
self.valueLeftTibialTorsion =  '30.73 Ext'
self.valueEPelvisAnatRelTech = np.array([[1.0,0.0,0.0],[0.0,1.0,0.0],[0.0,0.0,1.0]])
self.valueLeftEThighAnatRelTech = np.array([[0.0,-1.0,0.0],[1.0,0.0,0.0],[0.0,0.0,1.0]])
"""


def test_static_results_are_parsed_without_executing(tmp_path):
    from app.services.static_results import load_static_results, results_as_text
    (tmp_path / "Static_BF_X.py").write_text(CALIBRATED_PY + "import os; os.remove('x')\n")
    results = load_static_results(tmp_path)
    rows = {r.name: r for g in results.groups for r in g.rows}
    assert rows["Height"].left == "1625"
    assert (rows["Leg length"].left, rows["Leg length"].right) == ("990", "980")
    assert rows["Distance between hip centres"].left == "186.0"
    assert rows["Tibial torsion"].left == "30.73 Ext"
    assert rows["Thigh"].left == "90.0"
    assert "Hip centre in pelvis" in results_as_text(results)


def test_uncalibrated_static_file_is_ignored(tmp_path):
    from app.services.static_results import load_static_results
    (tmp_path / "Static_BF_X.py").write_text("self.valueBodyMass = '50.0'\n")
    assert load_static_results(tmp_path) is None


def test_completion_marks_static_done_and_refreshes_open_dynamic_page(window, tmp_path):
    xml = make_session(tmp_path)
    window._dynamic_page.load_session(str(xml))  # opened before calibration exists
    assert window._dynamic_page._calib_status_label.text() == "Static calibration required"
    (xml.parent / "Static_BF_Jane.py").write_text(CALIBRATED_PY)
    window._static_page._session_path = str(xml)
    window._static_page._filename = "Static 1.qtm"
    window._static_page.calibration_completed.emit(str(xml))
    assert "static_analysis" in window._workflow_bar._completed_stages
    assert "Ready" in window._dynamic_page._calib_status_label.text()


def test_static_page_select_patient_button_opens_patients(window):
    window._static_page._select_patient_btn.click()
    assert window._pages.currentWidget() is window._patients


def test_choosing_static_session_shows_session_on_overview(window, tmp_path):
    xml = make_session(tmp_path)
    window._on_calibration_session_selected(str(xml))
    assert window._dashboard.session_card._value_label.text() == "2026-11-17_1"
    assert window._dashboard.trials_card._value_label.text() == "2"
