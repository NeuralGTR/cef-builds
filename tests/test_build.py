import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1]))
import build


class Build(unittest.TestCase):
    def test_version_names_branch_and_commit(self):
        name, branch, commit = build.version()
        self.assertEqual((branch, commit), (name.split(".")[-2], name.split("+g")[1].split("+")[0]))
        with self.assertRaises(SystemExit):
            build.parse_version("158.0.7")

    def test_compiling_ends_in_the_state_the_next_job_reads(self):
        python = [sys.executable, "-c"]
        self.assertEqual(build.compile_until([*python, "pass"], 30), "finished")
        self.assertEqual(build.compile_until([*python, "raise SystemExit(1)"], 30), "failed")
        self.assertEqual(build.compile_until([*python, "import time; time.sleep(60)"], 0.5), "running")

    def test_a_tree_comes_back_as_it_was(self):
        with tempfile.TemporaryDirectory() as folder:
            tree, packed = Path(folder, "tree"), Path(folder, "packed")
            (tree / "out").mkdir(parents=True)
            (tree / "out/a.o").write_bytes(os.urandom(300_000))
            (tree / "tool").write_text("#!/bin/sh\n")
            (tree / "tool").chmod(0o755)
            (tree / "link").symlink_to("out/a.o")
            os.utime(tree / "out/a.o", ns=(1, 1_700_000_000_123_456_000))
            before = (tree / "out/a.o").read_bytes()
            with mock.patch.multiple(build, TREE=tree, PACKED=packed, PART_SIZE="100k"):
                build.pack()
                self.assertFalse(tree.exists())
                self.assertGreater(len(list(packed.glob("part-*"))), 2)
                build.unpack()
                self.assertEqual((tree / "out/a.o").read_bytes(), before)
                self.assertEqual((tree / "out/a.o").stat().st_mtime_ns, 1_700_000_000_123_456_000)
                self.assertTrue(os.access(tree / "tool", os.X_OK))
                self.assertEqual(os.readlink(tree / "link"), "out/a.o")
                build.pack()
                part = min(packed.glob("part-*"))
                part.write_bytes(b"x" + part.read_bytes()[1:])
                with self.assertRaises(SystemExit):
                    build.unpack()


if __name__ == "__main__":
    unittest.main()
