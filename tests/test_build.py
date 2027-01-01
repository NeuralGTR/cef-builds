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

    def test_a_tree_that_is_taken_over_gets_the_changes_that_are_new(self):
        """The second change is in the same file as the first, so the first alone can't be told any more."""

        def change(before, after):
            return f"diff --git a/a.cc b/a.cc\n--- a/a.cc\n+++ b/a.cc\n@@ -1,3 +1,3 @@\n one\n-{before}\n+{after}\n three\n"

        with tempfile.TemporaryDirectory() as folder:
            here, source = Path(folder, "here"), Path(folder, "source")
            (here / "patches").mkdir(parents=True)
            source.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=source, check=True)
            # As prepare_windows() has it.
            as_it_is = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false"}
            self.enterContext(mock.patch.dict(os.environ, as_it_is))
            file = source / "a.cc"
            file.write_bytes(b"one\ntwo\nthree\n")
            words = ["two", "2", "zwei", "deux"]
            names = [f"{n}.patch" for n in range(3)]
            for name, before, after in zip(names, words, words[1:]):
                (here / "patches" / name).write_bytes(change(before, after).encode())
            for known, word in ((2, "zwei"), (2, "zwei"), (3, "deux"), (3, "deux")):
                with mock.patch.multiple(build, HERE=here, SOURCE=source, PATCHES=names[:known]):
                    build.patch()
                self.assertEqual(file.read_bytes(), f"one\n{word}\nthree\n".encode())
            file.write_bytes(b"one\nother\nthree\n")
            with (
                mock.patch.multiple(build, HERE=here, SOURCE=source, PATCHES=names),
                self.assertRaises(subprocess.CalledProcessError),
            ):
                build.patch()

    def test_the_system_decodes_and_no_decoder_is_built_in(self):
        """Each build has the changes that make FFmpeg's decoders needless, and not those decoders."""
        look = "import build; print(build.ARGS['ffmpeg_branding'], build.ARGS['proprietary_codecs'], len(build.PATCHES), *build.patched())"
        root = Path(build.__file__).parent
        for system in build.SYSTEMS:
            env = {**os.environ, "CEF_SYSTEM": system}
            said = subprocess.run(
                [sys.executable, "-c", look], cwd=root, env=env, check=True, capture_output=True, text=True
            ).stdout.split()
            mac, windows, linux = (system.startswith(name) for name in ("macos", "windows", "linux"))
            self.assertEqual(said[:2], ["Chromium", "true"], system)
            self.assertGreater(int(said[2]), 0, system)
            self.assertEqual("../../media/filters/mac/audio_toolbox_audio_decoder.cc^" in said, mac, system)
            self.assertEqual("../../media/filters/win/media_foundation_video_decoder.cc^" in said, windows, system)
            self.assertEqual("../../media/filters/system_ffmpeg_decoders.cc^" in said, linux, system)

    def test_a_decoder_in_a_library_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            its = Path(folder, "library")
            its.write_bytes(b"\0" * 5000 + b"enable_er\0" + b"\1" * 5000 + b"[OpenH264] this")
            self.assertEqual(build.said_in(its, build.DECODERS_SAY), [b"enable_er", b"[OpenH264]"])
            its.write_bytes(b"nothing")
            self.assertEqual(build.said_in(its, build.DECODERS_SAY), [])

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

    def test_a_step_that_was_stopped_leaves_no_record_to_the_next_part(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            (out / "gen/page").mkdir(parents=True)
            record = out / "gen/page/tsconfig_build_ts.tsbuildinfo"
            for file in (record, out / "gen/page/tsconfig_build_ts.json"):
                file.write_text("{}")
            seen = []

            def ninja(command, left):
                seen.append([p.name for p in out.rglob("*.*")])
                return "finished"

            with (
                mock.patch.multiple(build, TREE=out, OUT=out, libraries=mock.DEFAULT, compile_until=ninja),
                mock.patch.dict(os.environ),
            ):
                build.compile_tree()
            # Our own changes are compiled on their own first, where there are any.
            self.assertEqual(seen, [["tsconfig_build_ts.json"]] * 2)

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

    def test_a_file_that_cannot_be_deleted_costs_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            tree, packed = Path(folder, "tree"), Path(folder, "packed")
            if build.WINDOWS:
                tree = Path(tree.anchor, Path(folder).name)
                self.addCleanup(build.remove, tree)
            held = tree / "out/held"
            held.mkdir(parents=True)
            (held / "a.o").write_bytes(b"whole")
            (tree / "out/half.obj.tmp").write_bytes(b"half")
            with mock.patch.multiple(build, TREE=tree, OUT=tree / "out", PACKED=packed, PART_SIZE="100k"):
                # On Windows a program that has it open keeps it, elsewhere a folder that nobody may write in.
                with open(held / "a.o", "rb"):
                    held.chmod(0o555)
                    build.pack()
                self.assertTrue((held / "a.o").exists(), "it was held")
                held.chmod(0o755)
                build.remove(tree)
                # As a part that ended before it wrote the sums.
                (packed / "sums").unlink()
                whole = {p.name: p.read_bytes() for p in packed.iterdir()}
                build.unpack()
                self.assertEqual((held / "a.o").read_bytes(), b"whole")
                self.assertFalse((tree / "out/half.obj.tmp").exists())
                held.chmod(0o755)
                # What is damaged or not all there is found without them too.
                last = max(n for n in whole if n.startswith("part-"))
                for bad in (whole[last][:-1], whole[last][:-9] + b"x" + whole[last][-8:]):
                    for name, content in {**whole, last: bad}.items():
                        (packed / name).write_bytes(content)
                    with self.assertRaises(SystemExit):
                        build.unpack()

    def test_only_a_file_that_was_kept_is_no_error(self):
        kept = "tar: a/b.tmp: Cannot unlink: Permission denied\n"
        end = "tar: Exiting with failure status due to previous errors\n"
        self.assertTrue(build.only_kept(kept + end))
        self.assertTrue(build.only_kept(kept + "tar: a: Cannot rmdir: Directory not empty\n" + end))
        for more in (
            "tar: a/c: Cannot open: Permission denied\n",
            "tar: a/c: File shrank by 9 bytes; padding with zeros\n",
        ):
            self.assertFalse(build.only_kept(kept + more + end))
        self.assertFalse(build.only_kept(end))
        self.assertFalse(build.only_kept(""))


if __name__ == "__main__":
    unittest.main()
