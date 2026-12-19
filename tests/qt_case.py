"""Use real Qt widgets without requiring an interactive display for unit tests."""
import os
import unittest

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from dtstomkv.gui import App


class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.qt = QApplication.instance() or QApplication([])
        cls.qt.setStyle("Fusion")

    def setUp(self):
        self.window = App()
        self.addCleanup(self.close_window)

    def close_window(self):
        self.window.close()
        self.finish_task()
        self.window.deleteLater()
        self.qt.processEvents()

    def finish_task(self):
        if self.window.worker:
            loop = QEventLoop()
            timer = QTimer(loop, singleShot=True)
            timer.timeout.connect(loop.quit)
            self.window.worker.finished.connect(loop.quit)
            timer.start(30000)
            if not self.window.worker.isFinished():
                loop.exec()
            self.qt.processEvents()
        self.assertIsNone(self.window.worker)
