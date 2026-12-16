"""Synthetic PDF export checks, including a real 24-bit SHA-256 collision."""
import hashlib
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from pypdf import PdfReader
from PySide6.QtWidgets import QApplication, QFileDialog

from app.models.data_models import GCDData
from app.services.pdf_report_service import CasePresentationPdfService as Service
from app.services.session_organizer import organize_session_directory
from app.ui.dialogs.pdf_export import choose_report_path
from app.ui.pages.dashboard_page import DashboardPage
from app.utils.pdf_paths import ask_pdf_filename, choose_pdf_path, pdf_output_path, report_filename


def test_natural_order_duplicate_ids_and_selection_hash():
    ids = ["R10", "L10", "L2", "R2", "L1", "L1"]
    digest = hashlib.sha256(b'["L1","L2","L10","R2","R10"]').hexdigest()[:6]
    name = f"Test_123_2026-10-18_2_3L_2R_{digest}.pdf"
    for selection in (ids, reversed(ids), set(ids)):
        assert report_filename("Test_123", "2026-10-18_2", selection) == name
    assert report_filename("Test_123", "2026-10-18_2", ["L1", "L3", "L10", "R2", "R10"]) != name


@pytest.mark.parametrize("ids,counts", [
    (["L1", "L3", "L5", "L9"], "4L_0R"),
    (["R1", "R2", "R3"], "0L_3R"),
    ([f"{s}{i}" for s in "LR" for i in range(1, 6)], "5L_5R"),
    ([f"L{i}" for i in range(1, 101)], "100L_0R"),
])
def test_compact_names_and_windows_identifiers(ids, counts):
    name = report_filename('Test:*/?<>|\\." ', "CON", ids)
    assert not set('<>:"/\\|?*').intersection(name)
    assert f"__CON_{counts}_" in name
    assert len(name.split(counts)[-1]) == len("_abcdef.pdf")
    assert name.endswith(".pdf")


def test_collision_keeps_both_reports_and_dashboard_shows_latest(tmp_path):
    app = QApplication.instance() or QApplication([])
    session = tmp_path / "Patient_123" / "2026-10-18_2"
    session.mkdir(parents=True)
    one = "L1 L2 L3 L7 R2 R3 R4".split()
    two = "L1 L2 L5 L6 R1 R5 R7".split()
    data = GCDData(variable_names=["LeftSpeed", "RightSpeed"], variable_data=[[1.1], [1.0]])
    trials = dict.fromkeys(one + two, data)
    first = Path(Service.generate_report(session, trials_data=trials, selected_trials=one))
    original = first.read_bytes()
    second = Path(Service.generate_report(session, trials_data=trials, selected_trials=two))
    assert first == session / "Reports" / "Patient_123_2026-10-18_2_4L_3R_d46092.pdf"
    assert second == first.with_stem(first.stem + "_2")
    assert first.read_bytes() == original
    assert "Left (L1, L2, L3, L7)" in PdfReader(first).pages[0].extract_text()
    assert "Left (L1, L2, L5, L6)" in PdfReader(second).pages[0].extract_text()
    assert pdf_output_path(first) == first.with_stem(first.stem + "_3")
    dashboard = DashboardPage()
    dashboard.set_output_directory(str(session))
    dashboard.report_exported(str(session), str(second))
    assert dashboard.report_card._value_label.text().replace("\u200b", "") == second.name
    assert dashboard.report_card.toolTip() == str(second)
    assert dashboard.report_card._subtext_label.text() == datetime.fromtimestamp(
        second.stat().st_mtime).strftime("Saved %d %b %Y, %H:%M")
    dashboard.close()


def test_large_selection_is_printed_and_uses_only_loaded_trials(tmp_path):
    session = tmp_path / "Test" / "Session"
    session.mkdir(parents=True)
    keys = [f"{side}{n}" for side in "LR" for n in range(1, 26)]
    data = GCDData(variable_names=["LeftSpeed", "RightSpeed"], variable_data=[[1.1], [1.0]])
    trials = dict.fromkeys(keys + ["R99"], data)
    path = Path(Service.generate_report(session, trials_data=trials, selected_trials=keys + ["L1", "R88"]))
    assert path.name == report_filename("Test", "Session", keys)
    pages = PdfReader(path).pages
    text = "\n".join(page.extract_text() for page in pages[4:])
    assert all(key in text.split() for key in keys)
    assert "R99" not in text and "R88" not in text
    assert len(pages) > 6


