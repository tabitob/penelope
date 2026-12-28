#!/usr/bin/env python3
"""MCP menu control and same-session visibility test.

Starts Penelope without --mcp, enables MCP from the Main Menu, attaches to a
live session, and verifies that MCP session-mode commands run in the human's
shell *and* are mirrored into the attached terminal.
"""

import json
import sys
import time
import urllib.error
import urllib.request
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
		p.start()
		p.write("m")
		assert p.wait_text("(Penelope)>", 10), p.text()[-3000:]

		p.output = b""
		p.write("mcp status\n")
		assert p.wait_text("MCP server: not running", 8), p.text()[-3000:]

		p.write(f"mcp on -p {p.mcp_port} -t {p.token}\n")
		assert p.wait_text("MCP server listening", 10), p.text()[-3000:]
		p.wait_mcp_ready(10)
		assert p.call_tool("list_sessions")["sessions"] == []

		# Config persistence and protocol/auth checks.
		mcp_cfg = Path(p.home) / ".penelope" / "mcp.json"
		assert mcp_cfg.exists(), f"mcp.json was not persisted: {mcp_cfg}"
		assert (mcp_cfg.stat().st_mode & 0o777) == 0o600, oct(mcp_cfg.stat().st_mode)
		saved = json.loads(mcp_cfg.read_text(encoding="utf-8"))
		assert saved["port"] == p.mcp_port and saved["token"] == p.token, saved
		bad = urllib.request.Request(
			f"http://127.0.0.1:{p.mcp_port}/",
			data=b"{}",
			headers={"Content-Type": "application/json", "Authorization": "Bearer wrong-token"},
		)
		try:
			urllib.request.urlopen(bad, timeout=5)
			raise AssertionError("unauthorized MCP request was accepted")
		except urllib.error.HTTPError as e:
			assert e.code == 401, e.code
		tools = {t["name"] for t in p.mcp_request("tools/list")["result"]["tools"]}
		assert tools == {
			"list_sessions", "get_session_info", "exec_in_session", "send_input",
			"kill_session", "upload_to_session", "download_from_session",
		}, tools

		target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		assert p.wait_text("Session ID", 25), p.text()[-3000:]
		p.write("interact 1\n")
		assert p.wait_text("Interacting with session", 15), p.text()[-3000:]
		time.sleep(0.5)
		p.pump(0.3)

		# Human changes shell state; MCP must see it.
		p.write("cd /tmp; export PENELOPE_HUMAN_MARK=yes\n")
		deadline = time.time() + 8
		state = None
		while time.time() < deadline:
			p.pump(0.2)
			state = p.call_tool("exec_in_session", {
				"session_id": 1,
				"command": "pwd; echo MARK=$PENELOPE_HUMAN_MARK",
				"mode": "session",
			})["output"]
			if "/tmp" in state and "MARK=yes" in state:
				break
			time.sleep(0.3)
		assert "/tmp" in state and "MARK=yes" in state, f"state not shared: {state!r}\n{p.text()[-3000:]}"

		# The human terminal must show the MCP command and output too.
		p.pump(0.2)
		p.output = b""
		result = p.call_tool("exec_in_session", {
			"session_id": 1,
			"command": "echo MIRROR_TEST_123",
			"mode": "session",
		})
		assert "MIRROR_TEST_123" in result["output"], result
		deadline = time.time() + 5
		while time.time() < deadline:
			p.pump(0.2)
			if "[MCP] echo MIRROR_TEST_123" in p.text() and "MIRROR_TEST_123" in p.text():
				break
		text = p.text()
		assert "[MCP] echo MIRROR_TEST_123" in text, f"missing mirrored command:\n{text[-3000:]}"
		assert "MIRROR_TEST_123" in text, f"missing mirrored output:\n{text[-3000:]}"

		# A timed-out command must reset routing and leave the session usable.
		try:
			p.call_tool("exec_in_session", {
				"session_id": 1, "command": "sleep 2", "mode": "session", "timeout": 0.2,
			})
			raise AssertionError("timed-out MCP command did not return an error")
		except RuntimeError as e:
			assert "exec failed" in str(e), e
		after = p.call_tool("exec_in_session", {
			"session_id": 1, "command": "echo AFTER_TIMEOUT", "mode": "session",
		})
		assert "AFTER_TIMEOUT" in after["output"], after

		# Detach, inspect and stop MCP from the menu.
		p.write(b"\x1b[24~")
		assert p.wait_text("Session detached", 10), p.text()[-3000:]
		p.output = b""
		p.write("mcp status\n")
		assert p.wait_text("MCP server: running", 8), p.text()[-3000:]

		p.output = b""
		p.write("mcp restart\n")
		assert p.wait_text("MCP server stopped", 8), p.text()[-3000:]
		assert p.wait_text("MCP server listening", 8), p.text()[-3000:]
		p.wait_mcp_ready(10)
		assert any(s["id"] == 1 for s in p.call_tool("list_sessions")["sessions"])

		p.output = b""
		p.write("mcp off\n")
		assert p.wait_text("MCP server stopped", 8), p.text()[-3000:]
		try:
			p.call_tool("list_sessions")
			raise AssertionError("MCP server still reachable after 'mcp off'")
		except AssertionError:
			raise
		except Exception:
			pass
		p.output = b""
		p.write("mcp off\n")
		assert p.wait_text("MCP server is not running", 8), p.text()[-3000:]

		p.write("exit\n")
		assert p.wait_text("Exit Penelope?", 8), p.text()[-3000:]
		p.write("y\n")
		ok, rc = wait_exit(p, 8)
		assert ok and rc == 0, f"Penelope did not exit cleanly (ok={ok}, rc={rc})\n{p.text()[-3000:]}"
		print("PASS mcp-menu-start-mirror-and-stop")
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
