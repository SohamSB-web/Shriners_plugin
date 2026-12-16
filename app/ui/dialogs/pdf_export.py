"""Save dialog shared by Dynamic Analysis and Case Presentation."""
from PySide6.QtWidgets import QFileDialog, QMessageBox

from app.services.session_organizer import get_reports_dir
from app.utils.pdf_paths import choose_pdf_path, report_filename


def choose_report_path(parent, session_dir, trial_ids):
    session_dir = session_dir.resolve()
    default_name = report_filename(session_dir.parent.name, session_dir.name, trial_ids)
    folder = get_reports_dir(session_dir, create=False)

    def ask(suggestion):
        return QFileDialog.getSaveFileName(
            parent, "Save Clinical Case Presentation PDF", suggestion,
            "PDF Files (*.pdf);;All Files (*.*)",
        )[0]

    def warn(message):
        QMessageBox.warning(parent, "PDF Export", message)

    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        warn("Could not create the Reports folder. Please choose another location.")
        return choose_pdf_path("Report.pdf", ask, warn)
    return choose_pdf_path(folder / default_name, ask, warn)
