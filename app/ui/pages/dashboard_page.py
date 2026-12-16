# -*- coding: utf-8 -*-
"""Dashboard Page — live overview of the current app session.

Everything shown here is held in memory for this run of the application only:
it starts empty at launch and is discarded when the app closes, so each
``python app.py`` starts a fresh session overview.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import List, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.ui.theme.design_tokens import (
    FONT_SIZE_H2,
    SPACE_LG,
    SPACE_MD,
    SPACE_XL,
)
from app.ui.widgets.components import MetricCard, SectionCard, StatusIndicator
from app.ui.widgets.smooth_scroll import apply_smooth_scroll

_MAX_ACTIVITY = 12

# Processing / calibration states -> StatusIndicator colours
_STATUS_DOT = {
    "running": "processing",
    "complete": "success",
    "warning": "warning",
    "error": "error",
    "idle": "idle",
}


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


class DashboardPage(QScrollArea):
    """Main dashboard with live summary cards for the current app session."""

    navigate_to = Signal(str)  # emits page name

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self._smooth_scroll = apply_smooth_scroll(self)

        self._started = datetime.now()
        self._activity: List[Tuple[str, str]] = []
        self._reports: List[str] = []
        self._session_dir = ""
        self._dynamic_total = 0
        self._dynamic_processed = 0
        self._presented_left = 0
        self._presented_right = 0
        self._calibration = ("idle", "Not run this session")

        container = QWidget()
        self.setWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(SPACE_XL, SPACE_XL, SPACE_XL, SPACE_XL)
        layout.setSpacing(SPACE_LG)

        header = QLabel("Dashboard")
        header.setObjectName("headerTitle")
        header.setStyleSheet(f"font-size: {FONT_SIZE_H2}px; font-weight: 700;")
        layout.addWidget(header)

        self._subtitle = QLabel(
            f"Current session started {self._started.strftime('%d %b %Y, %H:%M')} — "
            "this overview resets when the application is closed."
        )
        self._subtitle.setObjectName("captionLabel")
        layout.addWidget(self._subtitle)

        # ── Row 1: Patient · Session · Trials ───────────────────────
        row1 = QGridLayout()
        row1.setSpacing(SPACE_MD)

        self.patient_card = self._card("Current Patient", "—", "No patient loaded", "patients.svg", "patients")
        row1.addWidget(self.patient_card, 0, 0)
        self.session_card = self._card("Active Session", "—", "No session selected", "folder.svg", "patients")
        row1.addWidget(self.session_card, 0, 1)
        self.trials_card = self._card("Trials", "0", "No dynamic trials loaded", "dynamic_analysis.svg",
                                      "dynamic_analysis")
        row1.addWidget(self.trials_card, 0, 2)
        layout.addLayout(row1)

        # ── Row 2: Processing · Analysis · Reports ──────────────────
        row2 = QGridLayout()
        row2.setSpacing(SPACE_MD)

        self.processing_card = self._card("Processing", "Idle", "No processing run this session", "settings.svg",
                                          "dynamic_analysis")
        row2.addWidget(self.processing_card, 0, 0)
        self.analysis_card = self._card("Analysis", "—", "No case presentation opened", "chart.svg",
                                        "case_presentation")
        row2.addWidget(self.analysis_card, 0, 1)
        self.report_card = self._card("Reports", "0", "No reports generated this session", "file_text.svg",
                                      "case_presentation")
        row2.addWidget(self.report_card, 0, 2)
        layout.addLayout(row2)

        # ── Row 3: QTM · System status ──────────────────────────────
        row3 = QGridLayout()
        row3.setSpacing(SPACE_MD)

        self.qtm_card = self._card("QTM Connection", "Disconnected", "gRPC port 50051", "qtm_bridge.svg", "qtm")
        row3.addWidget(self.qtm_card, 0, 0)

        status_card = SectionCard("System Status")
        self.qtm_status = StatusIndicator("disconnected", "QTM: Disconnected")
        status_card.add_widget(self.qtm_status)
        self.calibration_status = StatusIndicator("idle", "Static calibration: Not run")
        status_card.add_widget(self.calibration_status)
        self.processing_status = StatusIndicator("idle", "Processing: Idle")
        status_card.add_widget(self.processing_status)
        row3.addWidget(status_card, 0, 1, 1, 2)
        layout.addLayout(row3)

        # ── Row 4: Session activity log ─────────────────────────────
        activity_card = SectionCard("Session Activity")
        self._activity_box = QVBoxLayout()
        self._activity_box.setSpacing(4)
        activity_card.add_layout(self._activity_box)
        self._activity_empty = QLabel("Nothing yet — actions taken in this session will appear here.")
        self._activity_empty.setObjectName("captionLabel")
        self._activity_box.addWidget(self._activity_empty)
        self._activity_labels: List[QLabel] = []
        layout.addWidget(activity_card)

        layout.addStretch()

    def _card(self, title: str, value: str, subtext: str, icon: str, target: str) -> MetricCard:
        card = MetricCard(title=title, value=value, subtext=subtext, icon_name=icon)
        card._subtext_label.setWordWrap(True)
        card.clicked.connect(lambda t=target: self.navigate_to.emit(t))
        return card

    # ── Activity log ────────────────────────────────────────────────

    def log_activity(self, text: str) -> None:
        if not text:
            return
        if self._activity and self._activity[0][1] == text:
            return  # identical consecutive event (e.g. a re-render)
        self._activity.insert(0, (_now(), text))
        del self._activity[_MAX_ACTIVITY:]
        self._activity_empty.setVisible(False)
        while len(self._activity_labels) < len(self._activity):
            lbl = QLabel()
            lbl.setObjectName("captionLabel")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self._activity_box.addWidget(lbl)
            self._activity_labels.append(lbl)
        for lbl, (stamp, msg) in zip(self._activity_labels, self._activity):
            lbl.setText(f"{stamp}   {msg}")

    # ── Public update methods ───────────────────────────────────────

    def update_patient(self, mrn: str) -> None:
        self.patient_card.set_value(mrn if mrn else "—")
        self.patient_card.set_subtext(f"Selected at {_now()}" if mrn else "No patient loaded")
        if mrn:
            self.log_activity(f"Patient selected: {mrn}")

    def update_session(self, directory: str, date: str = "") -> None:
        if not directory:
            return
        directory = os.path.dirname(directory) if directory.lower().endswith(".xml") else directory
        if os.path.normcase(directory) == os.path.normcase(self._session_dir):
            return
        self._session_dir = directory
        self._dynamic_total = self._dynamic_processed = 0
        self._presented_left = self._presented_right = 0
        self.session_card.set_value(os.path.basename(directory.rstrip("\\/")) or "—")
        patient = os.path.basename(os.path.dirname(directory.rstrip("\\/")))
        self.session_card.set_subtext(date or (f"Patient folder: {patient}" if patient else "Session loaded"))
        self._refresh_trials()
        self.log_activity(f"Session opened: {os.path.basename(directory.rstrip(chr(92) + '/'))}")

    def update_calibration(self, state: str, detail: str) -> None:
        self._calibration = (state, detail)
        label = {"running": "Running", "complete": "Complete", "error": "Failed"}.get(state, state.title())
        self.calibration_status.set_status(_STATUS_DOT.get(state, "idle"), f"Static calibration: {label}")
        if state == "running":
            self.processing_card.set_value("Running")
            self.processing_card.set_subtext(detail)
        elif state in ("complete", "error"):
            self.processing_card.set_value("Calibrated" if state == "complete" else "Error")
            self.processing_card.set_subtext(detail)
        self.log_activity(detail)

    def update_dynamic_trials(self, session_dir: str, total: int, processed: int) -> None:
        if session_dir:
            self.update_session(session_dir)
        self._dynamic_total = total
        self._dynamic_processed = processed
        self._refresh_trials()

    def update_presentation(self, session_dir: str, left: int, right: int) -> None:
        if session_dir:
            self.update_session(session_dir)
        self._presented_left, self._presented_right = left, right
        self._refresh_trials()
        self.log_activity(f"Case presentation opened ({left} left / {right} right trials)")

    def _refresh_trials(self) -> None:
        if self._dynamic_total:
            self.trials_card.set_value(f"{self._dynamic_processed} / {self._dynamic_total}")
            sub = f"{self._dynamic_processed} of {self._dynamic_total} dynamic trials processed (GCD)"
        elif self._presented_left or self._presented_right:
            self.trials_card.set_value(str(self._presented_left + self._presented_right))
            sub = "Trials in case presentation"
        else:
            self.trials_card.set_value("0")
            sub = "No dynamic trials loaded"
        if self._presented_left or self._presented_right:
            sub += f"\nPresented — Left: {self._presented_left}  |  Right: {self._presented_right}"
        self.trials_card.set_subtext(sub)

    # Backwards compatible API
    def update_trials(self, left_count: int, right_count: int) -> None:
        self.update_presentation("", left_count, right_count)

    def update_processing(self, state: str, detail: str) -> None:
        title = {"running": "Running", "complete": "Complete", "warning": "Completed with errors",
                 "error": "Failed", "idle": "Idle"}.get(state, state.title())
        self.processing_card.set_value(title)
        self.processing_card.set_subtext(detail or "—")
        self.processing_status.set_status(_STATUS_DOT.get(state, "idle"), f"Processing: {title}")
        if state == "running":
            self.log_activity(detail)
        else:
            self.log_activity(f"{title}: {detail}" if detail else f"Processing: {title}")

    def update_processing_status(self, status: str) -> None:
        self.update_processing(status, "")

    def update_analysis_view(self, category: str, side: str) -> None:
        self.analysis_card.set_value(category or "—")
        self.analysis_card.set_subtext(f"{side} — viewed at {_now()}")

    def add_report(self, pdf_path: str) -> None:
        self._reports.append(pdf_path)
        self.report_card.set_value(str(len(self._reports)))
        self.report_card.set_subtext(f"Last: {os.path.basename(pdf_path)}")
        self.log_activity(f"Report exported: {os.path.basename(pdf_path)}")

    def update_qtm_status(self, connected: bool) -> None:
        if connected:
            self.qtm_card.set_value("Connected")
            self.qtm_status.set_status("connected", "QTM: Connected")
        else:
            self.qtm_card.set_value("Disconnected")
            self.qtm_status.set_status("disconnected", "QTM: Disconnected")
        if getattr(self, "_qtm_connected", False) != connected:
            self.log_activity("QTM connected" if connected else "QTM disconnected")
        self._qtm_connected = connected

    def apply_theme(self, palette=None, dark: bool = False) -> None:
        """Update dashboard metric cards for theme change."""
        self._is_dark = dark
        for card in (
            self.patient_card,
            self.session_card,
            self.trials_card,
            self.processing_card,
            self.analysis_card,
            self.report_card,
            self.qtm_card,
        ):
            card.apply_theme(palette, dark)
