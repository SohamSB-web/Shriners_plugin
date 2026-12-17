"""Shared reference paths use disposable files and never save workstation settings."""
import os
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QApplication, QWidget

from app.models.data_models import AppSettings, GCDData
from app.services import clinical_reference as references
from app.services import settings_service
from app.services.pdf_report_service import CasePresentationPdfService as Pdf
from app.ui.main_window import MainWindow
from app.ui.pages.case_presentation_page import CasePresentationPage
from app.ui.pages.settings_page import SettingsPage


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def gcd(path, value=1):
    path.write_text("!TrunkTilt\n" + (f"{value} 0.1\n" * 101))
    return path


def test_one_reference_for_all_activities_and_no_missing_path_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(references, "_MAC_DIR", tmp_path)
    default = gcd(tmp_path / "TD_Ave.GCD")
    custom = gcd(tmp_path / "A different reference.gcd")
    for activity in ("Walk", "Run", "", None):
        assert references.resolve_norm_reference(activity, AppSettings()).path == default
        assert references.resolve_norm_reference(activity, AppSettings(
            norm_ave_gcd_filename=str(custom))).path == custom
    missing = tmp_path / "unavailable.gcd"
    result = references.resolve_norm_reference("Run", AppSettings(norm_ave_gcd_filename=str(missing)))
    assert result.path is None and str(missing) in result.notice
    assert references.resolve_norm_reference("Walk", AppSettings(
        norm_ave_gcd_filename=custom.name)).path == custom


def test_old_config_loads_and_saves_only_one_path(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_service, "_MAC_DIR", tmp_path)
    cfg = tmp_path / "FilePathSettings.py"
    chosen = tmp_path / "missing custom file.gcd"
    cfg.write_text(f"NormAveGCDFileName = {str(chosen)!r}\nNormRunAveGCDFileName = 'ignored.gcd'\n")
    service = settings_service.SettingsService()
    settings = service.load_app_settings()
    assert settings.norm_ave_gcd_filename == str(chosen)
    monkeypatch.setattr(service, "sync_qtm_grpc_to_gapi", lambda *a: None)
    assert service.save_app_settings(settings)
    assert "NormRunAve" not in cfg.read_text()
    assert settings_service.SettingsService().load_app_settings().norm_ave_gcd_filename == str(chosen)


def test_cached_file_reloads_on_path_save_and_content_change(app, tmp_path, monkeypatch):
    first = gcd(tmp_path / "first.gcd")
    second = gcd(tmp_path / "custom.gcd", 3)
    page = CasePresentationPage()
    try:
        reader = Mock(wraps=page._gcd_svc.read_gcd)
        monkeypatch.setattr(page._gcd_svc, "read_gcd", reader)
        page.refresh_norm_reference(AppSettings(norm_ave_gcd_filename=str(first)))
        initial = page._norm_data
        page._load_default_norm("Run")
        page._load_default_norm("Walk")
        assert page._norm_data is initial and reader.call_count == 1
        page.refresh_norm_reference(AppSettings(norm_ave_gcd_filename=str(second)))
        assert reader.call_count == 2 and Path(page._norm_data.file_path) == second
        gcd(second, 1234)
        page._load_default_norm("Walk")
        assert reader.call_count == 3
        assert page._norm_data.get_variable("TrunkTilt")[0] == 1234
    finally:
        page.close()


def test_saved_settings_reach_presentation_and_single_ui_field(app, tmp_path, monkeypatch):
    class Offline(QWidget):
        connection_changed = Signal(bool)
    monkeypatch.setattr("app.ui.main_window.QTMMonitorPage", Offline)
    window = MainWindow(AppSettings())
    try:
        custom = gcd(tmp_path / "laboratory.gcd", 7)
        settings = AppSettings(norm_ave_gcd_filename=str(custom))
        window._on_settings_saved(settings)
        assert window._presentation_page._norm_ref.path == custom
        assert not hasattr(window._settings_page, "_path_norm_run_ave_gcd_filename")
        assert hasattr(window._settings_page, "_path_norm_ave_gcd_filename")
    finally:
        window._dynamic_page.clear_session()
        window.close()


def test_pdf_reads_same_custom_reference(tmp_path, monkeypatch):
    from pypdf import PdfReader
    path = gcd(tmp_path / "shared reference.gcd")
    monkeypatch.setattr(settings_service.SettingsService, "load_app_settings",
                        lambda self: AppSettings(norm_ave_gcd_filename=str(path)))
    seen = []
    def plot(pdf, norm_data, **kwargs):
        seen.append(Path(norm_data.file_path))
        from matplotlib.figure import Figure
        pdf.savefig(Figure())
    monkeypatch.setattr(Pdf, "_create_plot_page", plot)
    monkeypatch.setattr(Pdf, "_create_temporal_spatial_page", lambda **kwargs: None)
    for activity in ("Walk", "Run"):
        result = Pdf.generate_report(tmp_path, tmp_path / (activity + ".pdf"),
                                    trials_data={"L1": GCDData(variable_names=["LeftSpeed"])},
                                    patient_info={"activity": activity})
        assert len(PdfReader(result).pages) == 4
    assert seen == [path] * 8
