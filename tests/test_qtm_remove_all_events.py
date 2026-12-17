"""Disposable sessions and mocked transport only; never contact live QTM."""
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from PySide6.QtWidgets import QApplication
from app.services import event_service as svc
from app.ui.pages.static_analysis_page import StaticAnalysisPage


def events(count):
    return [{"frame": 100 + i * 20, "label": "RSTRIKE" if i % 2 == 0 else "ROFF"}
            for i in range(count)]


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("payload,success", [('{}', False), ('', False),
                                           ('{"raw_events": [], "frequency": 100}', True),
                                           ('[]', True)])
def test_transport_distinguishes_empty_from_failed_read(payload, success):
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "QTM-GRPC"))
    import qtm_data_transfer_pb2_grpc as rpc
    client = Mock()
    client.SendCommandToQtm.return_value = SimpleNamespace(success=True, message=payload)
    with patch("socket.socket") as sock, \
         patch.object(svc, "get_qtm_active_file", return_value="Dynamic 1.qtm"), \
         patch("app.services.settings_service.SettingsService") as settings, \
         patch.object(rpc, "QtmTkinterBridgeStub", return_value=client), \
         patch("grpc.insecure_channel"):
        sock.return_value.__enter__.return_value.connect_ex.return_value = 0
        settings.return_value.load_app_settings.return_value.qtm_grpc_location = str(root / "QTM-GRPC")
        assert svc.fetch_events_from_qtm()[0] is success


def test_static_initializes(app):
    page = StaticAnalysisPage()
    assert page._session_path == ""
    assert page._browse_btn.isEnabled()
    page.clear_session()
    page.deleteLater()


def test_explicit_sender_still_sends_bulk_events():
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "QTM-GRPC"))
    import qtm_data_transfer_pb2_grpc as rpc
    import json
    client = Mock()
    client.SendCommandToQtm.return_value = SimpleNamespace(success=True, message="OK")
    with patch("socket.socket") as sock, \
         patch.object(svc, "get_qtm_active_file", return_value="Dynamic 1.qtm"), \
         patch("app.services.settings_service.SettingsService") as settings, \
         patch.object(rpc, "QtmTkinterBridgeStub", return_value=client), \
         patch("grpc.insecure_channel"):
        sock.return_value.__enter__.return_value.connect_ex.return_value = 0
        settings.return_value.load_app_settings.return_value.qtm_grpc_location = str(root / "QTM-GRPC")
        assert svc.send_events_to_qtm(events(8), trial_filename="Dynamic 1.qtm")[0]
    requests = [call.args[0] for call in client.SendCommandToQtm.call_args_list]
    assert [r.command_name for r in requests] == ["ClearEvents", "SetEvents"]
    assert len(json.loads(requests[-1].command_args_json)["events"]) == 8
