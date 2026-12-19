"""Headless controller fixture. gui_smoke.py checks each native adapter separately."""
import threading
import time
import unittest
from unittest.mock import Mock

from dtstomkv.gui import Controller


class GuiCase(unittest.TestCase):
    def setUp(self):
        self.view = Mock()
        self.window = Controller(self.view)
        self.errors = []
        self.states = []
        self.messages = []
        self.view.set.side_effect = lambda key, value: self.states.append((key, value))
        self.view.append.side_effect = self.messages.append
        self.view.error.side_effect = lambda text: self.errors.append((text, threading.current_thread()))

    def finish_task(self):
        deadline = time.monotonic() + 30
        while self.window.running and time.monotonic() < deadline:
            self.window.pump()
            time.sleep(0.01)
        self.assertFalse(self.window.running)
