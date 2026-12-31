# Test streams for try.cc: each packet with its size before it, and what FFmpeg decodes from them.
import hashlib, json, struct, subprocess, sys
from pathlib import Path
out = Path("data")
def run(*a): return subprocess.run(a, check=True, capture_output=True).stdout
def packets(f):
    return [(int(p["pos"]), int(p["size"])) for p in json.loads(run("ffprobe", "-v", "error", "-show_packets", "-of", "json", f))["packets"]]
def write(name, head, chunks):
    with open(out / name, "wb") as o:
        o.write(struct.pack("<I", len(head)) + head)
        for c in chunks: o.write(struct.pack("<I", len(c)) + c)
sums = []
VIDEO = {
    "high-360": ("640x360", ["-profile:v", "high", "-bf", "3"]),
    "main-180": ("320x180", ["-profile:v", "main", "-bf", "2"]),
    "base-64": ("64x64", ["-profile:v", "baseline"]),
    "base-16": ("16x16", ["-profile:v", "baseline"]),
    "high-34x50": ("34x50", ["-profile:v", "high"]),
    "high-1080i": ("1920x1080", ["-profile:v", "high", "-flags", "+ildct+ilme", "-x264-params", "tff=1"]),
    "high-4k": ("3840x2160", ["-profile:v", "high", "-level", "5.1"]),
    "high-4320": ("4320x2400", ["-profile:v", "high", "-level", "5.2"]),
}
for name, (size, args) in VIDEO.items():
    f = f"/tmp/{name}.h264"
    run("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=10:duration=1.2", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-g", "6", "-crf", "34", *args, f)
    data = Path(f).read_bytes()
    write(name + ".v", b"%dx%d" % tuple(map(int, size.split("x"))), [data[p:p + s] for p, s in packets(f)])
    w, h = map(int, size.split("x"))
    raw = run("ffmpeg", "-v", "error", "-i", f, "-pix_fmt", "nv12", "-fps_mode", "passthrough", "-f", "rawvideo", "-")
    n = w * h * 3 // 2
    for i in range(0, len(raw), n): sums.append(f"{name} {i // n} {hashlib.md5(raw[i:i + n]).hexdigest()}")
# A change of size in the middle.
a, b = (out / "main-180.v").read_bytes(), (out / "high-360.v").read_bytes()
(out / "change.v").write_bytes(a + b[4 + struct.unpack("<I", b[:4])[0]:])
AUDIO = {
    "lc-stereo": (["-c:a", "aac"], 44100, "stereo"), "lc-mono": (["-c:a", "aac"], 22050, "mono"), "lc-51": (["-c:a", "aac"], 48000, "5.1"),
    "lc-71": (["-c:a", "aac"], 48000, "7.1"), "lc-96k": (["-c:a", "aac"], 96000, "stereo"), "lc-8k": (["-c:a", "aac"], 8000, "mono"),
    "he": (["-c:a", "aac_at", "-profile:a", "4", "-b:a", "48k"], 44100, "stereo"), "hev2": (["-c:a", "aac_at", "-profile:a", "28", "-b:a", "32k"], 44100, "stereo"),
}
for name, (args, rate, layout) in AUDIO.items():
    f = f"/tmp/{name}.m4a"
    run("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=440:sample_rate={rate}:duration=1", "-af", f"aformat=channel_layouts={layout}", *args, f)
    s = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-show_data", "-of", "json", f))["streams"][0]
    asc = bytes.fromhex("".join(l[10:50].replace(" ", "") for l in s["extradata"].strip().splitlines()))
    data = Path(f).read_bytes()
    write(name + ".a", struct.pack("<II", int(s["sample_rate"]), s["channels"]) + asc, [data[p:p + n] for p, n in packets(f)])
    print(name, s["sample_rate"], s["channels"], s.get("profile"), asc.hex())
(out / "sums.txt").write_text("\n".join(sums) + "\n")
