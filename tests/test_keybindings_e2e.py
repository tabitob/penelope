#!/usr/bin/env python3
"""End-to-end test for JSON config keybindings in a real Penelope PTY."""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import BASH_REVERSE_SHELL, PenelopeProcess  # noqa: E402


def wait_count(p, needle, count, timeout=15):
	deadline = time.time() + timeout
	while time.time() < deadline:
		p.pump(0.1)
		if p.text().count(needle) > count:
			return True
	return False


def wait_exit(p, timeout=8):
	try:
		rc = p.proc.wait(timeout=timeout)
		return True, rc
	except Exception:
		return False, None


def main():
	p = PenelopeProcess(mcp=False)
	target = None
	try:
		cfgdir = Path(p.home) / ".penelope"
		cfgdir.mkdir(parents=True, exist_ok=True)
		cfg = cfgdir / "config.json"
		cfg.write_text(json.dumps({
			"keybindings": {
				"detach": "Ctrl+P",
				"menu_shortcuts": {"Ctrl+G": "config"},
			}
		}), encoding="utf-8")
		os.chmod(cfg, 0o600)

		p.start()
		p.write("m")
		assert p.wait_text("(Penelope)>", 10), p.text()[-3000:]

		p.output = b""
		p.write(b"\x07")  # Ctrl+G -> config menu shortcut
		assert p.wait_text("Config file:", 8), p.text()[-3000:]
		assert "Detach key: Ctrl+P" in p.text(), p.text()[-3000:]

		target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		assert p.wait_text("Session ID", 25), p.text()[-3000:]
		p.write("interact 1\n")
		assert p.wait_text("Interacting with session", 15), p.text()[-3000:]

		before = p.text().count("Session detached")
		p.write(b"\x10")  # configured detach key Ctrl+P
		assert wait_count(p, "Session detached", before, 8), p.text()[-3000:]

		p.write("exit\n")
		assert p.wait_text("Exit Penelope?", 8), p.text()[-3000:]
		p.write("y\n")
		ok, rc = wait_exit(p, 8)
		assert ok and rc == 0, f"Penelope did not exit cleanly (ok={ok}, rc={rc})\n{p.text()[-3000:]}"
		print("PASS keybindings-detach-and-menu-shortcut")
	finally:
		if target is not None:
			try:
				target.kill()
				target.wait(timeout=2)
			except Exception:
				pass
		p.close()


if __name__ == "__main__":
	sys.exit(main())
