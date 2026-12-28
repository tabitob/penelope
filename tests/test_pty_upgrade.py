#!/usr/bin/env python3
"""End-to-end PTY upgrade + MCP same-session test.

Runs Penelope on the host and connects a reverse shell from a Docker target
(--target-image) or a local shell (default).  Verifies that:

* Python targets get the Python agent (PTY).
* Targets without Python upgrade to a PTY through script/perl/socat/expect/ruby.
* Targets with no PTY allocator fall back to Readline/Raw without breaking.
* MCP exec/upload/download run inside the interactive shell (same session).
"""

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness import (  # noqa: E402
	ALPINE_REVERSE_SHELL,
	BASH_REVERSE_SHELL,
	PenelopeProcess,
)


def check(condition, message, penelope=None):
	if condition:
		return
	detail = message
	if penelope is not None:
		detail += "\n--- penelope output (tail) ---\n" + penelope.text()[-3000:]
		logs = penelope.docker_logs()
		if logs:
			detail += "\n--- docker logs ---\n" + logs[-2000:]
	raise AssertionError(detail)


def run(args):
	hide_bins = [b.strip() for b in (args.hide_bins or "").split(",") if b.strip()]
	penelope = PenelopeProcess(hide_bins=hide_bins)
	try:
		penelope.start()
		reverse_cmd = args.reverse_shell
		if not reverse_cmd:
			reverse_cmd = ALPINE_REVERSE_SHELL if args.target_image else BASH_REVERSE_SHELL
		reverse_cmd = reverse_cmd.format(port=penelope.listener_port)
		if args.target_image:
			penelope.start_docker_target(
				args.target_image,
				reverse_cmd,
				workdir=args.workdir,
				user=args.user,
			)
		else:
			penelope.start_local_target(reverse_cmd, cwd=args.workdir)

		session = penelope.wait_session()
		sid = session["id"]
		output = penelope.wait_upgrade()
		info = penelope.call_tool("get_session_info", {"session_id": sid, "refresh": False})

		expected = (args.expect_tool or "").strip().lower()
		if expected == "agent":
			check(info["agent"] is True, f"expected Python agent, got {info}", penelope)
			check(info["type"] == "PTY", f"expected PTY, got {info['type']}", penelope)
			check("Agent deployed via" in output, "missing 'Agent deployed via' log", penelope)
		elif expected == "fallback":
			check(info["type"] in ("Readline", "Raw"), f"expected fallback shell, got {info['type']}", penelope)
			check(not info["pty_ready"], "fallback shell unexpectedly marked pty_ready", penelope)
			check(
				"Readline support enabled" in output or "Falling back to Raw shell" in output,
				"missing fallback log line",
				penelope,
			)
		else:
			check(expected, "pass --expect-tool <tool>|agent|fallback", penelope)
			check(info["agent"] is False, f"expected no Python agent, got {info}", penelope)
			check(info["type"] == "PTY", f"expected PTY via {expected}, got {info['type']}", penelope)
			check(info["pty_ready"] is True, "PTY not marked pty_ready", penelope)
			check(
				f"PTY upgraded via {expected}" in output,
				f"missing 'PTY upgraded via {expected}' log",
				penelope,
			)

		tty = penelope.call_tool("exec_in_session", {
			"session_id": sid, "command": "tty", "mode": "session",
		})["output"].strip()
		if expected in ("fallback",):
			check(not tty.startswith("/dev/pts/"), f"fallback shell unexpectedly has a PTY: {tty!r}", penelope)
		else:
			check(tty.startswith("/dev/pts/"), f"expected a PTY tty, got {tty!r}", penelope)

		usable = penelope.call_tool("exec_in_session", {
			"session_id": sid, "command": "echo PENELOPE_OK", "mode": "session",
		})["output"]
		check("PENELOPE_OK" in usable, f"session not usable via MCP: {usable!r}", penelope)

		# --- MCP same-session semantics -----------------------------------
		# Make sure the session is attached so we can act as the human user.
		if "Interacting with session" not in penelope.text():
			penelope.write(f"interact {sid}\n")
			deadline = time.time() + 10
			while time.time() < deadline:
				penelope.pump(0.1)
				if "Interacting with session" in penelope.text():
					break
			check("Interacting with session" in penelope.text(), "could not attach session", penelope)

		penelope.write("cd /; export PENELOPE_SESSION_MARKER=from_human\n")
		probe = "pwd; echo VAR=$PENELOPE_SESSION_MARKER"
		session_out = ""
		deadline = time.time() + 12
		while time.time() < deadline:
			penelope.pump(0.2)
			session_out = penelope.call_tool("exec_in_session", {
				"session_id": sid, "command": probe, "mode": "session",
			})["output"]
			lines = [line.strip() for line in session_out.replace("\r", "").splitlines()]
			if "/" in lines and "VAR=from_human" in session_out:
				break
			time.sleep(0.3)
		lines = [line.strip() for line in session_out.replace("\r", "").splitlines()]
		check("/" in lines, f"session mode did not see human cd /: {session_out!r}", penelope)
		check("VAR=from_human" in session_out, f"session mode did not see human env: {session_out!r}", penelope)

		refreshed = penelope.call_tool("get_session_info", {"session_id": sid})
		check(refreshed["cwd"] == "/", f"get_session_info did not refresh cwd: {refreshed}", penelope)

		if info["agent"]:
			agent_out = penelope.call_tool("exec_in_session", {
				"session_id": sid, "command": probe, "mode": "agent",
			})["output"]
			check("from_human" not in agent_out, f"agent mode unexpectedly inherited shell env: {agent_out!r}", penelope)

		# --- MCP same-session upload/download -----------------------------
		if info["type"] == "PTY":
			with tempfile.NamedTemporaryFile(delete=False, prefix="penelope-mcp-", suffix=".txt") as f:
				f.write(b"penelope-same-session-upload\n")
				local_path = f.name
			os.chmod(local_path, 0o644)
			name = os.path.basename(local_path)
			try:
				uploaded = penelope.call_tool("upload_to_session", {
					"session_id": sid, "local_path": local_path, "remote_path": "/tmp",
					"same_session": True,
				})
				check(uploaded.get("uploaded"), f"upload failed: {uploaded}", penelope)
				content = penelope.call_tool("exec_in_session", {
					"session_id": sid, "command": f"cat /tmp/{name}", "mode": "session",
				})["output"]
				check("penelope-same-session-upload" in content, f"uploaded content mismatch: {content!r}", penelope)
				downloaded = penelope.call_tool("download_from_session", {
					"session_id": sid, "remote_path": f"/tmp/{name}", "same_session": True,
				})
				paths = downloaded.get("downloaded") or []
				check(paths, f"download failed: {downloaded}", penelope)
				data = Path(paths[0]).read_bytes()
				check(b"penelope-same-session-upload" in data, f"downloaded content mismatch: {data!r}", penelope)
			finally:
				try:
					os.unlink(local_path)
				except OSError:
					pass

		print(
			f"PASS target={args.target_image or 'local'} "
			f"expect={expected or 'fallback'} type={info['type']} agent={info['agent']} tty={tty}"
		)
	finally:
		penelope.close()


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--target-image", help="Docker image to run the target shell in (omit for local target)")
	parser.add_argument("--expect-tool", required=True, help="script|perl|socat|expect|ruby|agent|fallback")
	parser.add_argument("--reverse-shell", help="Reverse shell command template with {port}")
	parser.add_argument("--workdir", default="/tmp")
	parser.add_argument("--user", help="Docker --user value for the target container")
	parser.add_argument("--hide-bins", default="", help="Comma-separated binaries to hide from Penelope (-N)")
	args = parser.parse_args()
	try:
		run(args)
	except Exception as e:
		print(f"FAIL: {e}", file=sys.stderr)
		return 1
	return 0


if __name__ == "__main__":
	sys.exit(main())
