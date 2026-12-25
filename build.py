#!/usr/bin/env python3
"""Builds the Chromium Embedded Framework with H.264 and AAC, in steps that fit into GitHub's jobs.

    build.py prepare | fetch | compile | check | package | pack | unpack

`compile` stops by itself before the job's time is up. `pack` then puts the whole tree into files, and the next job goes
on after `unpack`. README.md says how the jobs hang together. Only the standard library is used.
"""

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The same folder in every job: the build files name it.
TREE = Path(os.environ.get("CEF_TREE", Path.home() / "cef-tree"))
TEMP = Path(os.environ.get("RUNNER_TEMP", "/tmp"))
PACKED = TEMP / "packed-tree"
RESULT = TEMP / "result"

SOURCE = TREE / "chromium" / "src"
PLATFORM = "macosarm64"
CONFIG = "Release_GN_arm64"
ARCH_FLAG = "--arm64-build"
ARCH_SETTING = "CEF_ENABLE_ARM64"
OUT = SOURCE / "out" / CONFIG
NINJA = SOURCE / "third_party" / "ninja" / "ninja"
TARGET = "cefclient"  # what CEF's make_distrib.py takes the framework from

# CEF's branch 8127 is made for this Xcode. Its path is in every compile command, so it gets a fixed one.
XCODE = os.environ.get("XCODE_VERSION", "27.0")
XCODE_PATH = Path("/Applications/Xcode-build.app")

ARGS = {
    "is_official_build": "true",
    "proprietary_codecs": "true",
    "ffmpeg_branding": "Chrome",
    "symbol_level": "0",
    "treat_warnings_as_errors": "false",
}
# FFmpeg compiles these only with the settings above, so they show that the formats are in.
DECODERS = ["libavcodec/h264dec.c", "libavcodec/aac/aacdec_float.c"]
# Test pages, a good part of the tree, which CEF doesn't build.
UNUSED = ["third_party/blink/web_tests", "chrome/test/data", "content/test/data"]

STOP_AFTER_MINUTES = int(os.environ.get("STOP_AFTER_MINUTES") or 295)
PART_SIZE = "1024m"


def run(*command, cwd=None, env=None, check=True):
    print("+", " ".join(str(c) for c in command), flush=True)
    return subprocess.run([str(c) for c in command], cwd=cwd, env={**os.environ, **(env or {})}, check=check)


