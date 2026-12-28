#!/usr/bin/env python3
"""MCP interaction with full-screen / TUI programs.

Verifies that the agent can drive vim, less and tmux through send_input while
exec_in_session waits, and that [MCP] input annotations do not corrupt the
alternate screen.
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import BASH_REVERSE_SHELL, PenelopeProcess  # noqa: E402


def wait_for_text(p, needle, timeout=10):
	deadline = time.time() + timeout
	while time.time() < deadline:
		p.pump(0.1)
		if needle in p.text():
			return True
	return False


def start_exec(p, sid, command, timeout=20):
	box = {}

	def worker():
		try:
			box["result"] = p.call_tool("exec_in_session", {
				"session_id": sid, "command": command, "mode": "session", "timeout": timeout,
			})
		except Exception as e:
			box["error"] = e

	thread = threading.Thread(target=worker, daemon=True)
	thread.start()
	return thread, box


def finish_exec(thread, box, timeout=10):
	thread.join(timeout)
	assert not thread.is_alive(), "exec_in_session did not return"
	if "error" in box:
		raise box["error"]
	return box["result"]


def test_vim(p, sid):
	if not shutil.which("vim"):
		print("SKIP vim (not installed)")
		return
	path = tempfile.mktemp(prefix="penelope-vim-", suffix=".txt")
	try:
		thread, box = start_exec(p, sid, f"export TERM=xterm-256color; vim -Nu NONE -n {shlex.quote(path)}")
		assert wait_for_text(p, "0,0-1", timeout=12) or wait_for_text(p, "~", timeout=5), p.text()[-3000:]
		p.output = b""
		p.call_tool("send_input", {"session_id": sid, "input": "i", "enter": False})
		time.sleep(0.2)
		p.call_tool("send_input", {"session_id": sid, "input": "HELLO_VIM", "enter": False})
		time.sleep(0.2)
		p.call_tool("send_input", {"session_id": sid, "key": "Escape"})
		time.sleep(0.2)
		p.call_tool("send_input", {"session_id": sid, "input": ":wq", "enter": True})
		finish_exec(thread, box, timeout=8)
		p.pump(0.3)
		assert Path(path).read_text(encoding="utf-8").strip() == "HELLO_VIM"
		assert b"[MCP]" not in p.output, "input annotation corrupted vim alternate screen"
		print("PASS fullscreen-vim")
	finally:
		try:
			os.unlink(path)
		except OSError:
			pass


def test_less(p, sid):
	if not shutil.which("less"):
		print("SKIP less (not installed)")
		return
	thread, box = start_exec(
		p, sid,
		"export TERM=xterm-256color; { printf 'LESS_START\\n'; seq 1 100; } | less",
	)
	assert wait_for_text(p, "LESS_START", timeout=10), p.text()[-3000:]
	p.output = b""
	p.call_tool("send_input", {"session_id": sid, "key": "q"})
	result = finish_exec(thread, box, timeout=8)
	p.pump(0.3)
	assert "LESS_START" in result["output"], result
	assert b"[MCP]" not in p.output, "input annotation corrupted less pager screen"
	print("PASS fullscreen-less")


def test_tmux(p, sid):
	if not shutil.which("tmux"):
		print("SKIP tmux (not installed)")
		return
	sock = f"penelope_test_{os.getpid()}_{os.urandom(3).hex()}"
	subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True)
	try:
		thread, box = start_exec(
			p, sid,
			f"export TERM=xterm-256color; tmux -L {shlex.quote(sock)} new-session -A -s probe 'sh'",
		)
		assert wait_for_text(p, "probe", timeout=12), p.text()[-3000:]
		time.sleep(0.5)
		p.pump(0.3)
		p.output = b""
		sent = p.call_tool("send_input", {"session_id": sid, "keys": ["Ctrl-b", "d"]})
		assert sent["sent"] == "keys: Ctrl+B, d", sent
		finish_exec(thread, box, timeout=8)
		p.pump(0.3)
		assert b"[MCP]" not in p.output, "input annotation corrupted tmux alternate screen"
		print("PASS fullscreen-tmux")
	finally:
		subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True)


def main():
	p = PenelopeProcess()
	target = None
	try:
		p.start()
		target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		session = p.wait_session()
		sid = session["id"]
		p.wait_upgrade()
		if "Interacting with session" not in p.text():
			p.write(f"interact {sid}\n")
			assert p.wait_text("Interacting with session", 15), p.text()[-3000:]
		time.sleep(0.4)
		p.pump(0.3)

		test_vim(p, sid)
		test_less(p, sid)
		test_tmux(p, sid)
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
