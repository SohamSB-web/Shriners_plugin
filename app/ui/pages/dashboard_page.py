# -*- coding: utf-8 -*-
"""Dashboard Page — overview cards for patient, session, processing, analysis."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.services.qtm_metadata_service import list_dynamic_trial_files
from app.services.session_organizer import find_all_gcd_files, get_reports_dir
from app.ui.theme.design_tokens import (
    FONT_SIZE_H2,
    FONT_SIZE_H3,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
)
from app.ui.widgets.components import MetricCard, SectionCard, StatusIndicator
from app.ui.widgets.smooth_scroll import apply_smooth_scroll


class DashboardPage(QScrollArea):
    """Main dashboard with summary cards."""

    navigate_to = Signal(str)  # emits page name

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self._smooth_scroll = apply_smooth_scroll(self)
        self._output_dir = None
        self._latest_pdf = None
        self._exports = {}

        container = QWidget()
        self.setWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        layout.setSpacing(SPACE_LG)

        # Page header
        header = QLabel("Dashboard")
        header.setObjectName("headerTitle")
        header.setStyleSheet(f"font-size: {FONT_SIZE_H2}px; font-weight: 700;")
        layout.addWidget(header)

        subtitle = QLabel("Shriners Motion Analysis Center — Clinical Workstation")
        subtitle.setObjectName("captionLabel")
        layout.addWidget(subtitle)

        # ── Top row: Patient + Session ──────────────────────────────
        row1 = QGridLayout()
        row1.setSpacing(SPACE_MD)

        self.patient_card = MetricCard(
            title="Current Patient", value="No patient selected", subtext="Click to select a patient →",
            icon_name="patients.svg",
        )
        self.patient_card.clicked.connect(lambda: self.navigate_to.emit("patients"))
        row1.addWidget(self.patient_card, 0, 0)

        self.session_card = MetricCard(
            title="Active Session", value="—", subtext="No session selected",
            icon_name="folder.svg",
        )
        self._session_page = "static_analysis"
        self.session_card.clicked.connect(lambda: self.navigate_to.emit(self._session_page))
        row1.addWidget(self.session_card, 0, 1)

        self.trials_card = MetricCard(
            title="Trials Loaded", value="0", subtext="Dynamic trials",
            icon_name="dynamic_analysis.svg",
        )
        self.trials_card.clicked.connect(lambda: self.navigate_to.emit(self._session_page))
        row1.addWidget(self.trials_card, 0, 2)

        layout.addLayout(row1)

        # ── Second row: Processing + Analysis ───────────────────────
        row2 = QGridLayout()
        row2.setSpacing(SPACE_MD)

        self.processing_card = MetricCard(
            title="Processing", value="Idle", subtext="No active processing",
            icon_name="settings.svg",
        )
        self.processing_card.clicked.connect(lambda: self.navigate_to.emit("dynamic_analysis"))
        row2.addWidget(self.processing_card, 0, 0)

        self.analysis_card = MetricCard(
            title="Analysis", value="—", subtext="No session selected",
            icon_name="chart.svg",
        )
        self.analysis_card.clicked.connect(lambda: self.navigate_to.emit(
            "dynamic_analysis" if self._session_page == "dynamic_analysis" else "patients"))
        row2.addWidget(self.analysis_card, 0, 1)

        self.report_card = MetricCard(
            title="Reports", value="No reports yet", subtext="Session PDFs",
            icon_name="file_text.svg",
        )
        self.report_card.clicked.connect(self._open_report)
        self.report_card._value_label.setTextFormat(Qt.PlainText)
        self.report_card._value_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.report_card._value_label.setWordWrap(True)
        self.report_card._value_label.setStyleSheet("font-size: 14px;")
        for column in range(3):
            row2.setColumnStretch(column, 1)
        row2.addWidget(self.report_card, 0, 2)

        layout.addLayout(row2)

        # ── Third row: QTM + System Status ──────────────────────────
        row3 = QGridLayout()
        row3.setSpacing(SPACE_MD)

        self.qtm_card = MetricCard(
            title="QTM Connection", value="Disconnected",
            subtext="gRPC port 50051",
            icon_name="qtm_bridge.svg",
        )
        self.qtm_card.clicked.connect(lambda: self.navigate_to.emit("qtm"))
        row3.addWidget(self.qtm_card, 0, 0)

        # Quick status section
        status_card = SectionCard("System Status")
        self.qtm_status = StatusIndicator("disconnected", "QTM: Disconnected")
        status_card.add_widget(self.qtm_status)
        self.processing_status = StatusIndicator("idle", "Processing: Idle")
        status_card.add_widget(self.processing_status)
        row3.addWidget(status_card, 0, 1, 1, 2)

        layout.addLayout(row3)
        layout.addStretch()

    # ── Public update methods ───────────────────────────────────────

    def update_patient(self, mrn: str) -> None:
        self.patient_card.set_value(mrn or "No patient selected")
        self.patient_card.set_subtext(f"MRN: {mrn}" if mrn else "Click to select a patient →")

    @Slot(str)
    def update_session(self, directory: str, *, static_complete: bool = False, stage: str = "") -> None:
        self._session_page = "static_analysis" if static_complete or stage or not directory else "dynamic_analysis"
        stage = stage or ("Static calibration complete" if static_complete else "Dynamic Analysis")
        self.session_card.set_value(Path(directory).name if directory else "—")
        self.session_card.setToolTip(directory)
        self.session_card.set_subtext(stage if directory else "No session selected")
        self.trials_card.set_value("…" if directory else "0")
        self.trials_card.set_subtext("Loading dynamic trials" if directory else "Dynamic trials")
        self.set_output_directory(directory)

    def set_output_directory(self, directory: str) -> None:
        self._output_dir = Path(directory).resolve() if directory else None
        self.refresh_outputs()

    @Slot()
    def refresh_outputs(self) -> None:
        folder = self._output_dir
        self._latest_pdf = None
        self.report_card.setToolTip("")
        self.report_card.set_value("No reports yet")
        self.report_card.set_subtext("Session PDFs")
        self.analysis_card.set_value("—")
        self.analysis_card.set_subtext("No session selected")
        if not folder:
            return
        try:
            trials = {p.stem.casefold() for p in list_dynamic_trial_files(folder)}
            results = {p.stem.casefold() for p in find_all_gcd_files(folder) if p.stat().st_size}
            if trials:
                self.analysis_card.set_value(f"{len(trials & results)} of {len(trials)} processed")
                self.analysis_card.set_subtext("Dynamic trials with GCD results")
            else:
                self.analysis_card.set_subtext("No dynamic trials")
        except OSError:
            self.analysis_card.set_subtext("Unable to read trial results")

        try:
            reports = get_reports_dir(folder, create=False)
            candidates = list(reports.glob("*.pdf"))
            if folder in self._exports:
                candidates.append(self._exports[folder])
            files = []
            for path in candidates:
                if path.suffix.lower() == ".pdf" and path.is_file():
                    info = path.stat()
                    if info.st_size:
                        files.append((info.st_mtime_ns, path == self._exports.get(folder), path))
            if files:
                modified_ns, _, self._latest_pdf = max(files)
                modified = modified_ns / 1_000_000_000
                # Qt won't wrap an underscore-separated name on its own. Add
                # display-only break opportunities without changing the path.
                name = re.sub(r"[^_]{16}|_", r"\g<0>" + "\u200b", self._latest_pdf.name)
                self.report_card.set_value(name)
                self.report_card.setToolTip(str(self._latest_pdf))
                self.report_card.set_subtext(datetime.fromtimestamp(modified).strftime("Saved %d %b %Y, %H:%M"))
        except OSError:
            self.report_card.set_value("Reports unavailable")

    @Slot(str, str)
    def report_exported(self, directory: str, filename: str) -> None:
        folder = Path(directory).resolve()
        self._exports[folder] = Path(filename).resolve()
        if folder == self._output_dir:
            self.refresh_outputs()

    def _open_report(self) -> None:
        from app.services.pdf_report_service import CasePresentationPdfService
        if self._latest_pdf and self._latest_pdf.is_file():
            CasePresentationPdfService.open_pdf(self._latest_pdf)
        else:
            self.navigate_to.emit("patients")

    @Slot(int)
    def update_trials(self, count: int) -> None:
        self.trials_card.set_value(str(count) if count >= 0 else "—")
        self.trials_card.set_subtext("Dynamic trials" if count >= 0 else "Unable to load dynamic trials")

    def update_qtm_status(self, connected: bool) -> None:
        if connected:
            self.qtm_card.set_value("Connected")
            self.qtm_status.set_status("connected", "QTM: Connected")
        else:
            self.qtm_card.set_value("Disconnected")
            self.qtm_status.set_status("disconnected", "QTM: Disconnected")

    @Slot(str, str)
    def update_processing_status(self, task: str, filename: str) -> None:
        if filename:
            detail = "Labeling gait events" if task == "auto_event" else "Dynamic gait analysis"
            value, status = filename, "Running"
        elif task == "queued":
            value, status, detail = "Queued", "Queued", "Preparing next trial"
        else:
            value, status, detail = "Idle", "Idle", "No active processing"
        self.processing_card.set_value(value)
        self.processing_card.set_subtext(detail)
        self.processing_card.setToolTip(filename)
        self.processing_status.set_status("processing" if task else "idle", f"Processing: {status}")

    def apply_theme(self, palette=None, dark: bool = False) -> None:
        """Update dashboard metric cards for theme change."""
        self._is_dark = dark
        cards = [
            self.patient_card,
            self.session_card,
            self.trials_card,
            self.processing_card,
            self.analysis_card,
            self.report_card,
            self.qtm_card,
        ]
        for card in cards:
            card.apply_theme(palette, dark)

