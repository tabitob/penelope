#!/usr/bin/env python3
"""Docker test: real sudo password prompt answered through MCP send_input.

The agent starts `sudo -S` in the shared interactive PTY, waits for the
Password prompt, then sends the password. The input must also be mirrored to
the attached human terminal. A generic shell `read` prompt is checked too.
"""

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import ALPINE_REVERSE_SHELL, PenelopeProcess  # noqa: E402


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


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--target-image", default="penelope-target-sudo")
	parser.add_argument("--workdir", default="/home/tester")
	args = parser.parse_args()

	p = PenelopeProcess()
	try:
		p.start()
		p.start_docker_target(
			args.target_image,
			ALPINE_REVERSE_SHELL.format(port=p.listener_port),
			workdir=args.workdir,
		)
		session = p.wait_session()
		sid = session["id"]
		p.wait_upgrade()
		if "Interacting with session" not in p.text():
			p.write(f"interact {sid}\n")
			assert p.wait_text("Interacting with session", 15), p.text()[-3000:]
		time.sleep(0.4)
		p.pump(0.3)

		# Generic shell prompt in Alpine/busybox ash.
		thread, box = start_exec(p, sid, 'read -r -p "ALPINE_IN: " x; echo; echo ALPINE_GOT=$x')
		assert wait_for_text(p, "ALPINE_IN:"), p.text()[-3000:]
		p.call_tool("send_input", {"session_id": sid, "input": "ash-ok"})
		result = finish_exec(thread, box)
		assert "ALPINE_GOT=ash-ok" in result["output"], result

		# Create a user whose sudo requires a password (tester has NOPASSWD).
		setup = (
			"sudo -n sh -c \"adduser -D -u 1001 alice 2>/dev/null || true; "
			"echo 'alice:alicepass' | /usr/sbin/chpasswd; "
			"grep -q '^alice ' /etc/sudoers || echo 'alice ALL=(ALL) ALL' >> /etc/sudoers\""
		)
		p.call_tool("exec_in_session", {"session_id": sid, "command": setup, "mode": "session"})

		# Agent answers the real sudo password prompt.
		cmd = "sudo -n -u alice sh -c 'sudo -k; sudo -S -p \"Password: \" id'"
		thread, box = start_exec(p, sid, cmd)
		assert wait_for_text(p, "Password:"), p.text()[-3000:]
		sent = p.call_tool("send_input", {"session_id": sid, "input": "alicepass"})
		assert sent["sent"] == "input: alicepass + Enter", sent
		result = finish_exec(thread, box)
		assert "uid=0(root)" in result["output"], result
		p.pump(0.3)
		assert "[MCP] input: alicepass + Enter" in p.text(), p.text()[-2000:]

		# Human answers the same kind of prompt while MCP exec is waiting.
		thread, box = start_exec(p, sid, cmd)
		assert wait_for_text(p, "Password:"), p.text()[-3000:]
		p.write("alicepass\n")
		result = finish_exec(thread, box)
		assert "uid=0(root)" in result["output"], result

		print("PASS interactive-docker-password-prompt")
	finally:
		p.close()


if __name__ == "__main__":
	sys.exit(main())
