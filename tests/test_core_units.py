#!/usr/bin/env python3
"""Unit tests for Core/Channel primitives that protect the event loop."""

import os
import select
import sys
import tempfile
import time
import unittest
from pathlib import Path

_TMP_HOME = tempfile.mkdtemp(prefix="penelope-core-test-")
os.environ["HOME"] = _TMP_HOME
os.environ.pop("SUDO_USER", None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import penelope  # noqa: E402


class CoreUnitTests(unittest.TestCase):
	def test_channel_write_never_blocks_core(self):
		ch = penelope.Channel()
		data = b"x" * (256 * 1024)
		try:
			start = time.monotonic()
			ch.write(data)
			elapsed = time.monotonic() - start
			self.assertLess(elapsed, 0.5, "Channel.write blocked the caller")
			out = bytearray()
			deadline = time.time() + 5
			while len(out) < len(data) and time.time() < deadline:
				ready, _, _ = select.select([ch], [], [], 0.5)
				if ready:
					out += ch.read()
			self.assertEqual(bytes(out), data)
		finally:
			ch.close()

	def test_select_ready_falls_back_to_poll_for_high_fds(self):
		if not hasattr(select, "poll"):
			self.skipTest("select.poll not available")
		r, w = os.pipe()
		high = 1025
		class _Fd:
			def fileno(self):
				return high
		try:
			os.dup2(r, high)
		except OSError:
			os.close(r)
			os.close(w)
			self.skipTest(f"cannot allocate fd {high}")
		os.close(r)
		core = penelope.Core()
		try:
			os.write(w, b"x")
			ready, _, _ = core._select_ready([_Fd()], [], 1)
			self.assertEqual(len(ready), 1)
		finally:
			os.close(high)
			os.close(w)
			core.control.close()
			os.close(core.winch_r)
			os.close(core.winch_w)


if __name__ == "__main__":
	unittest.main()
