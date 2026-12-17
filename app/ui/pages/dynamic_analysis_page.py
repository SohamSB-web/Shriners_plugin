# -*- coding: utf-8 -*-
"""
Dynamic Analysis GUI — Redesigned in PySide6 for Shriners Gait Analysis.

Provides a clean, data-oriented clinical workstation interface for dynamic gait trials:
- Patient & Session metadata card
- Modern selectable trial rows (TrialRowWidget) for Left/Right trials
- Processing options (Kinematics, Kinetics, EMG, Muscle Data, GDI, Foot Model)
- Compact, non-blocking real-time processing panel with per-trial status
- Seamless navigation to MAC Case Presentation once trials are processed.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal, QTimer, QFileSystemWatcher
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.data_models import ProcessingStatus
from app.services.event_store import EventStore
from app.services.event_service import (
    gcd_is_outdated,
    get_session_events_summary,
    load_trial_events,
    send_events_to_qtm,
    trial_names_match,
)
from app.services.event_sync_service import sync_qtm_events_to_session
from app.services.force_plate_detection import detect_plate_sides
from app.services.qtm_metadata_service import get_session_dynamic_trials
from app.services.pdf_report_service import CasePresentationPdfService
from app.ui.dialogs.pdf_export import choose_report_path
from app.services.processing_service import GaitProcessingService
from app.ui.dialogs.event_details_dialog import EventDetailsDialog
from app.ui.theme.design_tokens import (
    DARK_PALETTE,
    FONT_FAMILY,
    FONT_FAMILY_MONO,
    FONT_SIZE_BODY,
    FONT_SIZE_CAPTION,
    FONT_SIZE_H2,
    FONT_SIZE_H3,
    FONT_SIZE_SMALL,
    FONT_WEIGHT_BOLD,
    FONT_WEIGHT_MEDIUM,
    FONT_WEIGHT_SEMIBOLD,
    RADIUS_MD,
    RADIUS_SM,
    SPACE_LG,
    SPACE_MD,
    SPACE_SM,
    SPACE_XL,
    SPACE_XS,
    LIGHT_PALETTE,
)
from app.ui.widgets.force_plate_dialog import ForcePlateConfigDialog
from app.ui.widgets.trial_row import TrialRowWidget

logger = logging.getLogger(__name__)

# (events labeled, trial's own GCD on disk) -> displayed trial status
TRIAL_STATUS = {
    (False, False): "PENDING",
    (True, False): "EVENTS LABELED",
    (True, True): "COMPLETE",
    (False, True): "REVIEW REQUIRED",
}
GCD_OUTDATED = "REVIEW REQUIRED"  # events changed since the trial's GCD was generated
GCD_OUTDATED_HINT = "Events changed since the GCD was generated. Process the trial again to update its results."


class DynamicAnalysisPage(QScrollArea):
    """
    Minimal, premium scientific dynamic trials processing workspace.
    """

    proceed_to_patients = Signal(str)      # session_path -> navigates to Patients & Sessions
    proceed_to_presentation = Signal(str)  # session_path (backward-compat)
    session_changed = Signal(str)  # session directory, empty when cleared
    trials_loaded = Signal(int)
    processing_changed = Signal(str, str)  # task, filename
    report_exported = Signal(str, str)
    results_changed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.NoFrame)
        self.setObjectName("dynamicAnalysisPage")

        self._session_path: str = ""
        self._patient_mrn: str = "MRN --"
        self._session_date: str = "--"
        self._trial_rows: Dict[str, TrialRowWidget] = {}
        self._trial_metadata: Dict[str, dict] = {}
        self._force_plate_configs: Dict[str, dict] = {}
        self._fp_mismatches: Dict[str, str] = {}
        self._processing_queue: List[Tuple[str, str]] = []  # List of (task_type, filename)
        self._current_task_type: str = "dynamic"
        self._current_processing_file: str = ""
        self._analysis_generation = 0
        self._loading_trials = False
        self._processing_slots = []
        self._last_completion_message: str = ""
        self._processed_success_count: int = 0
        self._processed_error_count: int = 0
        self._failed_trials: List[str] = []
        self._running_status: Dict[str, str] = {}  # trial -> PROCESSING / LABELING while its job runs
        self._failure_facts: Dict[str, tuple] = {}  # trial -> its events/GCD as they were when it failed
        self._failure_reasons: Dict[str, str] = {}
        self._replace_events: set[str] = set()  # trials whose saved events a confirmed re-run may replace
        self._facts_at_start: tuple = ()  # facts of the trial being processed, when its job started
        self._auto_label_results: List[Tuple[bool, str]] = []  # (succeeded, message) per trial of this run

        # Processing service
        self._service = GaitProcessingService()


        # Watches the session's own files only. QTM events are imported solely by "Sync from QTM".
        self._fs_watcher = QFileSystemWatcher(self)
        self._fs_watcher.fileChanged.connect(self._on_fs_file_changed)
        self._fs_watcher.directoryChanged.connect(self._on_fs_directory_changed)

        # Coalesces bursts of directory notifications into one status check.
        self._status_refresh_timer = QTimer(self)
        self._status_refresh_timer.setSingleShot(True)
        self._status_refresh_timer.setInterval(250)
        self._status_refresh_timer.timeout.connect(self._refresh_trial_statuses)
        QApplication.instance().applicationStateChanged.connect(self._on_application_state_changed)

        self._init_ui()
        from app.ui.widgets.smooth_scroll import apply_smooth_scroll
        self._smooth_scroll = apply_smooth_scroll(self)

    @staticmethod
    def _create_tinted_icon(svg_path: Path, stroke_color: str, size: int = 16) -> QIcon:
        try:
            import re
            from PySide6.QtSvg import QSvgRenderer
            from PySide6.QtCore import QByteArray, Qt
            from PySide6.QtGui import QPixmap, QPainter

            raw = svg_path.read_text(encoding="utf-8")
            recolored = re.sub(r'stroke="[^"]*"', f'stroke="{stroke_color}"', raw)
            recolored = re.sub(r'fill="(?!none)[^"]*"', f'fill="{stroke_color}"', recolored)
            renderer = QSvgRenderer(QByteArray(recolored.encode("utf-8")))
            if not renderer.isValid():
                return QIcon(str(svg_path))
            pix = QPixmap(size * 2, size * 2)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            renderer.render(painter)
            painter.end()
            pix.setDevicePixelRatio(2.0)
            return QIcon(pix)
        except Exception:
            return QIcon(str(svg_path))

    def apply_theme(self, palette=None, dark: bool = False) -> None:
        """Update icons, badges, and rows for dark/light theme."""
        self._is_dark = dark
        pal = palette or (DARK_PALETTE if dark else LIGHT_PALETTE)
        icon_color = pal.accent if dark else pal.primary
        icons_dir = Path(__file__).resolve().parent.parent.parent.parent / "resources" / "icons"

        fp_icon_path = icons_dir / "force_plate.svg"
        if fp_icon_path.is_file():
            self._adj_fp_btn.setIcon(self._create_tinted_icon(fp_icon_path, icon_color, 16))

        ev_icon_path = icons_dir / "auto_event.svg"
        if ev_icon_path.is_file():
            self._auto_event_btn.setIcon(self._create_tinted_icon(ev_icon_path, icon_color, 16))
            self._auto_label_action_btn.setIcon(self._create_tinted_icon(ev_icon_path, icon_color, 16))

        refresh_icon_path = icons_dir / "refresh.svg"
        if hasattr(self, "_sync_qtm_btn") and refresh_icon_path.is_file():
            self._sync_qtm_btn.setIcon(self._create_tinted_icon(refresh_icon_path, icon_color, 16))

        # Propagate to all dynamic trial rows
        for row in getattr(self, "_trial_rows", {}).values():
            if hasattr(row, "apply_theme"):
                row.apply_theme(pal, dark)

        # Style standard pipeline modules for light/dark
        text_col = pal.text_secondary
        ind_bg = pal.primary
        ind_border = pal.accent if dark else pal.primary
        cb_style = (
            f"QCheckBox:disabled {{ color: {text_col}; }} "
            f"QCheckBox::indicator:disabled {{ background-color: {ind_bg}; border: 1.5px solid {ind_border}; border-radius: 3px; }}"
        )
        for cb in getattr(self, "_readonly_cbs", []):
            cb.setStyleSheet(cb_style)

        if hasattr(self, "_modules_sep"):
            self._modules_sep.setStyleSheet(
                f"background-color: {pal.border}; border: none; min-height: 1px; max-height: 1px; margin-top: 4px; margin-bottom: 4px;"
            )
        if hasattr(self, "_modules_title"):
            self._modules_title.setStyleSheet(
                f"color: {pal.text_muted}; text-transform: uppercase; letter-spacing: 0.5px;"
            )
        if hasattr(self, "_modules_note"):
            self._modules_note.setStyleSheet(
                f"color: {pal.text_muted}; font-style: italic;"
            )

    def _init_ui(self) -> None:
        container = QWidget()
        self.setWidget(container)

        self._main_layout = QVBoxLayout(container)
        self._main_layout.setContentsMargins(SPACE_XL * 2, SPACE_XL, SPACE_XL * 2, SPACE_XL * 2)
        self._main_layout.setSpacing(SPACE_LG)

        # ── Header ─────────────────────────────────────────────────────────
        header_layout = QVBoxLayout()
        header_layout.setSpacing(4)

        header_title = QLabel("DYNAMIC ANALYSIS")
        header_title.setObjectName("pageHeaderTitle")
        header_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_H2, QFont.Bold))
        header_layout.addWidget(header_title)

        header_sub = QLabel("Compute joint kinematics, kinetics, EMG, muscle dynamics, and GDI across walking trials")
        header_sub.setObjectName("pageHeaderSub")
        header_sub.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
        header_layout.addWidget(header_sub)

        self._main_layout.addLayout(header_layout)

        # ── Session Info Card ───────────────────────────────────────────────
        session_box = QFrame()
        session_box.setObjectName("card")
        session_layout = QHBoxLayout(session_box)
        session_layout.setSpacing(SPACE_XL)

        # Patient Info
        p_layout = QVBoxLayout()
        p_title = QLabel("PATIENT")
        p_title.setObjectName("cardSectionTitle")
        p_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        p_layout.addWidget(p_title)

        self._mrn_label = QLabel("MRN 002 (Shriners_test)")
        self._mrn_label.setObjectName("valueLabel")
        self._mrn_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, FONT_WEIGHT_SEMIBOLD))
        p_layout.addWidget(self._mrn_label)
        session_layout.addLayout(p_layout)

        # Date Info
        d_layout = QVBoxLayout()
        d_title = QLabel("SESSION DATE")
        d_title.setObjectName("cardSectionTitle")
        d_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        d_layout.addWidget(d_title)

        self._date_label = QLabel("2025-02-21 (Session 0003)")
        self._date_label.setObjectName("valueLabel")
        self._date_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
        d_layout.addWidget(self._date_label)
        session_layout.addLayout(d_layout)

        session_layout.addStretch()

        # Calibration status pill
        self._calib_status_label = QLabel("● Static Calibration Ready")
        self._calib_status_label.setObjectName("badge")
        self._calib_status_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_CAPTION, FONT_WEIGHT_MEDIUM))
        session_layout.addWidget(self._calib_status_label)

        self._main_layout.addWidget(session_box)

        # ── Dynamic Trials List ─────────────────────────────────────────────
        trials_section_header = QHBoxLayout()
        t_label = QLabel("DYNAMIC TRIALS")
        t_label.setObjectName("cardSectionTitle")
        t_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        trials_section_header.addWidget(t_label)

        # Force Plate Adjust button
        self._adj_fp_btn = QPushButton("  Adjust Force Plates…")
        self._adj_fp_btn.setObjectName("secondaryButton")
        fp_icon_path = Path(__file__).resolve().parent.parent.parent.parent / "resources" / "icons" / "force_plate.svg"
        if fp_icon_path.is_file():
            self._adj_fp_btn.setIcon(QIcon(str(fp_icon_path)))
        self._adj_fp_btn.setCursor(Qt.PointingHandCursor)
        self._adj_fp_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        self._adj_fp_btn.clicked.connect(self._on_open_force_plate_dialog)
        trials_section_header.addWidget(self._adj_fp_btn)

        self._fp_badge = QLabel("Force Plate: Ready (FP0)")
        self._fp_badge.setObjectName("badge")
        self._fp_badge.setFont(QFont(FONT_FAMILY, FONT_SIZE_CAPTION))
        trials_section_header.addWidget(self._fp_badge)

        # Auto Event Labeling Quick Button
        self._auto_event_btn = QPushButton("  Auto-Label Events…")
        self._auto_event_btn.setObjectName("secondaryButton")
        ev_icon_path = Path(__file__).resolve().parent.parent.parent.parent / "resources" / "icons" / "auto_event.svg"
        if ev_icon_path.is_file():
            self._auto_event_btn.setIcon(QIcon(str(ev_icon_path)))
        self._auto_event_btn.setCursor(Qt.PointingHandCursor)
        self._auto_event_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        self._auto_event_btn.setToolTip("Auto-detect and label gait events (Heel Strikes & Toe Offs) on selected dynamic trials")
        self._auto_event_btn.clicked.connect(self._on_auto_label_clicked)
        trials_section_header.addWidget(self._auto_event_btn)

        # Sync from QTM Button
        self._sync_qtm_btn = QPushButton("  Sync from QTM")
        self._sync_qtm_btn.setObjectName("secondaryButton")
        refresh_icon_path = Path(__file__).resolve().parent.parent.parent.parent / "resources" / "icons" / "refresh.svg"
        if refresh_icon_path.is_file():
            self._sync_qtm_btn.setIcon(QIcon(str(refresh_icon_path)))
        self._sync_qtm_btn.setCursor(Qt.PointingHandCursor)
        self._sync_qtm_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        self._sync_qtm_btn.setToolTip("Import the events, including deletions, of the trial currently open in QTM. QTM edits are never imported automatically.")
        self._sync_qtm_btn.clicked.connect(self._on_sync_from_qtm_clicked)
        trials_section_header.addWidget(self._sync_qtm_btn)

        # Events summary badge
        self._events_badge = QLabel("Events: Ready")
        self._events_badge.setObjectName("badge")
        self._events_badge.setFont(QFont(FONT_FAMILY, FONT_SIZE_CAPTION))
        trials_section_header.addWidget(self._events_badge)

        trials_section_header.addStretch()

        # Select all / Deselect all
        sel_all_btn = QPushButton("Select All")
        sel_all_btn.setObjectName("ghostButton")
        sel_all_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL))
        sel_all_btn.clicked.connect(self._select_all_trials)
        trials_section_header.addWidget(sel_all_btn)

        desel_btn = QPushButton("Deselect")
        desel_btn.setObjectName("ghostButton")
        desel_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL))
        desel_btn.clicked.connect(self._deselect_all_trials)
        trials_section_header.addWidget(desel_btn)

        self._main_layout.addLayout(trials_section_header)

        self._trial_load_panel = QFrame()
        self._trial_load_panel.setObjectName("card")
        load_layout = QVBoxLayout(self._trial_load_panel)
        self._trial_load_label = QLabel("Loading dynamic files…")
        self._trial_load_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
        load_layout.addWidget(self._trial_load_label)
        self._trial_load_bar = QProgressBar()
        self._trial_load_bar.setRange(0, 0)
        self._trial_load_bar.setFixedHeight(8)
        self._trial_load_bar.setTextVisible(False)
        self._trial_load_bar.setAccessibleName("Dynamic files loading progress")
        load_layout.addWidget(self._trial_load_bar)
        self._trial_load_panel.hide()
        self._main_layout.addWidget(self._trial_load_panel)

        # Trial rows container
        self._trials_container = QVBoxLayout()
        self._trials_container.setSpacing(SPACE_SM)
        self._main_layout.addLayout(self._trials_container)

        # ── Processing Options ──────────────────────────────────────────────
        options_box = QFrame()
        options_box.setObjectName("card")
        opt_layout = QVBoxLayout(options_box)
        opt_layout.setContentsMargins(SPACE_MD, SPACE_MD, SPACE_MD, SPACE_MD)
        opt_layout.setSpacing(SPACE_SM)

        # 1. Active Options Header & Toggles
        active_title = QLabel("PROCESSING OPTIONS")
        active_title.setObjectName("cardSectionTitle")
        active_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL, QFont.Bold))
        opt_layout.addWidget(active_title)

        active_toggles_layout = QVBoxLayout()
        active_toggles_layout.setSpacing(8)

        self._opt_auto_events = QCheckBox("Auto-detect gait events (HS / TO) before processing")
        self._opt_auto_events.setChecked(True)
        self._opt_auto_events.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, QFont.Medium))
        self._opt_auto_events.setToolTip("Automatically run automated heel strike / toe off event detection on dynamic trials.")
        active_toggles_layout.addWidget(self._opt_auto_events)

        self._opt_interactive_fp = QCheckBox("Prompt Force Plate Setup during processing")
        self._opt_interactive_fp.setChecked(False)
        self._opt_interactive_fp.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
        self._opt_interactive_fp.setToolTip("Open interactive ForcePlate GUI for manual plate assignment verification.")
        active_toggles_layout.addWidget(self._opt_interactive_fp)

        opt_layout.addLayout(active_toggles_layout)

        # Subtle separator line
        self._modules_sep = QFrame()
        self._modules_sep.setFrameShape(QFrame.HLine)
        self._modules_sep.setStyleSheet("background-color: #E4E4E7; border: none; min-height: 1px; max-height: 1px; margin-top: 4px; margin-bottom: 4px;")
        opt_layout.addWidget(self._modules_sep)

        # 2. Standard Pipeline Modules (Read-only / Checked)
        modules_header = QHBoxLayout()
        self._modules_title = QLabel("Standard Pipeline Modules (Included in GCD)")
        self._modules_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_CAPTION, QFont.Bold))
        self._modules_title.setStyleSheet("color: #71717A; text-transform: uppercase; letter-spacing: 0.5px;")
        modules_header.addWidget(self._modules_title)

        self._modules_note = QLabel("— automatically produced by Shriners model")
        self._modules_note.setFont(QFont(FONT_FAMILY, FONT_SIZE_CAPTION))
        self._modules_note.setStyleSheet("color: #A1A1AA; font-style: italic;")
        modules_header.addWidget(self._modules_note)
        modules_header.addStretch()
        opt_layout.addLayout(modules_header)

        modules_grid = QGridLayout()
        modules_grid.setSpacing(SPACE_SM)

        self._opt_kinematics = QCheckBox("Joint Kinematics (Angles)")
        self._opt_kinetics = QCheckBox("Joint Kinetics (Moments && Powers)")
        self._opt_emg = QCheckBox("EMG Processing && Bandpass")
        self._opt_muscle = QCheckBox("Muscle Length && Velocity")
        self._opt_gdi = QCheckBox("Gait Deviation Index (GDI)")
        self._opt_foot = QCheckBox("Foot Model Multi-Segment")

        self._readonly_cbs = [
            self._opt_kinematics, self._opt_kinetics, self._opt_emg,
            self._opt_muscle, self._opt_gdi, self._opt_foot
        ]
        for cb in self._readonly_cbs:
            cb.setChecked(True)
            cb.setEnabled(False)
            cb.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY))
            cb.setToolTip("Included automatically in standard GCD output.")

        modules_grid.addWidget(self._opt_kinematics, 0, 0)
        modules_grid.addWidget(self._opt_kinetics, 0, 1)
        modules_grid.addWidget(self._opt_emg, 0, 2)
        modules_grid.addWidget(self._opt_muscle, 1, 0)
        modules_grid.addWidget(self._opt_gdi, 1, 1)
        modules_grid.addWidget(self._opt_foot, 1, 2)

        opt_layout.addLayout(modules_grid)
        self._main_layout.addWidget(options_box)

        # ── Compact Live Processing Panel ───────────────────────────────────
        self._proc_panel = QFrame()
        self._proc_panel.setObjectName("card")
        self._proc_panel.setVisible(False)
        proc_layout = QVBoxLayout(self._proc_panel)
        proc_layout.setSpacing(SPACE_SM)

        p_row = QHBoxLayout()
        self._proc_title = QLabel("Processing Dynamic Trials...")
        self._proc_title.setObjectName("cardSectionTitle")
        self._proc_title.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, FONT_WEIGHT_SEMIBOLD))
        p_row.addWidget(self._proc_title)

        p_row.addStretch()

        self._proc_cancel_btn = QPushButton("Cancel")
        self._proc_cancel_btn.setObjectName("ghostButton")
        self._proc_cancel_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_SMALL))
        self._proc_cancel_btn.clicked.connect(self._on_cancel_processing)
        p_row.addWidget(self._proc_cancel_btn)
        proc_layout.addLayout(p_row)

        self._proc_bar = QProgressBar()
        self._proc_bar.setRange(0, 100)
        self._proc_bar.setValue(0)
        self._proc_bar.setFixedHeight(6)
        self._proc_bar.setTextVisible(False)
        proc_layout.addWidget(self._proc_bar)

        self._proc_status = QLabel("Initializing...")
        self._proc_status.setObjectName("fieldLabel")
        self._proc_status.setFont(QFont(FONT_FAMILY_MONO, FONT_SIZE_CAPTION))
        proc_layout.addWidget(self._proc_status)

        self._main_layout.addWidget(self._proc_panel)

        # ── Bottom Action Row ───────────────────────────────────────────────
        action_row = QHBoxLayout()
        self._completion_label = QLabel("")
        self._completion_label.setObjectName("valueLabel")
        self._completion_label.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, FONT_WEIGHT_MEDIUM))
        self._completion_label.setWordWrap(True)  # failure messages are long
        action_row.addWidget(self._completion_label, 1)

        self._auto_label_action_btn = QPushButton("Auto-Label Events")
        self._auto_label_action_btn.setObjectName("secondaryButton")
        ev_icon_path = Path(__file__).resolve().parent.parent.parent.parent / "resources" / "icons" / "auto_event.svg"
        if ev_icon_path.is_file():
            self._auto_label_action_btn.setIcon(QIcon(str(ev_icon_path)))
        self._auto_label_action_btn.setCursor(Qt.PointingHandCursor)
        self._auto_label_action_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, QFont.Bold))
        self._auto_label_action_btn.setToolTip("Auto-detect gait events for all selected dynamic trials")
        self._auto_label_action_btn.clicked.connect(self._on_auto_label_clicked)
        action_row.addWidget(self._auto_label_action_btn)

        self._process_btn = QPushButton("Process Selected Trials")
        self._process_btn.setObjectName("primaryButton")
        self._process_btn.setCursor(Qt.PointingHandCursor)
        self._process_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, QFont.Bold))
        self._process_btn.clicked.connect(self._on_process_clicked)
        action_row.addWidget(self._process_btn)

        self._view_pres_btn = QPushButton("Proceed to Patients && Sessions →")
        self._view_pres_btn.setObjectName("primaryButton")
        self._view_pres_btn.setCursor(Qt.PointingHandCursor)
        self._view_pres_btn.setVisible(False)
        self._view_pres_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, QFont.Bold))
        self._view_pres_btn.clicked.connect(self._on_view_presentation)
        action_row.addWidget(self._view_pres_btn)

        self._export_pdf_btn = QPushButton("Export Case Presentation PDF")
        self._export_pdf_btn.setObjectName("secondaryButton")
        self._export_pdf_btn.setCursor(Qt.PointingHandCursor)
        self._export_pdf_btn.setVisible(False)
        self._export_pdf_btn.setFont(QFont(FONT_FAMILY, FONT_SIZE_BODY, QFont.Bold))
        self._export_pdf_btn.clicked.connect(self._on_export_pdf_clicked)
        action_row.addWidget(self._export_pdf_btn)

        self._main_layout.addLayout(action_row)
        self._main_layout.addStretch()

        # Load default demo session if available
        self.clear_session()

    # ═══════════════════════════════════════════════════════════════════
    #  Session & Trial Loading
    # ═══════════════════════════════════════════════════════════════════

    def _bind_processing_context(self):
        for signal, slot in self._processing_slots:
            signal.disconnect(slot)
        self._processing_slots = []
        for signal, handler in ((self._service.processing_started, self._on_trial_started),
                                (self._service.processing_progress, self._on_trial_progress),
                                (self._service.processing_finished, self._on_trial_finished),
                                (self._service.processing_error, self._on_trial_error)):
            slot = lambda value, g=self._analysis_generation, h=handler: h(value) if g == self._analysis_generation else None
            signal.connect(slot)
            self._processing_slots.append((signal, slot))

    def _schedule(self, delay, callback):
        generation = self._analysis_generation
        QTimer.singleShot(delay, lambda: callback() if generation == self._analysis_generation else None)

    def clear_session(self):
        self._loading_trials = False
        self._trial_load_panel.hide()
        self._analysis_generation += 1
        self._service.invalidate()
        self._bind_processing_context()
        self._status_refresh_timer.stop()
        self._running_status.clear()
        self._failure_facts.clear()
        self._failure_reasons.clear()
        self._replace_events.clear()
        self._auto_label_results.clear()
        paths = self._fs_watcher.files() + self._fs_watcher.directories()
        if paths:
            self._fs_watcher.removePaths(paths)
        for row in self._trial_rows.values():
            self._trials_container.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._trial_rows.clear()
        self._trial_metadata.clear()
        self._force_plate_configs.clear()
        self._fp_mismatches.clear()
        self._processing_queue.clear()
        self._current_processing_file = self._session_path = ""
        self.session_changed.emit("")
        self.processing_changed.emit("", "")
        self._current_task_type = "dynamic"
        self._patient_mrn = self._session_date = self._last_completion_message = ""
        self._processed_success_count = self._processed_error_count = 0
        self._failed_trials.clear()
        self._mrn_label.setText("Select a patient and session in Patients & Sessions to begin.")
        self._date_label.clear()
        self._calib_status_label.setText("No static calibration loaded")
        self._fp_badge.setText("Force Plate: —")
        self._events_badge.setText("Events: —")
        self._proc_panel.hide()
        self._proc_bar.setValue(0)
        self._proc_status.clear()
        self._proc_title.setText("Processing Dynamic Trials...")
        self._completion_label.clear()
        self._view_pres_btn.hide()
        self._export_pdf_btn.hide()
        for button in (self._process_btn, self._auto_label_action_btn, self._auto_event_btn,
                       self._sync_qtm_btn, self._adj_fp_btn):
            button.setEnabled(False)


    def _get_session_dir(self) -> Path:
        if not self._session_path:
            return Path(".")
        p = Path(self._session_path).resolve()
        return p if p.is_dir() else p.parent

    def load_session(self, session_xml_path: str) -> None:
        """Load session and populate dynamic trials.

        All heavy I/O (OLE2/C3D parsing, forceplate detection, SQLite event
        reads) is done in a background thread so the UI stays responsive.
        """
        context = str(Path(session_xml_path).resolve())
        if self._session_path and os.path.normcase(self._session_path) == os.path.normcase(context):
            self._refresh_trial_statuses(reload_events=True)
            return
        self.clear_session()
        self._session_path = context
        for button in (self._process_btn, self._auto_label_action_btn, self._auto_event_btn,
                       self._sync_qtm_btn, self._adj_fp_btn):
            button.setEnabled(True)
        ready, _ = self._is_static_calibration_ready()
        self._calib_status_label.setText("● Static Calibration Ready" if ready else "Static calibration required")
        session_dir = self._get_session_dir()

        self.session_changed.emit(str(session_dir))
        self._setup_fs_watcher(session_dir)

        parent_dir = session_dir.parent.name
        self._patient_mrn = f"MRN {parent_dir}"
        self._session_date = session_dir.name
        self._mrn_label.setText(self._patient_mrn)
        self._date_label.setText(self._session_date)

        # Show a lightweight placeholder while the background worker loads data
        self._mrn_label.setText(f"{self._patient_mrn}  —  Loading trials…")
        self._events_badge.setText("Events: loading…")
        self._loading_trials = True
        self._trial_load_label.setText("Loading dynamic files…")
        self._trial_load_bar.setRange(0, 0)
        self._trial_load_panel.show()
        self._trial_load_bar.show()
        for button in (self._process_btn, self._auto_label_action_btn, self._auto_event_btn,
                       self._sync_qtm_btn, self._adj_fp_btn):
            button.setEnabled(False)

        # ── Background worker: all disk I/O happens off the main thread ──────
        from PySide6.QtCore import QRunnable, QThreadPool, QObject, Signal
        from app.services.session_organizer import find_all_gcd_files

        generation = self._analysis_generation

        class _Signals(QObject):
            done = Signal(object)  # payload dict
            progress = Signal(object)

        class _Loader(QRunnable):
            def __init__(self, sdir, gen):
                super().__init__()
                self._sdir = sdir
                self._gen = gen
                self.signals = _Signals()

            def run(self):
                try:
                    trials_info = get_session_dynamic_trials(self._sdir)
                    enriched = []
                    self.signals.progress.emit((self._gen, 0, len(trials_info)))
                    for t in trials_info:
                        fname = t["filename"]
                        stem  = t["stem"]
                        ev    = load_trial_events(self._sdir, fname)
                        try:  # which foot struck each plate, from the exported C3D
                            fp_auto = detect_plate_sides(Path(self._sdir) / f"{stem}.c3d")
                        except Exception:
                            fp_auto = None
                        enriched.append({**t, "_ev_info": ev, "_fp_auto": fp_auto})
                        self.signals.progress.emit((self._gen, len(enriched), len(trials_info)))
                    gcd_files = find_all_gcd_files(self._sdir)
                    payload = {"generation": self._gen, "trials": enriched,
                               "has_gcds": bool(gcd_files), "error": None}
                except Exception as exc:
                    payload = {"generation": self._gen, "trials": [], "has_gcds": False,
                               "error": str(exc)}
                try:
                    self.signals.done.emit(payload)
                except RuntimeError:
                    pass  # widget was destroyed before worker finished

        loader = _Loader(session_dir, generation)
        loader.signals.done.connect(self._on_session_loaded)
        loader.signals.progress.connect(self._on_session_load_progress)
        QThreadPool.globalInstance().start(loader)

    def _on_session_load_progress(self, payload) -> None:
        generation, checked, total = payload
        if generation != self._analysis_generation or not self._loading_trials:
            return
        if total:
            self._trial_load_bar.setRange(0, total)
            self._trial_load_bar.setValue(checked)
            self._trial_load_label.setText(f"Loading dynamic files… {checked} of {total} checked")

    def _on_session_loaded(self, payload: dict) -> None:
        """Called on the main thread when the background session loader finishes."""
        if payload["generation"] != self._analysis_generation:
            return  # stale load — user already navigated away

        self._mrn_label.setText(self._patient_mrn)  # restore clean label
        self._loading_trials = False
        self._trial_load_panel.hide()
        for button in (self._process_btn, self._auto_label_action_btn, self._auto_event_btn,
                       self._sync_qtm_btn, self._adj_fp_btn):
            button.setEnabled(not payload["error"])

        if payload["error"]:
            logger.error("Session load failed: %s", payload["error"])
            self.trials_loaded.emit(-1)
            self._events_badge.setText("Events: —")
            self._trial_load_label.setText("Unable to load dynamic files. Please reload the session.")
            self._trial_load_bar.hide()
            self._trial_load_panel.show()
            return

        session_dir = self._get_session_dir()
        dark = getattr(self, "_is_dark", False)

        for i, t in enumerate(payload["trials"]):
            fname  = t["filename"]
            strike = t.get("comment", "")
            ev_info = t["_ev_info"]

            row = TrialRowWidget(
                trial_id=f"#{i+1}",
                name=fname,
                metadata=t.get("metadata_str", ""),
                selected=(i == 0),
                strike=strike,
            )
            row.set_events_info(ev_info)

            row.view_events_clicked.connect(self._on_view_trial_events)
            row.auto_label_clicked.connect(self._on_single_trial_auto_label)
            row.push_to_qtm_clicked.connect(self._on_push_trial_events_to_qtm)
            row.pull_from_qtm_clicked.connect(self._on_single_trial_pull_from_qtm)
            row.apply_theme(dark=dark)

            self._trials_container.addWidget(row)
            self._trial_rows[fname] = row
            self._trial_metadata[fname] = t
            self._refresh_trial_status(fname)

            c_lower = strike.lower()
            fp_auto = t.get("_fp_auto")
            # The note names the foot, not the plate: with several plates use the one that foot struck.
            if "right" in c_lower:
                plate = fp_auto.right_plate if fp_auto is not None and fp_auto.right_plate != "0" else "FP0"
                self._force_plate_configs[fname] = {"left_plate": "0", "right_plate": plate}
            elif "left" in c_lower:
                plate = fp_auto.left_plate if fp_auto is not None and fp_auto.left_plate != "0" else "FP0"
                self._force_plate_configs[fname] = {"left_plate": plate, "right_plate": "0"}
            elif "bad" in c_lower or "no" in c_lower:
                self._force_plate_configs[fname] = {"left_plate": "0", "right_plate": "0"}
            elif fp_auto is not None and fp_auto.found:
                # No force-plate note on the trial: use the side detected from the C3D.
                self._force_plate_configs[fname] = fp_auto.as_config()
                logger.info("Force plates auto-detected for %s: %s", fname, fp_auto.summary())
            cfg = self._force_plate_configs.get(fname)
            if cfg and not cfg.get("auto_detected") and fp_auto is not None and fp_auto.found and (
                    (cfg["left_plate"], cfg["right_plate"]) != (fp_auto.left_plate, fp_auto.right_plate)):
                # The trial note and the recorded forces disagree: keep the note, but flag it.
                self._fp_mismatches[fname] = fp_auto.summary()
                logger.warning("Force plate note for %s (%r) differs from the detected contact (%s)",
                               fname, strike, fp_auto.summary())

        self._update_fp_badge()
        self._update_events_summary_badge()
        self.trials_loaded.emit(len(self._trial_rows))
        self.results_changed.emit()
        logger.info("Loaded %d dynamic trials for session: %s", len(self._trial_rows), session_dir)

        if payload["has_gcds"]:
            self._view_pres_btn.setVisible(True)
            self._export_pdf_btn.setVisible(True)

        if not payload["trials"]:
            self._trial_load_label.setText("No dynamic files found in this session.")
            self._trial_load_bar.hide()
            self._trial_load_panel.show()

    def _select_all_trials(self) -> None:
        for row in self._trial_rows.values():
            row.set_selected(True)

    def _deselect_all_trials(self) -> None:
        for row in self._trial_rows.values():
            row.set_selected(False)

    # ═══════════════════════════════════════════════════════════════════
    #  Trial Status (always derived, never stored)
    # ═══════════════════════════════════════════════════════════════════

    def _trial_facts(self, filename: str) -> tuple:
        """Current (events labeled, GCD exists, event revision, GCD timestamp) for one trial."""
        from app.services.session_organizer import find_gcd_file
        info = self._trial_rows[filename].events_info or {}
        # Pass the full filename: the lookup strips one extension, so a bare stem
        # such as "Dynamic 1.5" would resolve to the GCD of "Dynamic 1".
        gcd = find_gcd_file(self._get_session_dir(), filename)
        try:
            stamp = gcd.stat().st_mtime_ns if gcd else None
        except OSError:  # deleted between the lookup and the stat
            stamp = None
        return (info.get("total_events", 0) > 0, stamp is not None,
                info.get("meta", {}).get("event_revision"), stamp)

    def _refresh_trial_status(self, filename: str) -> None:
        """Derive one trial's status from its running job, its events and its GCD on disk."""
        row = self._trial_rows.get(filename)
        if row is None:
            return
        status, hint = self._running_status.get(filename), ""
        if status is None:
            facts = self._trial_facts(filename)
            # A failure stays visible until the trial's events or GCD actually change.
            if self._failure_facts.get(filename) == facts:
                status, hint = "FAILED", self._failure_reasons.get(filename, "")
            else:
                self._failure_facts.pop(filename, None)
                status = TRIAL_STATUS[facts[:2]]
                if facts[1] and self._is_gcd_outdated(filename, facts[3]):
                    status, hint = GCD_OUTDATED, GCD_OUTDATED_HINT
        row.set_status(status, hint)

    def _is_gcd_outdated(self, filename: str, gcd_stamp: int) -> bool:
        try:
            return gcd_is_outdated(self._get_session_dir(), filename, gcd_stamp)
        except Exception as error:  # unreadable history must not be shown as an up-to-date result
            logger.warning("Could not compare the GCD of %s with its events: %s", filename, error)
            return True

    def _refresh_trial_statuses(self, reload_events: bool = False) -> None:
        """Re-check every trial, optionally re-reading saved events changed outside the app."""
        if self._loading_trials or not self._session_path:
            return
        for filename in list(self._trial_rows):
            if reload_events:
                self._reload_trial_events(filename)
            self._refresh_trial_status(filename)
        if reload_events:
            self._update_events_summary_badge()

    def _reload_trial_events(self, filename: str) -> None:
        from app.services.session_organizer import find_event_results_file
        session_dir = self._get_session_dir()
        row = self._trial_rows[filename]
        try:
            if (row.events_info is None and EventStore(session_dir).read(filename) is None
                    and find_event_results_file(session_dir, filename) is None):
                return  # still unlabeled: skip the costly C3D import fallback
            row.set_events_info(load_trial_events(session_dir, filename))
        except Exception as error:
            logger.warning("Could not re-read events for %s: %s", filename, error)

    def _mark_trial_failed(self, filename: str, reason: str = "") -> None:
        self._running_status.pop(filename, None)
        self._failure_reasons[filename] = reason
        if filename in self._trial_rows:
            self._failure_facts[filename] = self._trial_facts(filename)
            self._refresh_trial_status(filename)

    def _on_application_state_changed(self, state) -> None:
        # Hidden pages are refreshed by showEvent instead.
        if state == Qt.ApplicationActive and self.isVisible():
            self._refresh_trial_statuses(reload_events=True)

    def _update_events_summary_badge(self) -> None:
        """Refresh dynamic trials event detection count badge from in-memory row state."""
        n_total = len(self._trial_rows)
        n_labeled = 0
        tot_ev = 0
        for row in self._trial_rows.values():
            info = row.events_info
            if info and info.get("total_events", 0) > 0:
                n_labeled += 1
                tot_ev += info.get("total_events", 0)

        if n_total == 0:
            self._events_badge.setText("Events: None")
        elif n_labeled == n_total:
            self._events_badge.setText(f"Events: {n_labeled}/{n_total} Labeled ({tot_ev})")
        elif n_labeled > 0:
            self._events_badge.setText(f"Events: {n_labeled}/{n_total} Labeled ({tot_ev})")
        else:
            self._events_badge.setText(f"Events: 0/{n_total} Labeled")

    # ═══════════════════════════════════════════════════════════════════
    #  Auto Event Labeling Handlers
    # ═══════════════════════════════════════════════════════════════════

    def _job_active(self) -> bool:
        """Tell the user to wait when a job is running: it reads the events that would be changed."""
        if not (self._running_status or self._processing_queue or not self._proc_panel.isHidden()):
            return False
        QMessageBox.information(self, "Processing in Progress",
                                "Wait for the current processing to finish, or cancel it, then try again.")
        return True

    def _on_auto_label_clicked(self) -> None:
        """Run auto event labeling for selected trials (or all if none selected)."""
        selected_files = [
            fname for fname, row in self._trial_rows.items()
            if row.is_selected
        ]
        if not selected_files:
            selected_files = list(self._trial_rows.keys())

        if not selected_files or self._job_active():
            return

        labeled = [f for f in selected_files if (self._trial_rows[f].events_info or {}).get("total_events", 0)]
        self._replace_events = set()
        if labeled:
            others = len(selected_files) - len(labeled)
            answer = QMessageBox.question(
                self, "Re-run Auto-Labeling",
                f"{len(labeled)} of the {len(selected_files)} trials to label already have events:\n"
                + "\n".join(labeled[:10]) + ("\n…" if len(labeled) > 10 else "") + "\n\n"
                "Replace them with a fresh detection from the marker and force-plate data? "
                "The current versions stay in the event history and QTM is not changed."
                + (f"\n\nChoose No to keep them and label only the other {others} trial(s)." if others else ""),
                QMessageBox.Yes | QMessageBox.No | (QMessageBox.Cancel if others else QMessageBox.NoButton),
                QMessageBox.No)
            if answer == QMessageBox.Yes:
                self._replace_events = set(labeled)
            elif answer == QMessageBox.No and others:
                selected_files = [f for f in selected_files if f not in labeled]
            else:
                return

        self._processing_queue = [("auto_event", f) for f in selected_files]
        self._begin_auto_label_run()
        self._proc_panel.setVisible(True)
        self._process_btn.setEnabled(False)
        self._auto_label_action_btn.setEnabled(False)
        self._auto_event_btn.setEnabled(False)
        self._completion_label.setText("")
        self._view_pres_btn.setVisible(False)
        self._export_pdf_btn.setVisible(False)

        self._process_next_in_queue()

    def _begin_auto_label_run(self) -> None:
        # The completion line must report this run, not an earlier GCD run.
        self._auto_label_results.clear()
        self._processed_success_count = self._processed_error_count = 0
        self._failed_trials.clear()
        self._last_completion_message = ""

    def _on_single_trial_auto_label(self, filename: str) -> None:
        """Run auto event labeling for a single specific trial."""
        if not filename or filename not in self._trial_rows or self._job_active():
            return
        info = self._trial_rows[filename]._events_info or {}
        count = info.get("total_events", 0)
        if count and QMessageBox.question(
                self, "Re-run Auto-Labeling",
                f"{filename} has {count} saved events. Replace them with a fresh detection from the "
                "marker and force-plate data? The current version stays in the event history and QTM is not changed.",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        self._processing_queue = [("auto_event", filename)]
        # An explicit single-trial request re-detects even when events exist.
        self._replace_events = {filename}
        self._begin_auto_label_run()
        self._proc_panel.setVisible(True)
        self._process_btn.setEnabled(False)
        self._auto_label_action_btn.setEnabled(False)
        self._auto_event_btn.setEnabled(False)
        self._completion_label.setText("")

        self._process_next_in_queue()

    def _on_view_trial_events(self, trial_filename: str) -> None:
        """Open Event Details inspection dialog for trial."""
        session_dir = self._get_session_dir()
        ev_info = load_trial_events(session_dir, trial_filename)
        # Resolve trial capture frequency from C3D if available
        stem = Path(trial_filename).stem
        c3d_cand = session_dir / f"{stem}.c3d"
        freq = 100.0
        if not c3d_cand.is_file():
            for cand in session_dir.glob("*.c3d"):
                if cand.stem.lower() == stem.lower():
                    c3d_cand = cand
                    break
        if c3d_cand.is_file():
            try:
                import ezc3d
                c_reader = ezc3d.c3d(str(c3d_cand))
                freq = float(c_reader["header"]["points"]["frame_rate"])
            except Exception:
                pass
        if freq == 100.0 and ev_info:
            freq = float(ev_info.get("frame_rate") or ev_info.get("meta", {}).get("frame_rate") or 100.0)

        dlg = EventDetailsDialog(
            trial_filename=trial_filename,
            events_info=ev_info,
            frame_rate=freq,
            session_dir=session_dir,
            parent=self,
            is_dark=getattr(self, "_is_dark", False),
        )
        generation = self._analysis_generation
        dlg.rerun_requested.connect(lambda name: self._on_single_trial_auto_label(name) if generation == self._analysis_generation else None)
        dlg.events_updated.connect(lambda name, info: self._on_trial_events_updated(name, info) if generation == self._analysis_generation else None)
        dlg.exec()

    def _on_trial_events_updated(self, trial_filename: str, ev_info: dict) -> None:
        """Handle events update from manual event dialog and update UI immediately."""
        row = self._trial_rows.get(trial_filename)
        if row:
            row.set_events_info(ev_info)
            self._refresh_trial_status(trial_filename)
        self._update_events_summary_badge()

    def _on_push_trial_events_to_qtm(self, trial_filename: str) -> None:
        """Push stored events for this trial directly onto the QTM timeline if open."""
        session_dir = self._get_session_dir()
        ev_info = load_trial_events(session_dir, trial_filename)
        if ev_info is None:
            QMessageBox.information(
                self,
                "No Events Found",
                f"No gait events have been detected or saved for {trial_filename} yet.\n\n"
                "Please run 'Auto-Label Events' first.",
            )
            return

        meta = self._trial_metadata.get(trial_filename, {})
        freq = float(meta.get("frequency") or ev_info.get("frame_rate") or 100.0)
        offset = int(ev_info.get("initial_frame_offset") or 0)

        from app.services.event_sync_service import push_saved_events
        ok, msg = push_saved_events(session_dir, trial_filename)
        updated = load_trial_events(session_dir, trial_filename)
        self._on_trial_events_updated(trial_filename, updated)
        if updated and updated["meta"].get("event_sync_status") == "QTM Conflict":
            self._review_event_conflict(trial_filename)
        elif ok:
            self._completion_label.clear()
            QMessageBox.information(self, "QTM Events", msg)
        else:
            QMessageBox.warning(self, "QTM Events", msg)

    def _review_event_conflict(self, trial_filename):
        from app.services.event_store import EventStore
        from app.services.event_sync_service import event_rpc, resolve_event_conflict
        session_dir = self._get_session_dir()
        try:
            remote = event_rpc("GetEventSnapshot")
            record = EventStore(session_dir).read(trial_filename)
            revision = record["revision"] if record else 0
            local = record["payload"]["events"] if record else []
            box = QMessageBox(self)
            box.setWindowTitle("QTM Event Conflict")
            box.setText(f"{trial_filename}: {len(local)} saved events; {len(remote['events'])} QTM events. Choose which version to keep.")
            import json
            box.setDetailedText(json.dumps({"saved": local, "QTM": remote["events"]}, indent=2, default=str))
            keep_local = box.addButton("Keep Saved Events", QMessageBox.AcceptRole)
            keep_qtm = box.addButton("Keep QTM Events", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() not in (keep_local, keep_qtm):
                return
            info = resolve_event_conflict(session_dir, trial_filename,
                                          "local" if box.clickedButton() is keep_local else "qtm",
                                          revision, remote)
            self._on_trial_events_updated(trial_filename, info)
        except Exception as error:
            QMessageBox.warning(self, "QTM Events", str(error))

    def _on_single_trial_pull_from_qtm(self, trial_filename: str) -> None:
        """Row menu: import QTM events for this trial, which must be the one open in QTM."""
        self._sync_from_qtm([trial_filename])

    def _on_sync_from_qtm_clicked(self) -> None:
        """Toolbar: import QTM events for whichever trial of this session is open in QTM."""
        self._sync_from_qtm(list(self._trial_rows))

    def _sync_from_qtm(self, trial_filenames: List[str]) -> None:
        """The only place where events edited or deleted in QTM enter the app."""
        if not self._session_path or not trial_filenames or self._job_active():
            return

        def confirm_empty(trial, saved_count):
            QApplication.restoreOverrideCursor()
            try:
                return QMessageBox.question(
                    self, "QTM Timeline Is Empty",
                    f"'{trial}' has no gait events in QTM, but {saved_count} are saved in the app.\n\n"
                    f"Remove all {saved_count} saved events to match QTM?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
            finally:
                QApplication.setOverrideCursor(Qt.WaitCursor)

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = sync_qtm_events_to_session(self._get_session_dir(), trial_filenames, confirm_empty=confirm_empty)
        except Exception as error:
            logger.exception("Sync from QTM failed")
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Sync from QTM Failed", f"{error}\n\nThe saved events were not changed.")
            return
        QApplication.restoreOverrideCursor()
        logger.info("Sync from QTM: %s %s: %s", result.status, result.trial, result.message)

        if result.status in ("unavailable", "failed"):
            QMessageBox.warning(self, "Sync from QTM Failed",
                                f"{result.message}\n\nThe saved events were not changed.")
            return
        row = self._trial_rows.get(result.trial)
        if row and result.info:
            self._on_trial_events_updated(result.trial, result.info)
        if result.status == "kept":
            return
        self._completion_label.clear()  # it described the events before this sync
        message = f"{result.trial}: {result.message}"
        if row and row._status == GCD_OUTDATED:
            message += f"\n\n{GCD_OUTDATED_HINT}"
        QMessageBox.information(self, "Sync from QTM", message)

    def _setup_fs_watcher(self, session_dir: Path) -> None:
        paths = self._fs_watcher.files() + self._fs_watcher.directories()
        if paths:
            self._fs_watcher.removePaths(paths)
        self._event_projection_stamps = {}
        for directory in (session_dir, session_dir / "Events", session_dir / "GCD"):
            if directory.is_dir():
                self._fs_watcher.addPath(str(directory))
                for path in directory.glob("auto_event_*_results.json"):
                    self._fs_watcher.addPath(str(path))
                    stat = path.stat()
                    self._event_projection_stamps[str(path)] = (stat.st_mtime_ns, stat.st_size)

    def _on_fs_file_changed(self, path: str) -> None:
        if not self._session_path:
            return
        path = Path(path)
        session = Path(self._session_path).parent.resolve()
        if path.resolve().parent not in {session, session / "Events"} or not path.is_file():
            return
        stamps = self._event_projection_stamps
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamps.get(str(path)) == stamp:
            return
        stamps[str(path)] = stamp
        if str(path) not in self._fs_watcher.files():
            self._fs_watcher.addPath(str(path))
        import re
        match = re.match(r"^auto_event_(.+)_results$", path.stem, re.IGNORECASE)
        if not match:
            return
        for trial in self._trial_rows:
            if trial_names_match(trial, match.group(1)):
                info = load_trial_events(session, trial)
                if info:
                    self._on_trial_events_updated(trial, info)
                break

    def _on_fs_directory_changed(self, dir_path: str) -> None:
        if not self._session_path:
            return
        session = Path(self._session_path).parent.resolve()
        directory = Path(dir_path).resolve()
        if directory not in {session, session / "Events", session / "GCD"}:
            return
        self._status_refresh_timer.start()  # a GCD may have been added, renamed or deleted
        for folder in (session, session / "Events", session / "GCD"):
            if not folder.is_dir():
                continue
            if str(folder) not in self._fs_watcher.directories():
                self._fs_watcher.addPath(str(folder))
            for path in folder.glob("auto_event_*_results.json"):
                self._on_fs_file_changed(str(path))
        # SQLite WAL notifications never cause projection reads or QTM writes.

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._refresh_trial_statuses(reload_events=True)

    # ═══════════════════════════════════════════════════════════════════
    #  Processing Workflow
    # ═══════════════════════════════════════════════════════════════════

    def _is_static_calibration_ready(self) -> Tuple[bool, str]:
        """Check if session has a valid static calibration with transformation matrices."""
        if not self._session_path:
            return False, "No session loaded."
        session_dir = Path(self._session_path).resolve().parent
        if not session_dir.is_dir():
            return False, "Session directory not found."

        from app.services.session_organizer import find_static_calibration_files
        static_files = [
            sf for sf in find_static_calibration_files(session_dir)
            if sf.resolve().parent in {session_dir, session_dir / "Calibration"}
        ]
        if not static_files:
            return False, "No Static calibration file (Static_*.py) found in this session."

        calibrated = False
        for sf in static_files:
            try:
                content = sf.read_text(encoding="utf-8", errors="replace")
                if "valueEPelvisAnatRelTech" in content and "Transformation Matrices" in content:
                    calibrated = True
                    break
            except Exception:
                continue

        if not calibrated:
            return False, (
                "Static calibration has not been completed for this session yet\n"
                "(calibration transformation matrices are missing).\n\n"
                "Please run Static Calibration from Stage 1 first."
            )
        return True, ""

    def _on_process_clicked(self) -> None:
        if self._loading_trials:
            return
        selected_files = [
            fname for fname, row in self._trial_rows.items()
            if row.is_selected
        ]
        if not selected_files:
            return

        ready, reason = self._is_static_calibration_ready()
        if not ready:
            QMessageBox.warning(
                self,
                "Static Calibration Required",
                f"Cannot process dynamic trials:\n\n{reason}",
            )
            return

        self._processed_success_count = 0
        self._processed_error_count = 0
        self._failed_trials.clear()
        self._replace_events.clear()
        self._auto_label_results.clear()

        queue: List[Tuple[str, str]] = []
        if self._opt_auto_events.isChecked():
            # Automatically auto-label any selected trials that have no events yet
            for f in selected_files:
                row = self._trial_rows.get(f)
                if not row or not row.events_info or row.events_info.get("total_events", 0) == 0:
                    queue.append(("auto_event", f))

        for f in selected_files:
            queue.append(("dynamic", f))

        self._processing_queue = queue
        self._proc_panel.setVisible(True)
        self._process_btn.setEnabled(False)
        self._auto_label_action_btn.setEnabled(False)
        self._auto_event_btn.setEnabled(False)
        self._completion_label.setText("")
        self._view_pres_btn.setVisible(False)
        self._export_pdf_btn.setVisible(False)

        self._process_next_in_queue()

    def _on_open_force_plate_dialog(self) -> None:
        """Open Force Plate configuration dialog for selected trial."""
        selected_file = None
        for fname, row in self._trial_rows.items():
            if row.is_selected:
                selected_file = fname
                break
        if not selected_file and self._trial_rows:
            selected_file = list(self._trial_rows.keys())[0]

        if not selected_file:
            return

        session_dir = str(Path(self._session_path).parent) if self._session_path else os.getcwd()
        cur_cfg = self._force_plate_configs.get(selected_file, {})
        dlg = ForcePlateConfigDialog(
            session_dir=session_dir,
            trial_filename=selected_file,
            current_left=cur_cfg.get("left_plate", "0"),
            current_right=cur_cfg.get("right_plate", "0"),
            parent=self,
            is_dark=getattr(self, "_is_dark", False),
        )
        generation = self._analysis_generation
        dlg.configuration_saved.connect(lambda cfg: self._on_fp_config_saved(selected_file, cfg) if generation == self._analysis_generation else None)
        dlg.exec()

    def _on_fp_config_saved(self, trial_file: str, cfg: dict) -> None:
        if cfg.get("apply_to_all", False):
            for f in self._trial_rows.keys():
                self._force_plate_configs[f] = dict(cfg)
        else:
            self._force_plate_configs[trial_file] = dict(cfg)
        l_p = cfg.get("left_plate", "0")
        r_p = cfg.get("right_plate", "0")
        self._fp_badge.setText(f"Force Plate: Left={l_p}, Right={r_p}")

    def _update_fp_badge(self) -> None:
        """Summarise force-plate assignments: how many trials have a plate, how many were detected."""
        total = len(self._trial_rows)
        if not total:
            self._fp_badge.setText("Force Plate: —")
            self._fp_badge.setToolTip("")
            return
        assigned = sum(1 for f in self._trial_rows
                       if any(v not in ("0", "", None) for k, v in self._force_plate_configs.get(f, {}).items()
                              if k in ("left_plate", "right_plate")))
        auto = sum(1 for f in self._trial_rows if self._force_plate_configs.get(f, {}).get("auto_detected"))
        text = f"Force Plate: {assigned}/{total} trials"
        if auto:
            text += f" ({auto} auto)"
        if self._fp_mismatches:
            text += f" · check {len(self._fp_mismatches)}"
        self._fp_badge.setText(text)
        self._fp_badge.setToolTip("\n".join(
            [f"{f}: note says otherwise, forces show {d}" for f, d in self._fp_mismatches.items()]
            or ["Plates come from the trial notes in QTM, or are detected from where the force lands."]))

    def _force_plate_config_for(self, trial_file: str) -> dict:
        """The trial's plate assignment. An unassigned trial gets no plate, never a guessed side."""
        cfg = self._force_plate_configs.get(trial_file)
        if cfg is not None:
            return cfg
        # The C3D may have been exported after the trial list was loaded.
        session_dir = Path(self._session_path).parent if self._session_path else Path(".")
        detected = detect_plate_sides(session_dir / f"{Path(trial_file).stem}.c3d")
        if detected is not None and detected.found:
            self._force_plate_configs[trial_file] = detected.as_config()
            self._update_fp_badge()
            return self._force_plate_configs[trial_file]
        logger.warning("No force plate is assigned to %s: joint moments and powers will not be computed. "
                       "Assign one under Adjust Force Plates if a foot landed cleanly on a plate.", trial_file)
        return {"left_plate": "0", "right_plate": "0"}

    def _process_next_in_queue(self) -> None:
        if not self._processing_queue:
            # All done!
            self._proc_panel.setVisible(False)
            self._process_btn.setEnabled(True)
            self._auto_label_action_btn.setEnabled(True)
            self._auto_event_btn.setEnabled(True)

            if self._processed_error_count > 0 and self._processed_success_count == 0:
                self._completion_label.setText(
                    f"⚠ Processing failed ({self._processed_error_count} trial(s) had errors) — no GCD files generated"
                )
                self._completion_label.setStyleSheet("color: #EF4444; font-weight: bold;")
            elif self._processed_error_count > 0:
                self._completion_label.setText(
                    f"⚠ Processing finished: {self._processed_success_count} succeeded, {self._processed_error_count} failed"
                )
                self._completion_label.setStyleSheet("color: #ED8B00; font-weight: bold;")
            elif self._processed_success_count > 0:
                self._completion_label.setText(
                    f"✓ Processing complete — {self._processed_success_count} GCD file(s) generated"
                )
                self._completion_label.setStyleSheet("color: #22C55E; font-weight: bold;")
            else:
                self._completion_label.setText(
                    self._last_completion_message or "✓ Processing complete — proceed to Patients && Sessions"
                )
                failed = any(not ok for ok, _ in self._auto_label_results)
                self._completion_label.setStyleSheet("color: #EF4444; font-weight: bold;" if failed else "")

            # If any GCD exists, show view_pres_btn and export_pdf_btn
            session_dir = Path(os.path.dirname(self._session_path)) if self._session_path else Path(".")
            from app.services.session_organizer import find_all_gcd_files, find_gcd_file
            gcds = find_all_gcd_files(session_dir)
            if gcds:
                self._view_pres_btn.setText("Proceed to Patients && Sessions →")
                self._view_pres_btn.setVisible(True)
                self._export_pdf_btn.setVisible(True)
            return

        self._current_task_type, self._current_processing_file = self._processing_queue.pop(0)
        self._failure_facts.pop(self._current_processing_file, None)
        self._facts_at_start = (self._trial_facts(self._current_processing_file)
                                if self._current_processing_file in self._trial_rows else ())
        self._running_status[self._current_processing_file] = (
            "LABELING" if self._current_task_type == "auto_event" else "PROCESSING")
        self._refresh_trial_status(self._current_processing_file)

        if self._current_task_type == "auto_event":
            self._proc_title.setText(f"Auto-Labeling Gait Events: {self._current_processing_file}")
            self._proc_bar.setValue(10)
            self._proc_status.setText("Reading marker trajectories and detecting foot strikes / toe offs...")

            logger.info("Starting auto event labeling for %s", self._current_processing_file)
            self._service.run_auto_event_labeling(
                self._session_path,
                self._current_processing_file,
                condition="BF",
                replace_existing=self._current_processing_file in self._replace_events,
            )
        else:  # dynamic
            self._proc_title.setText(f"Processing Dynamic Trial: {self._current_processing_file}")
            self._proc_bar.setValue(10)
            self._proc_status.setText("Reading session metadata and marker trajectories...")

            fp_cfg = self._force_plate_config_for(self._current_processing_file)
            left_plate = fp_cfg.get("left_plate", "0")
            right_plate = fp_cfg.get("right_plate", "0")
            interactive = self._opt_interactive_fp.isChecked()

            logger.info(
                "Starting dynamic processing for %s (Left=%s, Right=%s, interactive=%s)",
                self._current_processing_file, left_plate, right_plate, interactive,
            )
            self._service.process_dynamic(
                self._session_path,
                self._current_processing_file,
                condition="BF",
                left_plate=left_plate,
                right_plate=right_plate,
                interactive_fp=interactive,
            )

    def _on_trial_started(self, script_name: str) -> None:
        self.processing_changed.emit(self._current_task_type, self._current_processing_file)
        self._proc_bar.setValue(20)

    def _on_trial_progress(self, status: ProcessingStatus) -> None:
        self._proc_bar.setValue(status.progress)
        if status.message:
            self._proc_status.setText(status.message)

    def _on_trial_finished(self, status: ProcessingStatus) -> None:
        row = self._trial_rows.get(self._current_processing_file)
        session_dir = Path(os.path.dirname(self._session_path)) if self._session_path else Path(".")
        self._running_status.pop(self._current_processing_file, None)
        if status.step == "cancelled":  # cancelled by the user, not a failure
            self._refresh_trial_statuses(reload_events=True)
            return

        if self._current_task_type == "auto_event":
            ev_info = load_trial_events(session_dir, self._current_processing_file)
            succeeded, text = self._describe_auto_label(status, ev_info)
            if row:
                row.set_events_info(ev_info)
                if succeeded:
                    self._refresh_trial_status(self._current_processing_file)
                else:
                    self._mark_trial_failed(self._current_processing_file, text)
            self._update_events_summary_badge()
            self._add_auto_label_result(succeeded, text)
        else:  # dynamic
            from app.services.session_organizer import find_gcd_file
            gcd_file = find_gcd_file(session_dir, self._current_processing_file)
            if row:
                self._reload_trial_events(self._current_processing_file)
                self._update_events_summary_badge()
            is_success = (status.step == "complete" or status.completed) and gcd_file is not None and gcd_file.is_file()
            if is_success:
                self._record_gcd_source(self._current_processing_file)
                self._refresh_trial_status(self._current_processing_file)
                self._processed_success_count += 1
                logger.info("Dynamic processing finished for %s (GCD file created)", self._current_processing_file)
            else:
                self._mark_trial_failed(self._current_processing_file)
                self._processed_error_count += 1
                self._failed_trials.append(self._current_processing_file)
                logger.error("Dynamic processing failed for %s", self._current_processing_file)
            self._last_completion_message = "✓ Processing complete — GCD files generated"
            self.results_changed.emit()

        # Trigger next in queue
        self.processing_changed.emit("queued" if self._processing_queue else "", "")
        self._schedule(400, self._process_next_in_queue)

    def _describe_auto_label(self, status: ProcessingStatus, ev_info: dict | None) -> Tuple[bool, str]:
        """Outcome of one auto-label job as (succeeded, message for the user)."""
        name = self._current_processing_file
        total = ev_info.get("total_events", 0) if ev_info else 0
        if not (status.step == "complete" or status.completed):
            lines = status.errors or [status.message]
            reason = next((line for line in reversed(lines) if "FAILED: " in line), lines[-1]).split("FAILED: ")[-1]
            kept = f" The {total} saved events were kept." if total and "kept" not in reason else ""
            return False, f"Auto-Label failed for {name}: {reason.rstrip('. ')}.{kept}"
        if not total:
            return True, (f"Auto-Label found no gait events in {name} "
                          "— check heel/toe/pelvis markers and force-plate data")
        if self._facts_at_start and self._facts_at_start[2] == ev_info["meta"].get("event_revision"):
            return True, f"{name}: the {total} saved events were kept, no new detection was run"
        return True, f"{name}: fresh detection found {total} events. Push them to QTM to update its timeline."

    def _add_auto_label_result(self, succeeded: bool, text: str) -> None:
        self._auto_label_results.append((succeeded, text))
        results = self._auto_label_results
        if len(results) == 1:
            self._last_completion_message = text
            return
        failures = [message for ok, message in results if not ok]
        self._last_completion_message = "\n".join(
            [f"Auto-Label finished for {len(results)} trials, {len(failures)} failed"] + failures[:5])

    def _record_gcd_source(self, filename: str) -> None:
        """Link a newly written GCD to the event revision its processing started from."""
        if not self._facts_at_start:
            return
        revision, old_stamp = self._facts_at_start[2:]
        stamp = self._trial_facts(filename)[3]
        if revision and stamp and stamp != old_stamp:
            try:
                EventStore(self._get_session_dir()).record_gcd_source(filename, revision, stamp)
            except Exception as error:
                logger.warning("Could not record the events behind the GCD of %s: %s", filename, error)

    def _on_trial_error(self, err_msg: str) -> None:
        self._mark_trial_failed(self._current_processing_file, err_msg)
        if self._current_task_type == "auto_event":
            self._add_auto_label_result(False, f"Auto-Label failed for {self._current_processing_file}: {err_msg}")
        if self._current_task_type == "dynamic":
            self._processed_error_count += 1
            if self._current_processing_file not in self._failed_trials:
                self._failed_trials.append(self._current_processing_file)
        self._proc_status.setText(f"Error: {err_msg}")
        self.processing_changed.emit("queued" if self._processing_queue else "", "")
        self._schedule(1000, self._process_next_in_queue)

    def _on_cancel_processing(self) -> None:
        self._service.cancel()
        self._processing_queue.clear()
        self._running_status.clear()
        self._refresh_trial_statuses(reload_events=True)
        self.processing_changed.emit("", "")
        self._proc_panel.setVisible(False)
        self._process_btn.setEnabled(True)
        self._auto_label_action_btn.setEnabled(True)
        self._auto_event_btn.setEnabled(True)

    def _on_view_presentation(self) -> None:
        self.proceed_to_patients.emit(self._session_path)

    def _on_export_pdf_clicked(self) -> None:
        """Directly export complete clinical PDF report from Dynamic Analysis page."""
        session_dir = self._get_session_dir()
        trials = CasePresentationPdfService.load_session_trials(session_dir)
        if not trials:
            QMessageBox.warning(
                self,
                "No Data Available",
                "No dynamic trial (.GCD) files found in this session.\nPlease process dynamic gait trials first.",
            )
            return

        save_path = choose_report_path(self, session_dir, trials)
        if not save_path:
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            pdf_path = CasePresentationPdfService.generate_report(
                session_path=session_dir,
                output_pdf_path=save_path,
                trials_data=trials,
            )
        except Exception as e:
            QApplication.restoreOverrideCursor()
            logger.error("Failed to generate PDF report from dynamic page: %s", e, exc_info=True)
            QMessageBox.critical(
                self,
                "PDF Export Error",
                f"An error occurred while generating the clinical report:\n{e}",
            )
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.report_exported.emit(str(session_dir), str(pdf_path))
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("PDF Export Successful")
        msg_box.setIcon(QMessageBox.Information)
        msg_box.setText(
            f"Clinical Case Presentation Report exported successfully!\n\n"
            f"File: {os.path.basename(pdf_path)}\n"
            f"Location: {os.path.dirname(pdf_path)}"
        )
        open_btn = msg_box.addButton("Open PDF", QMessageBox.ActionRole)
        folder_btn = msg_box.addButton("Open Folder", QMessageBox.ActionRole)
        pres_btn = msg_box.addButton("View in Presentation", QMessageBox.ActionRole)
        close_btn = msg_box.addButton("Close", QMessageBox.RejectRole)
        msg_box.setDefaultButton(open_btn)

        msg_box.exec()
        if msg_box.clickedButton() == open_btn:
            CasePresentationPdfService.open_pdf(pdf_path)
        elif msg_box.clickedButton() == folder_btn:
            CasePresentationPdfService.open_containing_folder(pdf_path)
        elif msg_box.clickedButton() == pres_btn:
            self._on_view_presentation()

