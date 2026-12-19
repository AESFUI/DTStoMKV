import subprocess
import sys
import unittest

from dtstomkv import __version__


class VersionTests(unittest.TestCase):
    def test_cli_version_without_gui_or_conversion(self):
        self.assertRegex(__version__, r"^\d+\.\d{2}$")
        result = subprocess.run([sys.executable, "-m", "dtstomkv", "--version"],
                                capture_output=True, check=True)
        self.assertEqual(result.stdout.decode().strip(), f"DTStoMKV {__version__}")