def answer(*command, cwd=None):
    return subprocess.run([str(c) for c in command], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def give(name, value):
    """An output of the workflow's step."""
    print(f"{name}={value}", flush=True)
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as out:
            out.write(f"{name}={value}\n")


def space():
    free = shutil.disk_usage(TREE if TREE.exists() else TREE.parent).free
    print(f"Free on the disk: {free / 1e9:.0f} GB", flush=True)


def parse_version(text):
    """The branch and the commit that a version of CEF names."""
    text = text.strip()
    found = re.fullmatch(r"\d+\.\d+\.\d+\+g([0-9a-f]+)\+chromium-\d+\.\d+\.(\d+)\.\d+", text)
    if not found:
        sys.exit(f"Not a version of CEF: {text!r}")
    return text, found[2], found[1]


def version():
    return parse_version((HERE / "VERSION").read_text())


def archive_name():
    return f"cef_binary_{version()[0]}_{PLATFORM}_minimal.tar.bz2"


def prepare():
    """Keeps one Xcode and frees the disk of what this build doesn't need."""
    if not os.environ.get("GITHUB_ACTIONS"):
        sys.exit("This deletes other Xcodes and tools: only for GitHub's machines.")
    space()
    wanted = Path(f"/Applications/Xcode_{XCODE}.app")
    if not wanted.exists():
        sys.exit(f"No Xcode {XCODE} here, only: {sorted(p.name for p in Path('/Applications').glob('Xcode*'))}")
    wanted = wanted.resolve()
    for app in Path("/Applications").glob("Xcode*.app"):
        if app.is_symlink() or app.resolve() != wanted:
            run("sudo", "rm", "-rf", app)
    run("sudo", "mv", wanted, XCODE_PATH)
    run("sudo", "xcode-select", "--switch", XCODE_PATH)
    run("xcodebuild", "-version")
    run("sudo", "mdutil", "-a", "-i", "off", check=False)
    run("xcrun", "simctl", "delete", "all", check=False)
    run("sudo", "xcrun", "simctl", "runtime", "delete", "all", check=False)
    unneeded = [Path.home() / "Library/Android", Path.home() / ".dotnet"]
    if cache := os.environ.get("RUNNER_TOOL_CACHE"):
        unneeded += [p for p in Path(cache).iterdir() if p.name != "Python"]
    for folder in unneeded:
        run("sudo", "rm", "-rf", folder)
    missing = [package for tool, package in {"gtar": "gnu-tar", "zstd": "zstd"}.items() if not shutil.which(tool)]
    if missing:
        run("brew", "install", *missing)
    space()


def fetch():
    """CEF and Chromium at the version of VERSION, with CEF's changes made and the build files written."""
    name, branch, commit = version()
    TREE.mkdir(parents=True, exist_ok=True)
    script = TREE / "automate-git.py"
    address = f"https://raw.githubusercontent.com/chromiumembedded/cef/{branch}/tools/automate/automate-git.py"
    with urllib.request.urlopen(address, timeout=60) as reply:
        script.write_bytes(reply.read())
    run(
        sys.executable, script, f"--download-dir={TREE}", f"--depot-tools-dir={TREE / 'depot_tools'}",
        f"--branch={branch}", f"--checkout={commit}", ARCH_FLAG,
        "--no-chromium-history", "--with-pgo-profiles", "--no-debug-build", "--no-build", "--no-distrib",
    )  # fmt: skip
    shutil.rmtree(TREE / "cef", ignore_errors=True)  # a second copy; the one in SOURCE is built
    got = answer(sys.executable, SOURCE / "cef/tools/cef_version.py", "current")
    if got != name:
        sys.exit(f"The checkout is {got}, not {name}")
    settings = {
        "GN_DEFINES": " ".join(f"{key}={value}" for key, value in ARGS.items()),
        "GN_OUT_CONFIGS": CONFIG,
        ARCH_SETTING: "1",
    }
    run(sys.executable, "tools/gclient_hook.py", cwd=SOURCE / "cef", env=settings)
    print((OUT / "args.gn").read_text())
    planned = "\n".join(p.read_text() for p in (OUT / "obj/third_party/ffmpeg").rglob("*.ninja"))
    for source in DECODERS:
        if source not in planned:
            sys.exit(f"The build files leave out {source}: H.264 or AAC would be missing")
    drop_unused()
    space()


def buildable():
    """Whether ninja finds every file it needs, without building."""
    dry = subprocess.run([NINJA, "-C", OUT, "-n", TARGET], check=False, stdout=subprocess.DEVNULL)
    return dry.returncode == 0


def drop_unused():
    aside = TREE / "aside"
    moved = []
    read_by_gn = (OUT / "build.ninja.d").read_text()
    for index, folder in enumerate(UNUSED):
        if (SOURCE / folder).is_dir() and f"../../{folder}/" not in read_by_gn:
            aside.mkdir(exist_ok=True)
            (SOURCE / folder).rename(aside / str(index))
            moved.append((aside / str(index), SOURCE / folder))
    if not buildable():
        print("The build needs some of the test files, so they stay")
        for now, before in moved:
            now.rename(before)
        if not buildable():
            sys.exit("ninja can't build this tree")
    shutil.rmtree(aside, ignore_errors=True)


def compile_until(command, seconds, patience=600):
    """Runs a command: "finished", "failed", or "running" when the time was up and it was stopped."""
    process = subprocess.Popen([str(c) for c in command])
    try:
        return "finished" if process.wait(timeout=max(seconds, 0)) == 0 else "failed"
    except subprocess.TimeoutExpired:
        process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=patience)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    return "running"


def compile_tree():
    started = int(os.environ.get("JOB_STARTED") or time.time())
    left = started + STOP_AFTER_MINUTES * 60 - time.time()
    print(f"Compiling for at most {left / 60:.0f} minutes", flush=True)
    os.environ["NINJA_STATUS"] = "[%p %f/%t %e] "
    os.environ["DEPOT_TOOLS_UPDATE"] = "0"
    state = compile_until([NINJA, "-C", OUT, TARGET], left)
    space()
    give("state", state)
    if state == "failed":
        sys.exit("ninja failed; the tree is kept so that a later run can go on from it")


