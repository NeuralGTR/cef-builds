// Tries media/base/system_ffmpeg.cc, as patches/linux-ffmpeg.patch adds it to Chromium, on the streams of trials/windows/data.
// Without FFmpeg's headers: what it reads comes from the places the patch knows.
#include <dirent.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include <algorithm>
#include <fstream>
#include <iterator>
#include <map>
#include <string>
#include <thread>
#include <vector>

#include "media/base/system_ffmpeg.h"

using namespace media;
using Bytes = std::vector<uint8_t>;
extern "C" unsigned char* MD5(const unsigned char*, size_t, unsigned char*);

static int wrong = 0;
static void Must(bool good, const std::string& what) { if (!good) { ++wrong; printf("  WRONG: %s\n", what.c_str()); } }

static std::vector<Bytes> Read(const std::string& path) {
  std::ifstream f(path, std::ios::binary); std::vector<Bytes> all; uint32_t n;
  while (f.read((char*)&n, 4)) { Bytes b(n); f.read((char*)b.data(), n); all.push_back(b); }
  return all;
}
static std::map<std::string, std::string> sums;

static std::string Sum(const SystemFrame& f) {
  const int w = f.width(), h = f.height(); Bytes all;
  auto y = f.plane(0, w, h), u = f.plane(1, w / 2, h / 2), v = f.plane(2, w / 2, h / 2);
  if (f.format() != SystemFrame::Format::kI420 || y.empty() || u.empty() || v.empty()) return "no picture";
  for (int r = 0; r < h; ++r) all.insert(all.end(), &y[r * f.stride(0)], &y[r * f.stride(0)] + w);
  for (int r = 0; r < h / 2; ++r) for (int c = 0; c < w / 2; ++c) { all.push_back(u[r * f.stride(1) + c]); all.push_back(v[r * f.stride(2) + c]); }
  unsigned char d[16]; MD5(all.data(), all.size(), d); std::string s; char t[3]; for (auto b : d) { sprintf(t, "%02x", b); s += t; } return s;
}

static void Video(const std::string& path, const std::string& name) {
  auto all = Read(path);
  for (int threads : {1, 4}) for (bool low : {false, true}) {
    auto d = SystemDecoder::Create(SystemCodec::kH264, {}, threads, low);
    if (!d) { Must(false, name + " isn't opened"); return; }
    for (int round = 0; round < 3; ++round) {
      std::vector<std::unique_ptr<SystemFrame>> kept; int same = 0; bool sorted = true;
      auto take = [&] { std::unique_ptr<SystemFrame> f; SystemDecoder::Result r; while ((r = d->Receive(&f)) == SystemDecoder::Result::kFrame) kept.push_back(std::move(f)); Must(r == SystemDecoder::Result::kNoFrame, name + ": an error"); };
      // In the second round it stops in the middle, as when somebody jumps to another place.
      const size_t until = round == 1 ? 5 : all.size();
      for (size_t i = 1; i < until; ++i) { Must(d->Send(base::span<const uint8_t>(all[i].data(), all[i].size()), -1000 + int64_t(i)), name + ": not taken"); take(); }
      if (round != 1) { Must(d->SendEnd(), name + ": the end isn't taken"); take();
        for (size_t i = 0; i < kept.size(); ++i) same += Sum(*kept[i]) == sums[name + " " + std::to_string(i)];
        Must(kept.size() == all.size() - 1 && same == int(kept.size()), name + ": " + std::to_string(same) + " of " + std::to_string(kept.size()) + " are the same");
        // The streams say nothing about their colors or the shape of a pixel, and each packet's time comes back with a picture.
        std::vector<int64_t> times; for (auto& f : kept) { times.push_back(f->pts()); Must(f->primaries() == 2 && f->transfer() == 2 && f->matrix() == 2 && (f->range() == 0 || f->range() == 1), name + ": colors " + std::to_string(f->primaries()) + " " + std::to_string(f->transfer()) + " " + std::to_string(f->matrix()) + " " + std::to_string(f->range())); Must((f->pixel_width() == 0 || f->pixel_width() == 1) && f->pixel_height() == 1, name + ": pixels " + std::to_string(f->pixel_width()) + ":" + std::to_string(f->pixel_height())); }
        std::sort(times.begin(), times.end()); for (size_t i = 0; i < times.size(); ++i) sorted = sorted && times[i] == -999 + int64_t(i); Must(sorted, name + ": times"); }
      d->Flush();
      // A picture outlives what was decoded after it, and may go on another thread.
      std::thread([k = std::move(kept)]() mutable { k.clear(); }).join();
    }
  }
}

