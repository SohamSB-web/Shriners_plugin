"""Processing failures must expose the child error, without needing QTM."""
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from app.services.processing_service import ProcessingWorker


class ProcessingFailureDetailsTests(unittest.TestCase):
    def test_missing_dependency_is_logged_and_kept_in_result(self):
        worker = ProcessingWorker("auto_event_trigger.py", "session.xml", "Dynamic 1.qtm")
        results = []
        worker.finished.connect(results.append)
        with patch("app.services.processing_service._resolve_python_launcher", return_value=[sys.executable, "-u"]), \
             patch("app.services.processing_service.subprocess.Popen") as launch, \
             self.assertLogs("app.services.processing_service", level="ERROR") as captured:
            process = launch.return_value
            process.stdout = io.StringIO("Traceback (most recent call last):\nModuleNotFoundError: No module named 'pandas'\n")
            process.wait.return_value = 1
            worker.run()
        self.assertFalse(results[0].completed)
        self.assertIn("ModuleNotFoundError: No module named 'pandas'", results[0].errors)
        self.assertIn("No module named 'pandas'", "\n".join(captured.output))
        self.assertIn("auto_event_trigger.py failed with code 1", "\n".join(captured.output))


if __name__ == "__main__":
    unittest.main()
