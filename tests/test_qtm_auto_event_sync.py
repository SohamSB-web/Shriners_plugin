# -*- coding: utf-8 -*-
"""
QTM event label normalization. Explicit event sync is covered by test_event_revision_sync.py.
"""

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Conda library bin path for Windows DLLs
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    conda_lib = os.path.join(sys.prefix, "Library", "bin")
    if os.path.isdir(conda_lib):
        if conda_lib not in os.environ.get("PATH", ""):
            os.environ["PATH"] = conda_lib + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(conda_lib)
            except Exception:
                pass

from app.services.event_service import normalize_qtm_event_label


def test_qtm_label_normalization():
    print("--- 1. Testing normalize_qtm_event_label ---")
    assert normalize_qtm_event_label("Right Foot Strike") == "RSTRIKE"
    assert normalize_qtm_event_label("R_Strike") == "RSTRIKE"
    assert normalize_qtm_event_label("AUTO_RHS") == "RSTRIKE"
    assert normalize_qtm_event_label("RHS") == "RSTRIKE"
    assert normalize_qtm_event_label("RSTRIKE") == "RSTRIKE"

    assert normalize_qtm_event_label("Right Foot Off") == "ROFF"
    assert normalize_qtm_event_label("R_Off") == "ROFF"
    assert normalize_qtm_event_label("AUTO_ROF") == "ROFF"
    assert normalize_qtm_event_label("ROF") == "ROFF"
    assert normalize_qtm_event_label("ROFF") == "ROFF"

    assert normalize_qtm_event_label("Left Foot Strike") == "LSTRIKE"
    assert normalize_qtm_event_label("L_Strike") == "LSTRIKE"
    assert normalize_qtm_event_label("AUTO_LHS") == "LSTRIKE"
    assert normalize_qtm_event_label("LHS") == "LSTRIKE"
    assert normalize_qtm_event_label("LSTRIKE") == "LSTRIKE"

    assert normalize_qtm_event_label("Left Foot Off") == "LOFF"
    assert normalize_qtm_event_label("L_Off") == "LOFF"
    assert normalize_qtm_event_label("AUTO_LOF") == "LOFF"
    assert normalize_qtm_event_label("LOF") == "LOFF"
    assert normalize_qtm_event_label("LOFF") == "LOFF"

    print("✓ All QTM event label variations normalized successfully.")


if __name__ == "__main__":
    test_qtm_label_normalization()
