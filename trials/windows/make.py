# Test streams for try.cc: each packet with its size before it, and what FFmpeg decodes from them.
import hashlib
import json
import struct
import subprocess
from pathlib import Path

out = Path("data")


def run(*a):
    return subprocess.run(a, check=True, capture_output=True).stdout


def packets(f):
    return [
        (int(p["pos"]), int(p["size"]))
        for p in json.loads(
            run("ffprobe", "-v", "error", "-show_packets", "-of", "json", f)
        )["packets"]
    ]


def write(name, head, chunks):
    with open(out / name, "wb") as o:
        o.write(struct.pack("<I", len(head)) + head)
        o.writelines(struct.pack("<I", len(c)) + c for c in chunks)


sums = []
VIDEO = {
    "high-360": ("640x360", ["-profile:v", "high", "-bf", "3"]),
    "main-180": ("320x180", ["-profile:v", "main", "-bf", "2"]),
    "base-64": ("64x64", ["-profile:v", "baseline"]),
    "base-16": ("16x16", ["-profile:v", "baseline"]),
    "base-32": ("32x32", ["-profile:v", "baseline"]),
    "base-48": ("48x48", ["-profile:v", "baseline"]),
    "base-64x32": ("64x32", ["-profile:v", "baseline"]),
    "base-32x64": ("32x64", ["-profile:v", "baseline"]),
    "high-34x50": ("34x50", ["-profile:v", "high"]),
    "high-1080i": (
        "1920x1080",
        ["-profile:v", "high", "-flags", "+ildct+ilme", "-x264-params", "tff=1"],
    ),
    "high-4k": ("3840x2160", ["-profile:v", "high", "-level", "5.1"]),
    "high-4320": ("4320x2400", ["-profile:v", "high", "-level", "5.2"]),
}
for name, (size, args) in VIDEO.items():
    f = f"/tmp/{name}.h264"
    run(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:rate=10:duration=1.2",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-g",
        "6",
        "-crf",
        "34",
        *args,
        f,
    )
    data = Path(f).read_bytes()
    # The same pictures in an MP4 file, for the time each packet's picture is shown at: 0, 1, 2 and so on.
    run(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:rate=10:duration=1.2",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-g",
        "6",
        "-crf",
        "34",
        *args,
        f"/tmp/{name}.mp4",
    )
    times = [
        float(p["pts_time"])
        for p in json.loads(
            run(
                "ffprobe",
                "-v",
                "error",
                "-show_packets",
                "-of",
                "json",
                f"/tmp/{name}.mp4",
            )
        )["packets"]
    ]
    shown = [sorted(times).index(t) for t in times]
    write(
        name + ".v",
        (size + "".join(f" {n}" for n in shown)).encode(),
        [data[p : p + s] for p, s in packets(f)],
    )
    w, h = map(int, size.split("x"))
    raw = run(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        f,
        "-pix_fmt",
        "nv12",
        "-fps_mode",
        "passthrough",
        "-f",
        "rawvideo",
        "-",
    )
    n = w * h * 3 // 2
    for i in range(0, len(raw), n):
        sums.append(f"{name} {i // n} {hashlib.md5(raw[i : i + n]).hexdigest()}")
# A change of size in the middle.
a, b = (out / "main-180.v").read_bytes(), (out / "high-360.v").read_bytes()
(out / "change.v").write_bytes(a + b[4 + struct.unpack("<I", b[:4])[0] :])
sums += [
    f"change {int(n) + (12 if v == 'high-360' else 0)} {m}"
    for v, n, m in map(str.split, sums)
    if v in ("main-180", "high-360")
]
AUDIO = {
    "lc-stereo": (["-c:a", "aac"], 44100, "stereo"),
    "lc-mono": (["-c:a", "aac"], 22050, "mono"),
    "lc-51": (["-c:a", "aac"], 48000, "5.1"),
    "lc-71": (["-c:a", "aac"], 48000, "7.1"),
    "lc-mono48": (["-c:a", "aac"], 48000, "mono"),
    "lc-96k": (["-c:a", "aac"], 96000, "stereo"),
    "lc-8k": (["-c:a", "aac"], 8000, "mono"),
    "he": (["-c:a", "aac_at", "-profile:a", "4", "-b:a", "48k"], 44100, "stereo"),
    "hev2": (["-c:a", "aac_at", "-profile:a", "28", "-b:a", "32k"], 44100, "stereo"),
}
for name, (args, rate, layout) in AUDIO.items():
    f = f"/tmp/{name}.m4a"
    run(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=440:sample_rate={rate}:duration=1",
        "-af",
        f"aformat=channel_layouts={layout}",
        *args,
        f,
    )
    s = json.loads(
        run("ffprobe", "-v", "error", "-show_streams", "-show_data", "-of", "json", f)
    )["streams"][0]
    asc = bytes.fromhex(
        "".join(l[10:50].replace(" ", "") for l in s["extradata"].strip().splitlines())
    )
    data = Path(f).read_bytes()
    write(
        name + ".a",
        struct.pack("<II", int(s["sample_rate"]), s["channels"]) + asc,
        [data[p : p + n] for p, n in packets(f)],
    )
    if name in ("he", "hev2"):
        # As a stream says it that doesn't mention the doubling: plain AAC at half the rate.
        half = 7  # 22050 Hz
        plain = struct.pack(
            ">H", 2 << 11 | half << 7 | (1 if name == "hev2" else 2) << 3
        )
        write(
            name + "-unsaid.a",
            struct.pack("<II", 22050, 1 if name == "hev2" else 2) + plain,
            [data[p : p + n] for p, n in packets(f)],
        )
    print(name, s["sample_rate"], s["channels"], s.get("profile"), asc.hex())
(out / "sums.txt").write_text("\n".join(sums) + "\n")
