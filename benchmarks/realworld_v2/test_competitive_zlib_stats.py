"""Regression controls for the actual compiler-cache counter interface."""
import unittest
from unittest.mock import patch
from pathlib import Path
import subprocess
import competitive_zlib as z

class CcacheCounterTests(unittest.TestCase):
    def test_tab_format_and_delta(self):
        a = z.parse_ccache_stats("direct_cache_hit\t7\npreprocessed_cache_hit\t3\ncache_miss\t2\n")
        b = z.parse_ccache_stats("direct_cache_hit\t8\npreprocessed_cache_hit\t3\ncache_miss\t2\n")
        self.assertEqual(z.stats_delta(a,b)["direct_cache_hit"],1)

    def test_invalid_payload_fails_closed(self):
        for raw in ("", "{}", "direct_cache_hit\t0\n", "direct_cache_hit\tbad\npreprocessed_cache_hit\t0\n",
                    "direct_cache_hit\t1\ndirect_cache_hit\t2\npreprocessed_cache_hit\t0\n",
                    "direct_cache_hit\t-1\npreprocessed_cache_hit\t0\n"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                z.parse_ccache_stats(raw)

    def test_subprocess_failure_not_a_miss(self):
        with patch.object(z.subprocess, "run", side_effect=subprocess.CalledProcessError(1, ["ccache"])):
            with self.assertRaises(subprocess.CalledProcessError):
                z.ccache_stats(Path("ccache"), {})

    def test_legacy_compatible_invocation(self):
        with patch.object(z.subprocess, "run", return_value=subprocess.CompletedProcess([],0,"direct_cache_hit\t1\npreprocessed_cache_hit\t0\n","")) as run:
            self.assertEqual(z.ccache_stats(Path("ccache"), {})["direct_cache_hit"],1)
            self.assertEqual(run.call_args.args[0],["ccache","--print-stats"])
            self.assertTrue(run.call_args.kwargs["check"])

if __name__ == "__main__":
    unittest.main()
