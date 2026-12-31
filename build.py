#!/usr/bin/env python3
"""Builds the Chromium Embedded Framework so that it plays H.264 and AAC, in steps that fit into GitHub's jobs.

    build.py prepare | fetch | compile | check | package | pack | unpack

`compile` stops by itself before the job's time is up. `pack` then puts the whole tree into files, and the next job goes
on after `unpack`. README.md says how the jobs hang together. Only the standard library is used.
CEF_SYSTEM says for which system (SYSTEMS, below).
"""

import contextlib
import hashlib
import json
import mmap
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"
LINUX = sys.platform == "linux"


class System(NamedTuple):
    """What CEF calls a system and its processor, and what its own scripts want to hear for it."""

    host: str  # the machine it is built on; the processor may be another one
    cpu: str  # GN's name
    setting: str  # has CEF write the build files for this processor on a machine with another one


SYSTEMS = {
    "macosarm64": System("darwin", "arm64", "CEF_ENABLE_ARM64"),
    "macosx64": System("darwin", "x64", "CEF_ENABLE_AMD64"),
    "windows64": System("win32", "x64", "CEF_ENABLE_AMD64"),
    "windowsarm64": System("win32", "arm64", "CEF_ENABLE_ARM64"),
    "linux64": System("linux", "x64", "CEF_ENABLE_AMD64"),
    "linuxarm64": System("linux", "arm64", "CEF_ENABLE_ARM64"),
}
PLATFORM = os.environ.get("CEF_SYSTEM") or "macosarm64"
if PLATFORM not in SYSTEMS:
    sys.exit(f"CEF_SYSTEM is none of {', '.join(SYSTEMS)}: {PLATFORM!r}")
SYSTEM = SYSTEMS[PLATFORM]

# The same folder in every job: the build files name it. A short one on Windows, whose programs stop at 260 letters.
TREE = Path(
    os.environ.get("CEF_TREE") or ("C:/cef" if WINDOWS else Path.home() / "cef-tree")
)
# On Windows GitHub's own folder for this is on a second, small disk.
TEMP = Path("C:/cef-temp" if WINDOWS else os.environ.get("RUNNER_TEMP", "/tmp"))
PACKED = TEMP / "packed-tree"
RESULT = TEMP / "result"

SOURCE = TREE / "chromium" / "src"
CONFIG = f"Release_GN_{SYSTEM.cpu}"
ARCH_FLAG = f"--{SYSTEM.cpu}-build"
OUT = SOURCE / "out" / CONFIG
NINJA = SOURCE / "third_party" / "ninja" / ("ninja.exe" if WINDOWS else "ninja")
# What CEF's automate-git.py builds before its make_distrib.py packs it.
TARGETS = [
    "cefclient",
    *{"win32": ["bootstrap", "bootstrapc"], "linux": ["chrome_sandbox"]}.get(
        SYSTEM.host, []
    ),
]

# CEF's branch 8127 is made for this Xcode. Its path is in every compile command, so it gets a fixed one.
XCODE = os.environ.get("XCODE_VERSION", "27.0")
XCODE_PATH = Path("/Applications/Xcode-build.app")

# And for this Windows SDK, which GitHub's machines don't have. Microsoft's installer is taken only with Microsoft's signature.
WINDOWS_SDK = "10.0.28000.0"
WINDOWS_SDK_SETUP = (
    "https://download.microsoft.com/download/38ab8f6d-3676-4860-ae84-3361308b9d7f/"
    "KIT_BUNDLE_WINDOWSSDK_MEDIACREATION/winsdksetup.exe"
)
WINDOWS_SDK_PARTS = [
    "DesktopCPPx86",
    "DesktopCPPx64",
    "DesktopCPParm64",
    "WindowsDesktopDebuggers",
]

# Where the system decodes H.264 and AAC, no decoder for them is built in. Chromium has the system decode H.264 where its hardware can;
# with these patches it does so for all H.264 and AAC.
PATCHES = {
    "darwin": [
        "settings.patch",
        "demux-aac.patch",
        "mac-aac.patch",
        "mac-h264.patch",
        "decode-files.patch",
    ],
    "win32": [
        "settings.patch",
        "demux-aac.patch",
        "win-aac.patch",
        "win-h264.patch",
        "decode-files.patch",
    ],
}.get(SYSTEM.host, [])
SYSTEM_DECODES = bool(PATCHES)