static void Sound(const std::string& path, const std::string& name) {
  auto all = Read(path); uint32_t rate, channels; memcpy(&rate, all[0].data(), 4); memcpy(&channels, all[0].data() + 4, 4);
  auto d = SystemDecoder::Create(SystemCodec::kAAC, base::span<const uint8_t>(all[0].data() + 8, all[0].size() - 8), 1, false);
  if (!d) { Must(false, name + " isn't opened"); return; }
  const bool he = name.starts_with("he"); int frames = 0; float loudest = 0;
  for (size_t i = 1; i < all.size(); ++i) {
    Must(d->Send(base::span<const uint8_t>(all[i].data(), all[i].size()), 0), name + ": not taken"); std::unique_ptr<SystemFrame> f;
    while (d->Receive(&f) == SystemDecoder::Result::kFrame) {
      ++frames; const int want = name.starts_with("hev2") ? 2 : channels;
      Must(f->format() == SystemFrame::Format::kPlanarF32 && f->channels() == want && f->sample_rate() == (he ? 44100 : int(rate)) && f->samples() == (he ? 2048 : 1024), name + ": what it gives");
      static const std::map<int, uint64_t> places = {{1, 4}, {2, 3}, {6, 0x3f}, {8, 0x63f}};
      const uint64_t mask = f->channel_mask(); Must(mask == places.at(want) || (want == 6 && mask == 0x60f) || (want == 8 && mask == 0xff), name + ": loudspeakers " + std::to_string(mask));
      for (int c = 0; c < f->channels(); ++c) { auto s = f->channel(c); for (int k = 0; k < f->samples(); ++k) { float x; memcpy(&x, &s[k * 4], 4); loudest = std::max(loudest, x); } }
    }
  }
  Must(frames == int(all.size()) - 1, name + ": frames"); Must(loudest > 0.02 && loudest < 1.5, name + ": loudness " + std::to_string(loudest));
}

int main(int argc, char** argv) {
  const std::string data = argv[1]; const std::string expect = argc > 2 ? argv[2] : "both";
  std::ifstream f(data + "/sums.txt"); std::string a, b, c; while (f >> a >> b >> c) sums[a + " " + b] = c;
  Must(!SystemFFmpegDecodes(SystemCodec::kH264) && !SystemDecoder::Create(SystemCodec::kH264, {}, 1, false), "it decodes before it is loaded");
  LoadSystemFFmpeg();
  const bool h264 = SystemFFmpegDecodes(SystemCodec::kH264), aac = SystemFFmpegDecodes(SystemCodec::kAAC);
  printf("H.264 %d, AAC %d\n", h264, aac); Must(h264 == (expect == "both") && aac == (expect != "none"), "expected " + expect);
  DIR* d = opendir(data.c_str()); int tried = 0;
  while (dirent* e = readdir(d)) { std::string n = e->d_name; if (n.size() < 3) continue; auto end = n.substr(n.size() - 2), name = n.substr(0, n.size() - 2);
    if (end == ".v" && h264) { Video(data + "/" + n, name); ++tried; } if (end == ".a" && aac) { Sound(data + "/" + n, name); ++tried; } }
  // Rubbish is refused, and nothing breaks.
  Bytes bad(5000); for (size_t i = 0; i < bad.size(); ++i) bad[i] = uint8_t(i * i * 31 + (i >> 3));
  for (auto codec : {SystemCodec::kH264, SystemCodec::kAAC}) if (auto dec = SystemDecoder::Create(codec, {}, 2, false)) { std::unique_ptr<SystemFrame> fr; bool sent = dec->Send(base::span<const uint8_t>(bad.data(), bad.size()), 0); Must(!sent || dec->Receive(&fr) != SystemDecoder::Result::kFrame, "it decodes rubbish"); }
  printf("%d streams, %d wrong\n", tried, wrong); return wrong != 0;
}
