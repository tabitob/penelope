#!/usr/bin/env python3
"""Regression tests for listener stalls and exit hangs.

1. Spamming SIGWINCH while detaching/attaching must not deadlock the Core
   thread (upstream issue #155): a new client must still be accepted and the
   process must exit cleanly.
2. A silent TCP client stuck in shell detection must not keep the process alive
   after quitting the listener.
"""

import os
import signal
import socket
import sys
import threading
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


def test_sigwinch_deadlock():
	p = PenelopeProcess(mcp=False)
	targets = []
	try:
		p.start()
		target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		targets.append(target)
		assert p.wait_text("Interacting with session", 25), p.text()[-3000:]

		stop = threading.Event()

		def spam():
			while not stop.is_set():
				try:
					os.kill(p.proc.pid, signal.SIGWINCH)
				except ProcessLookupError:
					break
				time.sleep(0.001)

		th = threading.Thread(target=spam, daemon=True)
		th.start()
		try:
			for _ in range(6):
				before = p.text().count("Session detached")
				p.write(b"\x1b[24~")
				assert wait_count(p, "Session detached", before, 8), p.text()[-3000:]
				before = p.text().count("Interacting with session")
				p.write("interact 1\n")
				assert wait_count(p, "Interacting with session", before, 8), p.text()[-3000:]
		finally:
			stop.set()
			th.join(timeout=2)

		# Detach and make sure the Core loop is still accepting new clients.
		before = p.text().count("Session detached")
		p.write(b"\x1b[24~")
		assert wait_count(p, "Session detached", before, 8), p.text()[-3000:]

		before = p.text().count("New Reverse Shell")
		target2 = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		targets.append(target2)
		assert wait_count(p, "New Reverse Shell", before, 15), (
			"listener did not accept a new client after SIGWINCH stress\n" + p.text()[-3000:]
		)

		# Exit through the Main Menu with sessions still alive.
		p.write("exit\n")
		assert p.wait_text("Exit Penelope?", 8), p.text()[-3000:]
		p.write("y\n")
		ok, rc = wait_exit(p, 8)
		assert ok and rc == 0, f"Penelope did not exit cleanly (ok={ok}, rc={rc})\n{p.text()[-3000:]}"
		print("PASS sigwinch-deadlock listener-accepts-and-exits")
	finally:
		for t in targets:
			try:
				t.kill()
				t.wait(timeout=2)
			except Exception:
				pass
		p.close()


def test_max_sessions_warning():
	p = PenelopeProcess(mcp=False, extra_args=["-C"])
	targets = []
	try:
		p.start()
		for _ in range(5):
			before = p.text().count("Session ID")
			targets.append(p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp"))
			assert wait_count(p, "Session ID", before, 15), p.text()[-3000:]
		before = p.text().count("Rejected")
		targets.append(p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp"))
		assert wait_count(p, "Rejected", before, 10), (
			"expected max_sessions rejection warning\n" + p.text()[-3000:]
		)
		time.sleep(0.5)
		p.pump(0.2)
		assert p.text().count("Session ID") == 5, p.text()[-3000:]
		print("PASS max-sessions-warning")
	finally:
		for t in targets:
			try:
				t.kill()
				t.wait(timeout=2)
			except Exception:
				pass
		p.close()


def test_sigterm_exit():
	p = PenelopeProcess(mcp=False)
	target = None
	try:
		p.start()
		target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd="/tmp")
		assert p.wait_text("Interacting with session", 25), p.text()[-3000:]
		p.proc.send_signal(signal.SIGTERM)
		ok, rc = wait_exit(p, 6)
		assert ok and rc == 0, f"Penelope hung on SIGTERM (ok={ok}, rc={rc})\n{p.text()[-3000:]}"
		print("PASS sigterm-exit")
	finally:
		if target is not None:
			try:
				target.kill()
				target.wait(timeout=2)
			except Exception:
				pass
		p.close()


def test_pending_connection_exit():
	p = PenelopeProcess(mcp=False)
	raw = None
	try:
		p.start()
		raw = socket.create_connection(("127.0.0.1", p.listener_port), timeout=5)
		time.sleep(0.5)
		p.write("q")
		ok, rc = wait_exit(p, 6)
		assert ok and rc == 0, f"Penelope hung on exit with a pending silent client (ok={ok}, rc={rc})\n{p.text()[-3000:]}"
		print("PASS pending-connection-exit")
	finally:
		if raw is not None:
			try:
				raw.close()
			except OSError:
				pass
		p.close()


def main():
	test_sigwinch_deadlock()
	test_max_sessions_warning()
	test_sigterm_exit()
	test_pending_connection_exit()
	return 0


if __name__ == "__main__":
	sys.exit(main())
