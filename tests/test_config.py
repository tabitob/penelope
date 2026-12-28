#!/usr/bin/env python3
"""Unit tests for the JSON config file and keybinding parser."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_TMP_HOME = tempfile.mkdtemp(prefix="penelope-config-test-")
os.environ["HOME"] = _TMP_HOME
os.environ.pop("SUDO_USER", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import penelope  # noqa: E402


class ConfigTests(unittest.TestCase):
	def setUp(self):
		self.basedir = Path(tempfile.mkdtemp(prefix="penelope-config-"))
		penelope.options.basedir = self.basedir
		# Restore defaults touched by tests.
		penelope.options.escape = {"sequence": b"\x1b[24~", "key": "F12"}
		penelope.options.default_listener_port = 4444
		penelope.options.emojis = True
		penelope.options.mcp_host = ""
		penelope.options.mcp_port = 0
		penelope._menu_keybindings = []

	def tearDown(self):
		shutil.rmtree(self.basedir, ignore_errors=True)

	def write_config(self, data, mode=0o600):
		path = self.basedir / "config.json"
		path.write_text(json.dumps(data), encoding="utf-8")
		os.chmod(path, mode)
		return path

	def test_parse_keybindings(self):
		self.assertEqual(penelope.parse_keybinding("F12"), (b"\x1b[24~", "F12", ()))
		self.assertEqual(penelope.parse_keybinding("Ctrl+L"), (b"\x0c", "Ctrl+L", ()))
		self.assertEqual(penelope.parse_keybinding("Ctrl-C"), (b"\x03", "Ctrl+C", ()))
		self.assertEqual(penelope.parse_keybinding("Ctrl-D"), (b"\x04", "Ctrl+D", ()))
		self.assertEqual(penelope.parse_keybinding("Ctrl+]"), (b"\x1d", "Ctrl+]", ()))
		self.assertEqual(penelope.parse_keybinding("Alt+x"), (b"\x1bx", "Alt+x", ()))
		self.assertEqual(penelope.parse_keybinding("Enter"), (b"\r", "Enter", ()))
		self.assertEqual(penelope.parse_keybinding("Up"), (b"\x1b[A", "Up", ()))
		seq, label, alts = penelope.parse_keybinding("F1")
		self.assertEqual(seq, b"\x1bOP")
		self.assertIn(b"\x1b[11~", alts)
		self.assertRaises(ValueError, penelope.parse_keybinding, "NotAKey")

	def test_load_config(self):
		self.write_config({
			"options": {"default_listener_port": 9999, "emojis": False},
			"keybindings": {
				"detach": "Ctrl+P",
				"menu_shortcuts": {"Ctrl+G": "sessions"},
			},
			"mcp": {"host": "127.0.0.1", "port": 9998},
		})
		cfg = penelope.load_config()
		self.assertIsInstance(cfg, dict)
		self.assertEqual(penelope.options.default_listener_port, 9999)
		self.assertFalse(penelope.options.emojis)
		self.assertEqual(penelope.options.escape["sequence"], b"\x10")
		self.assertEqual(penelope.options.escape["key"], "Ctrl+P")
		self.assertEqual(penelope.options.mcp_host, "127.0.0.1")
		self.assertEqual(penelope.options.mcp_port, 9998)
		self.assertIn(("Ctrl+G", "sessions"), penelope._menu_keybindings)

	def test_escape_option_from_json(self):
		self.write_config({"options": {"escape": "Ctrl+]"}})
		penelope.load_config()
		self.assertEqual(penelope.options.escape["sequence"], b"\x1d")
		self.assertEqual(penelope.options.escape["key"], "Ctrl+]")

	def test_refuses_group_writable_config(self):
		self.write_config({"options": {"default_listener_port": 7777}}, mode=0o664)
		self.assertIsNone(penelope.load_config())
		self.assertEqual(penelope.options.default_listener_port, 4444)

	def test_config_init_template(self):
		penelope.menu.do_config("init")
		path = self.basedir / "config.json"
		self.assertTrue(path.exists())
		self.assertEqual(path.stat().st_mode & 0o777, 0o600)
		data = json.loads(path.read_text(encoding="utf-8"))
		self.assertIn("keybindings", data)
		self.assertIn("detach", data["keybindings"])
		self.assertIn("menu_shortcuts", data["keybindings"])


if __name__ == "__main__":
	unittest.main()
