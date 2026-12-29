import os
import re
import subprocess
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

    def test_every_system_is_built_under_the_name_its_archive_gets(self):
        """In a new process each, as the workflow starts it."""
        root = Path(build.__file__).parent
        look = "import build; print(build.archive_name(), build.CONFIG, build.ARCH_FLAG, build.SYSTEM.setting, *build.TARGETS)"
        want = {
            "macosarm64": "Release_GN_arm64 --arm64-build CEF_ENABLE_ARM64 cefclient",
            "macosx64": "Release_GN_x64 --x64-build CEF_ENABLE_AMD64 cefclient",
            "windows64": "Release_GN_x64 --x64-build CEF_ENABLE_AMD64 cefclient bootstrap bootstrapc",
            "windowsarm64": "Release_GN_arm64 --arm64-build CEF_ENABLE_ARM64 cefclient bootstrap bootstrapc",
            "linux64": "Release_GN_x64 --x64-build CEF_ENABLE_AMD64 cefclient chrome_sandbox",
            "linuxarm64": "Release_GN_arm64 --arm64-build CEF_ENABLE_ARM64 cefclient chrome_sandbox",
        }
        for name in ("build", "publish"):
            offered = re.search(r"options: \[(.*)\]", (root / f".github/workflows/{name}.yml").read_text())
            self.assertEqual(offered[1].split(", "), list(want))
        for system, its in want.items():
            env = {**os.environ, "CEF_SYSTEM": system}
            said = subprocess.run(
                [sys.executable, "-c", look], cwd=root, env=env, check=True, capture_output=True, text=True
            )
            self.assertEqual(said.stdout.strip(), f"cef_binary_{build.version()[0]}_{system}_minimal.tar.bz2 {its}")
        env = {**os.environ, "CEF_SYSTEM": "windows"}
        self.assertNotEqual(
            subprocess.run(
                [sys.executable, "-c", look], check=False, cwd=root, env=env, capture_output=True
            ).returncode,
            0,
        )

    def test_files_that_are_read_only_go_too(self):
        with tempfile.TemporaryDirectory() as folder:
            its = Path(folder, "a")
            its.mkdir()
            (its / "pack").write_text("x")
            (its / "pack").chmod(0o444)
            build.remove(its)
            build.remove(its)
            self.assertFalse(its.exists())

    def test_compiling_ends_in_the_state_the_next_job_reads(self):
        python = [sys.executable, "-c"]
        self.assertEqual(build.compile_until([*python, "pass"], 30), "finished")
        self.assertEqual(build.compile_until([*python, "raise SystemExit(1)"], 30), "failed")
        self.assertEqual(build.compile_until([*python, "import time; time.sleep(60)"], 0.5), "running")

    def test_a_tree_comes_back_as_it_was(self):
        with tempfile.TemporaryDirectory() as folder:
            tree, packed = Path(folder, "tree"), Path(folder, "packed")
            if build.WINDOWS:
                # Right under the drive, as the real one: "C:/" is a folder that tar can't always go to.
                tree = Path(tree.anchor, Path(folder).name)
                self.addCleanup(build.remove, tree)
            (tree / "out").mkdir(parents=True)
            (tree / "out/a.o").write_bytes(os.urandom(300_000))
            (tree / "tool").write_text("#!/bin/sh\n")
            (tree / "tool").chmod(0o755)
            # Packed before what they lead to; one leads to a folder and one nowhere.
            links = {"a-link": str(Path("out/a.o")), "b-link": "out", "c-link": "nowhere"}
            for name, target in links.items():
                (tree / name).symlink_to(target, target_is_directory=target == "out")
            os.utime(tree / "out/a.o", ns=(1, 1_700_000_000_123_456_000))
            before = (tree / "out/a.o").read_bytes()
            with mock.patch.multiple(build, TREE=tree, PACKED=packed, PART_SIZE="100k"):
                build.pack()
                self.assertFalse(tree.exists())
                self.assertGreater(len(list(packed.glob("part-*"))), 2)
                build.unpack()
                self.assertEqual((tree / "out/a.o").read_bytes(), before)
                self.assertEqual((tree / "out/a.o").stat().st_mtime_ns, 1_700_000_000_123_456_000)
                self.assertEqual({n: os.readlink(tree / n) for n in links}, links)
                self.assertEqual((tree / "a-link").read_bytes(), before)
                self.assertEqual([f.name for f in (tree / "b-link").iterdir()], ["a.o"])
                if not build.WINDOWS:
                    self.assertTrue(os.access(tree / "tool", os.X_OK))
                build.pack()
                part = min(packed.glob("part-*"))
                part.write_bytes(b"x" + part.read_bytes()[1:])
                with self.assertRaises(SystemExit):
                    build.unpack()


if __name__ == "__main__":
    unittest.main()