ARGS = {
    "is_official_build": "true",
    # The formats themselves, whoever decodes them.
    "proprietary_codecs": "true",
    # FFmpeg reads MP4 files either way. OpenH264 is what Chromium makes H.264 with, and calls between browsers read it with FFmpeg.
    **(
        {
            "ffmpeg_branding": "Chromium",
            "enable_ffmpeg_video_decoders": "false",
            "media_use_openh264": "false",
        }
        if SYSTEM_DECODES
        else {"ffmpeg_branding": "Chrome"}
    ),
    "symbol_level": "0",
    "treat_warnings_as_errors": "false",
    # Built against Debian's old libraries, so that it runs on older systems too, and for another processor at all.
    **({"use_sysroot": "true"} if SYSTEM.host == "linux" else {}),
}
# FFmpeg compiles these only when it is to decode the formats, so they show whether it does.
DECODERS = ["libavcodec/h264dec.c", "libavcodec/aac/aacdec_float.c"]
# What only those and OpenH264 say, in a finished library: names of their options, and what it logs.
DECODERS_SAY = [b"enable_er", b"nal_length_size", b"dual_mono_mode", b"[OpenH264]"]
# Test pages, a good part of the tree, which CEF doesn't build.
UNUSED = ["third_party/blink/web_tests", "chrome/test/data", "content/test/data"]

# Windows needs longer to put the tree into files, which has to fit into the six hours too.
STOP_AFTER_MINUTES = int(
    os.environ.get("STOP_AFTER_MINUTES") or (270 if WINDOWS else 295)
)
# The tree grew to 45 GB on a Mac, and some of its packed files lie beside it for a while.
NEEDED = 60e9
PART_SIZE = "1024m"


def run(*command, cwd=None, env=None, check=True):
    print("+", " ".join(str(c) for c in command), flush=True)
    return subprocess.run(
        [str(c) for c in command],
        cwd=cwd,
        env={**os.environ, **(env or {})},
        check=check,
    )


