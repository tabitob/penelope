#!/usr/bin/env python3
"""Interactive MCP input tests: human and agent can drive the same PTY.

Covers generic prompts (not only passwords), no-echo prompts, input without
Enter, Ctrl-C/Ctrl-D, concurrent human+agent input, non-agent PTY sessions,
and a small round-trip benchmark.
"""

import sys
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


def start_session(p, cwd="/tmp"):
	target = p.start_local_target(BASH_REVERSE_SHELL.format(port=p.listener_port), cwd=cwd)
	session = p.wait_session()
	sid = session["id"]
	p.wait_upgrade()
	if "Interacting with session" not in p.text():
		p.write(f"interact {sid}\n")
		assert p.wait_text("Interacting with session", 15), p.text()[-3000:]
	time.sleep(0.4)
	p.pump(0.3)
	return target, sid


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


def run_agent_tests():
	p = PenelopeProcess()
	target = None
	try:
		p.start()
		target, sid = start_session(p)

		# 1. No-echo prompt (password-like) answered by the agent.
		thread, box = start_exec(p, sid, 'read -s -p "PW_A1: " pw; echo; echo GOT=$pw')
		assert wait_for_text(p, "PW_A1:"), p.text()[-3000:]
		sent = p.call_tool("send_input", {"session_id": sid, "input": "s3cr3t"})
		assert sent["sent"] == "input: s3cr3t + Enter", sent
		result = finish_exec(thread, box)
		assert "GOT=s3cr3t" in result["output"], result
		p.pump(0.3)
		assert "[MCP] input: s3cr3t + Enter" in p.text(), p.text()[-2000:]

		# 2. Prompt answered by the human while MCP exec is waiting.
		thread, box = start_exec(p, sid, 'read -r -p "HUMAN_B2: " h; echo; echo HUMAN_GOT=$h')
		assert wait_for_text(p, "HUMAN_B2:"), p.text()[-3000:]
		p.write("from-human\n")
		result = finish_exec(thread, box)
		assert "HUMAN_GOT=from-human" in result["output"], result
		p.pump(0.3)
		assert "HUMAN_GOT=from-human" in p.text(), p.text()[-2000:]

		# 3. Both sides answer different prompts of the same command.
		thread, box = start_exec(p, sid, 'read -r -p "ONE_C3: " a; read -r -p "TWO_C3: " b; echo; echo PAIR=$a,$b')
		assert wait_for_text(p, "ONE_C3:"), p.text()[-3000:]
		p.call_tool("send_input", {"session_id": sid, "input": "first"})
		assert wait_for_text(p, "TWO_C3:"), p.text()[-3000:]
		p.write("second\n")
		result = finish_exec(thread, box)
		assert "PAIR=first,second" in result["output"], result

		# 4. Input without Enter (read -n).
		thread, box = start_exec(p, sid, 'read -n 3 -p "CODE_E5: " c; echo; echo CODE=$c')
		assert wait_for_text(p, "CODE_E5:"), p.text()[-3000:]
		sent = p.call_tool("send_input", {"session_id": sid, "input": "abc", "enter": False})
		assert sent["sent"] == "input: abc", sent
		result = finish_exec(thread, box)
		assert "CODE=abc" in result["output"], result
		p.pump(0.3)
		assert "[MCP] input: abc\r\n" in p.text() or "[MCP] input: abc\n" in p.text(), p.text()[-2000:]

		# 5. Agent sends Ctrl-C: exec must return quickly as interrupted.
		thread, box = start_exec(p, sid, "sleep 60", timeout=20)
		time.sleep(0.8)
		p.call_tool("send_input", {"session_id": sid, "key": "Ctrl-C"})
		started = time.time()
		result = finish_exec(thread, box, timeout=5)
		assert result.get("interrupted") is True, result
		assert time.time() - started < 3, "Ctrl-C did not unblock exec"
		p.pump(0.3)
		assert "[MCP] key: Ctrl+C" in p.text(), p.text()[-2000:]
		alive = p.call_tool("exec_in_session", {"session_id": sid, "command": "echo ALIVE_C4", "mode": "session"})
		assert "ALIVE_C4" in alive["output"], alive

		# 6. Human sends Ctrl-C while MCP exec is running.
		thread, box = start_exec(p, sid, "sleep 60", timeout=20)
		time.sleep(0.8)
		p.write(b"\x03")
		started = time.time()
		result = finish_exec(thread, box, timeout=5)
		assert result.get("interrupted") is True, result
		assert time.time() - started < 3, "human Ctrl-C did not unblock exec"
		alive = p.call_tool("exec_in_session", {"session_id": sid, "command": "echo ALIVE_H4", "mode": "session"})
		assert "ALIVE_H4" in alive["output"], alive

		# 7. Line input + EOF (Ctrl-D).
		thread, box = start_exec(p, sid, "cat", timeout=15)
		time.sleep(0.6)
		p.call_tool("send_input", {"session_id": sid, "input": "hello-cat"})
		time.sleep(0.4)
		p.call_tool("send_input", {"session_id": sid, "key": "Ctrl-D"})
		result = finish_exec(thread, box, timeout=8)
		assert "hello-cat" in result["output"], result
		p.pump(0.3)
		assert "[MCP] key: Ctrl+D" in p.text(), p.text()[-2000:]

		# 8. Human starts an interactive command; agent answers it.
		p.write("read -r -p 'HUMAN_START_G7: ' v; echo; echo HUMAN_START_GOT=$v\n")
		assert wait_for_text(p, "HUMAN_START_G7:"), p.text()[-3000:]
		p.call_tool("send_input", {"session_id": sid, "input": "agent-answer"})
		assert wait_for_text(p, "HUMAN_START_GOT=agent-answer"), p.text()[-3000:]
		p.pump(0.3)
		assert "[MCP] input: agent-answer + Enter" in p.text(), p.text()[-2000:]

		# 9. Multi-line heredoc, multi-line script and trailing comment.
		heredoc = "cat <<'EOF'\nHEREDOC_LINE_1\nHEREDOC_LINE_2\nEOF\necho AFTER_HEREDOC"
		result = p.call_tool("exec_in_session", {"session_id": sid, "command": heredoc, "mode": "session"})
		for needle in ("HEREDOC_LINE_1", "HEREDOC_LINE_2", "AFTER_HEREDOC"):
			assert needle in result["output"], result
		comment = p.call_tool("exec_in_session", {
			"session_id": sid, "command": "echo COMMENT_OK # trailing comment", "mode": "session",
		})
		assert "COMMENT_OK" in comment["output"], comment
		multi = p.call_tool("exec_in_session", {
			"session_id": sid, "command": "X=one\necho MULTI=$X", "mode": "session",
		})
		assert "MULTI=one" in multi["output"], multi
		p.pump(0.3)
		assert "[MCP] cat <<'EOF'" in p.text(), p.text()[-2000:]

		# 10. Validation errors.
		for bad in ({}, {"key": "NotAKey"}, {"input": 123}):
			try:
				p.call_tool("send_input", {"session_id": sid, **bad})
				raise AssertionError(f"send_input accepted invalid args: {bad}")
			except RuntimeError:
				pass

		# 11. Round-trip benchmark.
		rounds = 10
		total = 0.0
		for i in range(rounds):
			prompt = f"BENCH_{i}: "
			cmd = f'read -r -p "{prompt}" v; echo; echo BENCH_GOT_{i}=$v'
			thread, box = start_exec(p, sid, cmd, timeout=10)
			assert wait_for_text(p, prompt, timeout=10), p.text()[-3000:]
			t0 = time.perf_counter()
			p.call_tool("send_input", {"session_id": sid, "input": f"v{i}"})
			result = finish_exec(thread, box, timeout=8)
			elapsed = time.perf_counter() - t0
			total += elapsed
			assert f"BENCH_GOT_{i}=v{i}" in result["output"], result
		print(f"BENCH agent prompt roundtrips: n={rounds} total={total:.2f}s avg={total/rounds*1000:.1f}ms")
		print("PASS interactive-agent")
	finally:
		if target is not None:
			try:
				target.kill()
				target.wait(timeout=2)
			except Exception:
				pass
		p.close()


