"""The bridge must start on Windows, whose default text encoding is not UTF-8.

`graph.py` read its bundled scripts and skills with `Path.read_text()` and no encoding.
Windows decodes that as cp1252, and `graphs/dynamic.js` holds UTF-8 characters, so
importing `agentaus_bridge.graph` raised UnicodeDecodeError and the bridge (and its
background service) never started. The test reproduces it anywhere by starting Python
with a non-UTF-8 locale and UTF-8 mode switched off.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class GraphImportsWithoutUtf8Locale(unittest.TestCase):
    def test_graph_module_imports_under_a_non_utf8_locale(self):
        env = {
            **os.environ,
            "LC_ALL": "C",  # ASCII locale on macOS and Linux (Windows ignores it: cp1252)
            "PYTHONCOERCECLOCALE": "0",  # don't silently upgrade the C locale to UTF-8
            "PYTHONUTF8": "0",  # and don't switch on UTF-8 mode
        }
        result = subprocess.run(
            [sys.executable, "-X", "utf8=0", "-c", "import agentaus_bridge.graph"],
            cwd=REPO,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(result.returncode, 0, result.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