def answer(*command, cwd=None):
    return subprocess.run(
        [str(c) for c in command], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def give(name, value):
    """An output of the workflow's step."""
    print(f"{name}={value}", flush=True)
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a") as out:
            out.write(f"{name}={value}\n")


def remove(folder):
    """Deletes a folder. On Windows that needs a hand with files that are read-only, as Git's are."""

    def writable(do, path, _):
        os.chmod(path, stat.S_IWRITE)
        do(path)

    if Path(folder).exists():
        shutil.rmtree(folder, onexc=writable)


def space():
    free = shutil.disk_usage(TREE if TREE.exists() else TREE.parent).free
    print(f"Free on the disk: {free / 1e9:.0f} GB", flush=True)
    return free


def parse_version(text):
    """The branch and the commit that a version of CEF names."""
    text = text.strip()
    found = re.fullmatch(
        r"\d+\.\d+\.\d+\+g([0-9a-f]+)\+chromium-\d+\.\d+\.(\d+)\.\d+", text
    )
    if not found:
        sys.exit(f"Not a version of CEF: {text!r}")
    return text, found[2], found[1]


def version():
    return parse_version((HERE / "VERSION").read_text())


def archive_name():
    return f"cef_binary_{version()[0]}_{PLATFORM}_minimal.tar.bz2"


def unneeded():
    """What this build doesn't need and GitHub's machines have a lot of."""
    home = Path.home()
    folders = {
        "darwin": [home / "Library/Android", home / ".dotnet"],
        "linux": [
            "/usr/local/lib/android", "/usr/share/dotnet", "/opt/ghc", "/usr/local/.ghcup", "/usr/share/swift",
            "/usr/local/share/powershell", "/opt/az", "/opt/google",
        ],
        "win32": ["C:/Android", "C:/Program Files (x86)/Android", "C:/ghcup", "C:/Program Files/dotnet", "C:/Miniconda"],
    }[SYSTEM.host]  # fmt: skip
    cache = os.environ.get("RUNNER_TOOL_CACHE")
    return [Path(f) for f in folders] + (
        [p for p in Path(cache).iterdir() if p.name != "Python"] if cache else []
    )


def prepare_mac():
    """Keeps one Xcode."""
    wanted = Path(f"/Applications/Xcode_{XCODE}.app")
    if not wanted.exists():
        sys.exit(
            f"No Xcode {XCODE} here, only: {sorted(p.name for p in Path('/Applications').glob('Xcode*'))}"
        )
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
    missing = [
        package
        for tool, package in {"gtar": "gnu-tar", "zstd": "zstd"}.items()
        if not shutil.which(tool)
    ]
    if missing:
        run("brew", "install", *missing)


def prepare_windows():
    """Installs the Windows SDK, and has Git leave files as they are."""
    for key, value in {
        "core.autocrlf": "false",
        "core.filemode": "false",
        "core.longpaths": "true",
    }.items():
        run("git", "config", "--global", key, value)
    kits = Path("C:/Program Files (x86)/Windows Kits/10")
    if not (kits / "Include" / WINDOWS_SDK).exists():
        TEMP.mkdir(parents=True, exist_ok=True)
        setup = TEMP / "winsdksetup.exe"
        with urllib.request.urlopen(WINDOWS_SDK_SETUP, timeout=60) as reply:
            setup.write_bytes(reply.read())
        look = (
            f"$s = Get-AuthenticodeSignature -LiteralPath '{setup}';"
            "\"$($s.Status)|$($s.SignerCertificate.GetNameInfo('SimpleName', $false))\""
        )
        signed = answer(
            "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", look
        )
        if signed != "Valid|Microsoft Corporation":
            sys.exit(f"The Windows SDK's installer isn't signed by Microsoft: {signed}")
        parts = [f"OptionId.{part}" for part in WINDOWS_SDK_PARTS]
        run(setup, "/features", *parts, "/quiet", "/norestart", "/ceip", "off")
    if (
        not (kits / "Include" / WINDOWS_SDK).exists()
        or not (kits / "Debuggers").exists()
    ):
        sys.exit(f"The Windows SDK {WINDOWS_SDK} with its debuggers isn't there")


def prepare():
    """Frees the disk of what this build doesn't need, and gets what it needs."""
    if not os.environ.get("GITHUB_ACTIONS"):
        sys.exit("This deletes other Xcodes and tools: only for GitHub's machines.")
    if sys.platform != SYSTEM.host:
        sys.exit(f"{PLATFORM} is built on {SYSTEM.host}, not on {sys.platform}")
    space()
    for folder in unneeded():
        if WINDOWS:
            shutil.rmtree(folder, ignore_errors=True)
        else:
            run("sudo", "rm", "-rf", folder)
    if WINDOWS:
        prepare_windows()
    elif not LINUX:
        prepare_mac()
    # Where the workflow finds what the later steps make.
    with open(os.environ["GITHUB_ENV"], "a") as env:
        env.write(f"PACKED={PACKED}\nRESULT={RESULT}\n")
    if space() < NEEDED:
        sys.exit(f"The disk has too little room: a build needs {NEEDED / 1e9:.0f} GB")


def libraries():
    """What Chromium is built with on Linux, as its own script installs it. Each job is on a new machine."""
    if LINUX:
        script = SOURCE / "build/install-build-deps.py"
        run(
            "sudo",
            sys.executable,
            script,
            "--no-prompt",
            "--no-arm",
            "--no-chromeos-fonts",
            "--no-syms",
        )


def python():
    """The Python that CEF's scripts are run with: on Windows the one of depot_tools, as automate-git.py does."""
    return TREE / "depot_tools/python3.bat" if WINDOWS else sys.executable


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
    remove(TREE / "cef")  # a second copy; the one in SOURCE is built
    got = answer(python(), SOURCE / "cef/tools/cef_version.py", "current")
    if got != name:
        sys.exit(f"The checkout is {got}, not {name}")
    settings = {
        "GN_DEFINES": " ".join(f"{key}={value}" for key, value in ARGS.items()),
        "GN_OUT_CONFIGS": CONFIG,
        SYSTEM.setting: "1",
        # The tools that run while building are for this machine's processor, and those need its libraries too.
        **(
            {"CEF_INSTALL_SYSROOT": "amd64,arm64" if SYSTEM.cpu == "arm64" else "amd64"}
            if LINUX
            else {}
        ),
    }
    libraries()
    # Before the build files are written, which these changes are about too.
    patch()
    run(python(), "tools/gclient_hook.py", cwd=SOURCE / "cef", env=settings)
    print((OUT / "args.gn").read_text())
    planned = "\n".join(
        p.read_text() for p in (OUT / "obj/third_party/ffmpeg").rglob("*.ninja")
    )
    if "libavformat/mov.c" not in planned:
        sys.exit(
            "The build files leave out what reads MP4 files, or they are elsewhere now"
        )
    for source in DECODERS:
        if (source in planned) == SYSTEM_DECODES:
            sys.exit(
                f"{source} is {'in' if SYSTEM_DECODES else 'not in'} the build files"
            )
    drop_unused()
    space()


def patch():
    """Our own changes to Chromium. Git says no when one doesn't fit any more."""
    for name in PATCHES:
        run("git", "apply", "--check", HERE / "patches" / name, cwd=SOURCE)
        run("git", "apply", HERE / "patches" / name, cwd=SOURCE)


def patched():
    """The files our changes are in, as ninja wants to hear it for "what is made of this one"."""
    text = "".join((HERE / "patches" / name).read_text() for name in PATCHES)
    return [
        f"../../{path}^"
        for path in re.findall(r"^\+\+\+ b/(.+\.cc)$", text, re.MULTILINE)
    ]


def buildable():
    """Whether ninja finds every file it needs, without building."""
    dry = subprocess.run(
        [NINJA, "-C", OUT, "-n", *TARGETS], check=False, stdout=subprocess.DEVNULL
    )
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
    remove(aside)


def compile_until(command, seconds, patience=600):
    """Runs a command: "finished", "failed", or "running" when the time was up and it was stopped."""
    # On Windows only a group of its own can be told to stop, as somebody at the keyboard would.
    group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
    process = subprocess.Popen([str(c) for c in command], **group)
    try:
        return "finished" if process.wait(timeout=max(seconds, 0)) == 0 else "failed"
    except subprocess.TimeoutExpired:
        process.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGTERM)
    try:
        process.wait(timeout=patience)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
    return "running"