def run_non_agent_tests():
	# Force a non-Python PTY upgrade (script) to verify send_input works there too.
	p = PenelopeProcess(hide_bins=["python", "python3", "perl", "socat", "expect", "ruby"])
	target = None
	try:
		p.start()
		target, sid = start_session(p)
		thread, box = start_exec(p, sid, 'read -r -p "NA_F6: " x; echo; echo NA_GOT=$x')
		assert wait_for_text(p, "NA_F6:"), p.text()[-3000:]
		p.call_tool("send_input", {"session_id": sid, "input": "non-agent-ok"})
		result = finish_exec(thread, box)
		assert "NA_GOT=non-agent-ok" in result["output"], result
		p.pump(0.3)
		assert "[MCP] input: non-agent-ok + Enter" in p.text(), p.text()[-2000:]

		thread, box = start_exec(p, sid, "sleep 60", timeout=20)
		time.sleep(0.8)
		p.call_tool("send_input", {"session_id": sid, "key": "Ctrl-C"})
		result = finish_exec(thread, box, timeout=5)
		assert result.get("interrupted") is True, result
		alive = p.call_tool("exec_in_session", {"session_id": sid, "command": "echo NA_ALIVE", "mode": "session"})
		assert "NA_ALIVE" in alive["output"], alive
		print("PASS interactive-non-agent")
	finally:
		if target is not None:
			try:
				target.kill()
				target.wait(timeout=2)
			except Exception:
				pass
		p.close()


def main():
	run_agent_tests()
	run_non_agent_tests()
	return 0


if __name__ == "__main__":
	sys.exit(main())