def check():
    built = {p.name for p in (OUT / "obj/third_party/ffmpeg").rglob("*.o")}
    for source in DECODERS:
        if f"{Path(source).stem}.o" not in built:
            sys.exit(f"{source} wasn't compiled")
        print(f"In the build: {source}")


def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def package():
    """CEF's own "minimal" archive, under its official name, with its SHA-256 and its settings."""
    made = TREE / "distrib"
    shutil.rmtree(made, ignore_errors=True)
    shutil.rmtree(RESULT, ignore_errors=True)
    made.mkdir()
    RESULT.mkdir()
    run(
        sys.executable, "make_distrib.py", f"--output-dir={made}", "--ninja-build", ARCH_FLAG,
        "--minimal", "--no-symbols", "--no-docs",
        cwd=SOURCE / "cef/tools", env={"CEF_ARCHIVE_FORMAT": "tar.bz2", "DEPOT_TOOLS_UPDATE": "0"},
    )  # fmt: skip
    name = archive_name()
    shutil.move(made / name, RESULT / name)
    shutil.copy(OUT / "args.gn", RESULT / f"{name}.args.gn")
    (RESULT / f"{name}.sha256").write_text(f"{digest(RESULT / name)}  {name}\n")
    run("ls", "-l", RESULT)


def tar():
    return shutil.which("gtar") or "tar"


def pipe(*commands):
    """Runs commands one into the other, and stops with an error if any of them fails."""
    running, before = [], None
    for command in commands:
        last = command is commands[-1]
        process = subprocess.Popen([str(c) for c in command], stdin=before, stdout=None if last else subprocess.PIPE)
        if before:
            before.close()
        before = process.stdout
        running.append((command, process))
    failed = [str(command[0]) for command, process in running if process.wait() != 0]
    if failed:
        sys.exit(f"Failed: {', '.join(failed)}")


def pack():
    """Puts the tree into files of 1 GB, deleting what is packed: the disk has no room for both."""
    shutil.rmtree(PACKED, ignore_errors=True)
    PACKED.mkdir(parents=True)
    pipe(
        # posix keeps fractions of a second in the files' times, which ninja compares.
        [tar(), "--format=posix", "--remove-files", "-C", TREE.parent, "-cf", "-", TREE.name],
        ["zstd", "-q", "-T0", "-10", "--long=27", "-c"],
        ["split", "-a", "3", "-b", PART_SIZE, "-", PACKED / "part-"],
    )
    parts = sorted(PACKED.glob("part-*"))
    (PACKED / "sums").write_text("".join(f"{digest(p)}  {p.name}\n" for p in parts))
    print(f"{len(parts)} files, {sum(p.stat().st_size for p in parts) / 1e9:.1f} GB")


def unpack():
    listed = dict(reversed(line.split()) for line in (PACKED / "sums").read_text().splitlines())
    if not listed or set(listed) != {p.name for p in PACKED.glob("part-*")}:
        sys.exit("Files of the packed tree are missing")
    for name, sum_ in listed.items():
        if digest(PACKED / name) != sum_:
            sys.exit(f"{name} isn't what was packed")
    unpacking = subprocess.Popen(["zstd", "-dq", "--long=27", "-c"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    writing = subprocess.Popen([tar(), "-C", str(TREE.parent), "-xf", "-"], stdin=unpacking.stdout)
    unpacking.stdout.close()
    for name in sorted(listed):
        with open(PACKED / name, "rb") as part:
            shutil.copyfileobj(part, unpacking.stdin, 1 << 20)
        (PACKED / name).unlink()
    unpacking.stdin.close()
    if unpacking.wait() or writing.wait():
        sys.exit("The tree couldn't be unpacked")
    space()


STEPS = {
    "prepare": prepare, "fetch": fetch, "compile": compile_tree, "check": check,
    "package": package, "pack": pack, "unpack": unpack,
}  # fmt: skip

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in STEPS:
        sys.exit(__doc__)
    # CEF's own scripts look for depot_tools there.
    os.environ["PATH"] = f"{TREE / 'depot_tools'}{os.pathsep}{os.environ['PATH']}"
    STEPS[sys.argv[1]]()