def forget_typescript():
    """TypeScript's own record of what it wrote. Chromium deletes it after each step, but not when the step is stopped in between.
    Ninja deletes the files of that step, and with the record there TypeScript would take them as written and end without them."""
    for path in OUT.rglob("*.tsbuildinfo"):
        print(
            f"Left by a step that was stopped: {path.relative_to(OUT).as_posix()}",
            flush=True,
        )
        path.unlink()


def compile_tree():
    started = int(os.environ.get("JOB_STARTED") or time.time())
    libraries()
    forget_typescript()
    left = started + STOP_AFTER_MINUTES * 60 - time.time()
    print(f"Compiling for at most {left / 60:.0f} minutes", flush=True)
    os.environ["NINJA_STATUS"] = "[%p %f/%t %e] "
    os.environ["DEPOT_TOOLS_UPDATE"] = "0"
    until = time.monotonic() + left
    # Our own changes first: a mistake in them shows within the hour, and not after most of a day.
    state = (
        compile_until([NINJA, "-C", OUT, *patched()], left) if PATCHES else "finished"
    )
    if state == "finished":
        state = compile_until([NINJA, "-C", OUT, *TARGETS], until - time.monotonic())
    space()
    give("state", state)
    if state == "failed":
        sys.exit("ninja failed; the tree is kept so that a later run can go on from it")


def library():
    """The finished library, which has all of Chromium in it."""
    return (
        OUT
        / {
            "darwin": "Chromium Embedded Framework.framework/Chromium Embedded Framework",
            "win32": "libcef.dll",
            "linux": "libcef.so",
        }[SYSTEM.host]
    )