def test_actual_dynamic_files_and_save_dialog(tmp_path, monkeypatch):
    session = tmp_path / "Test" / "Visit"
    session.mkdir(parents=True)
    for name in ["Dynamic 1", "Dynamic 10", "D11", "TD_Run_Ave", "Static 1"]:
        (session / (name + ".GCD")).write_text("!LeftSpeed\n1.2\n")
    trials = Service.load_session_trials(session)
    assert set(trials) == {"L1", "R1", "L10", "R10", "L11", "R11"}
    assert trials["L1"].file_path.endswith("Dynamic 1.GCD")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda parent, title, path, filt: (path, filt))
    assert Path(choose_report_path(None, session, trials)) == (
        session / "Reports" / report_filename("Test", "Visit", trials))


def test_long_unicode_path_rechecks_collisions_and_manual_choices(tmp_path):
    folder = tmp_path / ("s" * (218 - len(str(tmp_path))))
    folder.mkdir()
    name = report_filename("A😀" * 100, "Visit", ["L1", "R2"])
    requested = folder / name
    first = pdf_output_path(requested)
    first.write_bytes(b"prior")
    second = Path(choose_pdf_path(tmp_path / "short.pdf", lambda _: str(requested), pytest.fail))
    assert first != second and first.read_bytes() == b"prior"
    for path in (first, second):
        assert path.parent == folder and path.suffix == ".pdf"
        assert len(str(path).encode("utf-16-le")) // 2 < 260
        assert len(path.name.encode("utf-16-le")) // 2 < 255
        assert name[-17:-4] in path.name
    dialog = Mock()
    dialog.asksaveasfilename.return_value = str(requested)
    assert ask_pdf_filename(folder, name, "Save", dialog, Mock()) == str(second)
    assert dialog.asksaveasfilename.call_args.kwargs["initialfile"] == second.name


def test_real_pdf_in_deep_session_folder(tmp_path):
    patient = "Patient" + "x" * 40
    visit = "Visit" + "y" * (205 - len(str(tmp_path / patient / "Visit")))
    session = tmp_path / patient / visit
    session.mkdir(parents=True)
    data = GCDData(variable_names=["RightSpeed"], variable_data=[[1.0]])
    report = Path(Service.generate_report(session, trials_data={"R10": data}))
    assert report.parent == session / "Reports"
    assert len(str(report).encode("utf-16-le")) // 2 < 260
    assert report.name.startswith("Patient") and "_Visit" in report.name
    assert report.name.endswith(report_filename(patient, visit, ["R10"])[-17:])
    assert "Right (R10)" in PdfReader(report).pages[0].extract_text()


def test_impossible_folder_requests_another_location_and_allows_cancel(tmp_path):
    too_deep = tmp_path / ("a" * 130) / ("b" * 130) / "Report.pdf"
    with pytest.raises(ValueError, match="shorter folder"):
        pdf_output_path(too_deep)
    warn = Mock()
    assert not choose_pdf_path(tmp_path / "report.pdf", Mock(side_effect=[str(too_deep), ""]), warn)
    warn.assert_called_once()


def test_organizing_a_report_preserves_existing_file(tmp_path):
    name = report_filename("Patient", "Visit", ["R1"])
    old = tmp_path / "Reports" / name
    old.parent.mkdir()
    old.write_bytes(b"old")
    (tmp_path / name).write_bytes(b"new")
    result = organize_session_directory(tmp_path)
    assert old.read_bytes() == b"old"
    assert (old.parent / result["reports"][0]).read_bytes() == b"new"


def test_interrupted_export_does_not_leave_an_incomplete_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(Service, "_create_plot_page", Mock(side_effect=RuntimeError("render failed")))
    with pytest.raises(RuntimeError, match="render failed"):
        Service.generate_report(tmp_path, trials_data={"R1": GCDData(variable_names=["RightSpeed"])})
    assert not list((tmp_path / "Reports").glob("*.pdf"))
