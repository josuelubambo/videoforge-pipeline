import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tools import vf_limits


class LimitsTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.lock = Path(temp) / ".lock"
        self.enterContext(patch.object(vf_limits, "LOCK", self.lock))

    def test_timeout_and_nice(self):
        observed = self.lock.with_name("nice")
        result = vf_limits.execute([
            sys.executable, "-c",
            "import os, sys, time; open(sys.argv[1], 'w').write(str(os.nice(0))); time.sleep(5)",
            str(observed),
        ], timeout=.5)
        self.assertEqual(result["stop_reason"], "timeout")
        self.assertGreaterEqual(int(observed.read_text()), 10)
        self.assertGreaterEqual(result["wall_seconds"], .5)
        self.assertLess(result["wall_seconds"], 4)

    def test_memory_counts_descendant(self):
        snapshot = self.lock.with_name("tree.json")
        child = "import time; data = bytearray(8 * 1024**2); time.sleep(10)"
        command = (
            "import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', sys.argv[1]]); "
            "time.sleep(10)"
        )
        result = vf_limits.execute([sys.executable, "-c", command, child],
                                   rss_bytes=18 * 1024**2, timeout=4)
        snapshot.write_text(json.dumps(result))
        self.assertEqual(result["stop_reason"], "rss_limit")
        self.assertGreater(result["peak_rss_bytes"], 18 * 1024**2)
        self.assertLess(result["wall_seconds"], 4)

    def test_reaps_child_that_leaves_process_group(self):
        detached = "import time; time.sleep(10)"
        parent = ("import subprocess, sys; "
                  "subprocess.Popen([sys.executable, '-c', sys.argv[1]], "
                  "start_new_session=True)")
        result = vf_limits.execute([sys.executable, "-c", parent, detached], timeout=.4)
        self.assertEqual(result["stop_reason"], "timeout")
        self.assertLess(result["wall_seconds"], 4)

    def test_lock_serializes(self):
        import fcntl
        with self.lock.open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            marker = self.lock.with_name("ran")
            code = ("import sys; from pathlib import Path; from tools import vf_limits; "
                    "vf_limits.LOCK = Path(sys.argv[1]); "
                    "vf_limits.execute([sys.executable, '-c', sys.argv[2]])")
            write = f"from pathlib import Path; Path({str(marker)!r}).touch()"
            with subprocess.Popen([sys.executable, "-B", "-c", code, str(self.lock), write]) as worker:
                time.sleep(.2)
                self.assertFalse(marker.exists())
                fcntl.flock(held, fcntl.LOCK_UN)
                self.assertEqual(worker.wait(timeout=4), 0)
            self.assertTrue(marker.exists())