def said_in(path, words):
    """Which of these words are in a file."""
    with (
        open(path, "rb") as file,
        mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as content,
    ):
        return [word for word in words if content.find(word) >= 0]


def check():
    """Whether the decoders are where they belong: in the library, or not in it."""
    built = {
        p.name
        for p in (OUT / "obj/third_party/ffmpeg").rglob("*.obj" if WINDOWS else "*.o")
    }
    ending = "obj" if WINDOWS else "o"
    if f"mov.{ending}" not in built:
        sys.exit("What reads MP4 files wasn't compiled")
    for source in DECODERS:
        there = f"{Path(source).stem}.{ending}" in built
        print(f"{'In' if there else 'Not in'} the build: {source}")
        if there == SYSTEM_DECODES:
            sys.exit("That is wrong")
    said = said_in(library(), DECODERS_SAY)
    print(f"In the library: {said}")
    if said != ([] if SYSTEM_DECODES else DECODERS_SAY):
        sys.exit("That is wrong")


def digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def package():
    """CEF's own "minimal" archive, under its official name, with its SHA-256 and its settings."""
    made = TREE / "distrib"
    remove(made)
    remove(RESULT)
    made.mkdir()
    RESULT.mkdir(parents=True)
    run(
        python(), "make_distrib.py", f"--output-dir={made}", "--ninja-build", ARCH_FLAG,
        "--minimal", "--no-symbols", "--no-docs",
        cwd=SOURCE / "cef/tools", env={"CEF_ARCHIVE_FORMAT": "tar.bz2", "DEPOT_TOOLS_UPDATE": "0"},
    )  # fmt: skip
    name = archive_name()
    shutil.move(made / name, RESULT / name)
    shutil.copy(OUT / "args.gn", RESULT / f"{name}.args.gn")
    (RESULT / f"{name}.sha256").write_text(
        f"{digest(RESULT / name)}  {name}\n", newline="\n"
    )
    for file in sorted(RESULT.iterdir()):
        print(f"{file.stat().st_size:>12} {file.name}")


def tool(name):
    """GNU's tar and split: a Mac's own are others, and Windows finds another tar before Git's."""
    if WINDOWS:
        return Path("C:/Program Files/Git/usr/bin") / f"{name}.exe"
    return shutil.which(f"g{name}") or name


def only_kept(said):
    """Whether tar complained of nothing but files that it packed and couldn't delete."""
    lines = [line for line in said.splitlines() if line.strip()]
    kept = [line for line in lines if re.search(r": Cannot (unlink|rmdir): ", line)]
    end = [
        line
        for line in lines
        if line.endswith(": Exiting with failure status due to previous errors")
    ]
    return bool(kept) and len(kept) + len(end) == len(lines)


def pipe(*commands):
    """Runs commands one into the other, and stops with an error if any of them fails. What the first says is read, as tar's error
    for a file that it only couldn't delete is none: the file is packed."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as said:
        running, before = [], None
        for command in commands:
            last = command is commands[-1]
            process = subprocess.Popen(
                [str(c) for c in command],
                stdin=before,
                stdout=None if last else subprocess.PIPE,
                stderr=None if running else said,
                cwd=TREE.parent,
            )
            if before:
                before.close()
            before = process.stdout
            running.append((command, process))
        failed = [
            str(command[0]) for command, process in running if process.wait() != 0
        ]
        said.seek(0)
        words = said.read()
        print(words, end="", flush=True)
        if failed == [str(commands[0][0])] and only_kept(words):
            return
        if failed:
            sys.exit(f"Failed: {', '.join(failed)}")


def take_links():
    """Takes the links out of the tree and lists them. Git's tar on Windows can't unpack one before what it leads to."""
    every = (
        Path(folder, name)
        for folder, folders, files in os.walk(TREE)
        for name in folders + files
    )
    links = [p for p in every if p.is_symlink() or p.is_junction()]
    # All of them are read before the first goes, as one can lead to another.
    listed = [
        [p.relative_to(TREE).as_posix(), os.readlink(p), p.is_dir()] for p in links
    ]
    for p in links:
        p.unlink()
    return listed


def end_compilers(patience=60):
    """On Windows a compiler can outlive ninja when its time is up, and holds the file it was writing, which nobody needs."""
    if WINDOWS:
        for name in ("clang-cl.exe", "lld-link.exe", "rustc.exe"):
            subprocess.run(
                ["taskkill", "/F", "/T", "/IM", name], check=False, capture_output=True
            )
    until = time.monotonic() + patience
    while True:
        for path in OUT.rglob("*.obj.tmp"):
            with contextlib.suppress(OSError):
                path.unlink()
        left = [str(p) for p in OUT.rglob("*.obj.tmp")]
        if not left or time.monotonic() > until:
            return left
        time.sleep(2)


def pack():
    """Puts the tree into files of 1 GB, deleting what is packed: the disk has no room for both."""
    if left := end_compilers():
        print(f"Still held by a program: {', '.join(left)}", flush=True)
    remove(PACKED)
    PACKED.mkdir(parents=True)
    (PACKED / "links").write_text(json.dumps(take_links() if WINDOWS else []))
    pipe(
        # posix keeps fractions of a second in the files' times, which ninja compares.
        [tool("tar"), "--format=posix", "--remove-files", "-cf", "-", TREE.name],
        ["zstd", "-q", "-T0", "-10", "--long=27", "-c"],
        [tool("split"), "-a", "3", "-b", PART_SIZE, "-", (PACKED / "part-").as_posix()],
    )
    parts = sorted(PACKED.glob("part-*"))
    (PACKED / "sums").write_text(
        "".join(f"{digest(p)}  {p.name}\n" for p in parts), newline="\n"
    )
    print(f"{len(parts)} files, {sum(p.stat().st_size for p in parts) / 1e9:.1f} GB")


def unpack():
    there = {p.name for p in PACKED.glob("part-*")}
    if (PACKED / "sums").exists():
        listed = dict(
            reversed(line.split())
            for line in (PACKED / "sums").read_text().splitlines()
        )
    else:
        # The part ended before it wrote them. zstd has a sum of its own, and it and tar end with an error when something is missing.
        print("Without the parts' sums", flush=True)
        listed = dict.fromkeys(there)
    if not listed or set(listed) != there:
        sys.exit("Files of the packed tree are missing")
    for name, sum_ in listed.items():
        if sum_ and digest(PACKED / name) != sum_:
            sys.exit(f"{name} isn't what was packed")
    unpacking = subprocess.Popen(
        ["zstd", "-dq", "--long=27", "-c"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    # Started there, as Git's tar can't be sent to "C:/" with -C when it unpacks.
    writing = subprocess.Popen(
        [str(tool("tar")), "-xf", "-"], stdin=unpacking.stdout, cwd=TREE.parent
    )
    unpacking.stdout.close()
    for name in sorted(listed):
        with open(PACKED / name, "rb") as part:
            shutil.copyfileobj(part, unpacking.stdin, 1 << 20)
        (PACKED / name).unlink()
    unpacking.stdin.close()
    if unpacking.wait() or writing.wait():
        sys.exit("The tree couldn't be unpacked")
    for path, target, folder in json.loads((PACKED / "links").read_text()):
        (TREE / path).symlink_to(target, target_is_directory=folder)
    space()


STEPS = {
    "prepare": prepare, "fetch": fetch, "compile": compile_tree, "check": check,
    "package": package, "pack": pack, "unpack": unpack,
}  # fmt: skip

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in STEPS:
        sys.exit(__doc__)
    # CEF's own scripts look for depot_tools there.
    if WINDOWS:
        # The Visual Studio of this machine, and not Google's own copy.
        os.environ.update(DEPOT_TOOLS_WIN_TOOLCHAIN="0", GYP_MSVS_VERSION="2022")
    os.environ["PATH"] = f"{TREE / 'depot_tools'}{os.pathsep}{os.environ['PATH']}"
    STEPS[sys.argv[1]]()
