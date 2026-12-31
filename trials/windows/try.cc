// What Windows' own decoders for H.264 and AAC do with the streams in data/, by themselves: cl /std:c++20 /EHsc try.cc
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <codecapi.h>
#include <mfapi.h>
#include <mferror.h>
#include <mfidl.h>
#include <mftransform.h>
#include <mmreg.h>
#include <psapi.h>
#include <stdio.h>
#include <strmif.h>
#include <wmcodecdsp.h>
#include <wrl/client.h>
#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#pragma comment(lib, "mfplat")
#pragma comment(lib, "psapi")
#pragma comment(lib, "mf")
#pragma comment(lib, "mfuuid")
#pragma comment(lib, "wmcodecdspuuid")
#pragma comment(lib, "strmiids")
#pragma comment(lib, "bcrypt")
#pragma comment(lib, "ole32")
#pragma comment(lib, "oleaut32")
using Microsoft::WRL::ComPtr;
using Bytes = std::vector<uint8_t>;

static std::string Md5(const Bytes& b) {
  uint8_t h[16];
  BCryptHash(BCRYPT_MD5_ALG_HANDLE, nullptr, 0, const_cast<uint8_t*>(b.data()), (ULONG)b.size(), h, 16);
  char s[33];
  for (int i = 0; i < 16; ++i) sprintf_s(s + 2 * i, 3, "%02x", h[i]);
  return s;
}
static std::vector<Bytes> Read(const std::filesystem::path& p) {
  std::ifstream f(p, std::ios::binary);
  std::vector<Bytes> all;
  uint32_t n;
  while (f.read((char*)&n, 4)) { Bytes b(n); f.read((char*)b.data(), n); all.push_back(b); }
  return all;
}
static ComPtr<IMFSample> Sample(const uint8_t* data, size_t n, LONGLONG time, LONGLONG length) {
  ComPtr<IMFSample> s; ComPtr<IMFMediaBuffer> b; BYTE* p;
  MFCreateSample(&s); MFCreateMemoryBuffer((DWORD)n, &b);
  if (data) { b->Lock(&p, nullptr, nullptr); memcpy(p, data, n); b->Unlock(); b->SetCurrentLength((DWORD)n); }
  s->AddBuffer(b.Get()); s->SetSampleTime(time); s->SetSampleDuration(length);
  return s;
}
static ComPtr<IMFTransform> Make(GUID category, GUID major, GUID sub) {
  MFT_REGISTER_TYPE_INFO in{major, sub};
  IMFActivate** acts = nullptr; UINT32 n = 0;
  HRESULT hr = MFTEnumEx(category, MFT_ENUM_FLAG_SYNCMFT | MFT_ENUM_FLAG_LOCALMFT | MFT_ENUM_FLAG_SORTANDFILTER, &in, nullptr, &acts, &n);
  ComPtr<IMFTransform> t;
  for (UINT32 i = 0; i < n; ++i) {
    wchar_t* name = nullptr; UINT32 l;
    acts[i]->GetAllocatedString(MFT_FRIENDLY_NAME_Attribute, &name, &l);
    printf("  decoder %u: %ls\n", i, name ? name : L"?");
    CoTaskMemFree(name);
    if (!t) { HRESULT a = acts[i]->ActivateObject(IID_PPV_ARGS(&t)); if (FAILED(a)) printf("  activate %08lx\n", a); }
    acts[i]->Release();
  }
  if (!n) printf("  none (%08lx)\n", hr);
  CoTaskMemFree(acts);
  return t;
}

struct Picture { int w, h, stride, coded; RECT crop; };
static HRESULT VideoOutput(IMFTransform* t, Picture& v) {
  for (DWORD i = 0;; ++i) {
    ComPtr<IMFMediaType> type;
    HRESULT hr = t->GetOutputAvailableType(0, i, &type);
    if (FAILED(hr)) return hr;
    GUID sub; type->GetGUID(MF_MT_SUBTYPE, &sub);
    if (sub != MFVideoFormat_NV12) continue;
    if (FAILED(hr = t->SetOutputType(0, type.Get(), 0))) return hr;
    UINT32 w = 0, h = 0, stride = 0; MFVideoArea a{};
    MFGetAttributeSize(type.Get(), MF_MT_FRAME_SIZE, &w, &h);
    type->GetUINT32(MF_MT_DEFAULT_STRIDE, &stride);
    HRESULT ap = type->GetBlob(MF_MT_MINIMUM_DISPLAY_APERTURE, (UINT8*)&a, sizeof a, nullptr);
    v.w = w; v.h = h; v.stride = stride ? (int)stride : (int)w;
    v.crop = SUCCEEDED(ap) ? RECT{a.OffsetX.value, a.OffsetY.value, a.OffsetX.value + a.Area.cx, a.OffsetY.value + a.Area.cy} : RECT{0, 0, (LONG)w, (LONG)h};
    MFT_OUTPUT_STREAM_INFO info{}; t->GetOutputStreamInfo(0, &info);
    UINT32 range = 99, matrix = 99, il = 99;
    type->GetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, &range); type->GetUINT32(MF_MT_YUV_MATRIX, &matrix); type->GetUINT32(MF_MT_INTERLACE_MODE, &il);
    printf("  output %ux%u stride %d crop %ld,%ld-%ld,%ld bytes %lu flags %lx range %u matrix %u interlace %u\n", w, h, v.stride, v.crop.left, v.crop.top, v.crop.right, v.crop.bottom, info.cbSize, info.dwFlags, range, matrix, il);
    return S_OK;
  }
}

static void Video(const std::filesystem::path& p, const std::map<std::string, std::string>& sums, bool low, bool threads, const char* trick = "") {
  std::string name = p.stem().string();
  printf("== %s%s %s\n", name.c_str(), low ? " (low latency)" : "", trick);
  auto all = Read(p);
  int w, h; sscanf_s(std::string(all[0].begin(), all[0].end()).c_str(), "%dx%d", &w, &h);
  std::vector<LONGLONG> shown; { std::istringstream l(std::string(all[0].begin(), all[0].end())); std::string size; l >> size; LONGLONG n; while (l >> n) shown.push_back(n); }
  auto t = Make(MFT_CATEGORY_VIDEO_DECODER, MFMediaType_Video, MFVideoFormat_H264);
  if (!t) return;
  ComPtr<ICodecAPI> api; t.As(&api);
  VARIANT var; VariantInit(&var); var.vt = VT_UI4;
  if (api && low) { var.ulVal = 1; printf("  low latency %08lx\n", api->SetValue(&CODECAPI_AVLowLatencyMode, &var)); }
  if (api && threads) { var.ulVal = 4; printf("  threads %08lx\n", api->SetValue(&CODECAPI_AVDecNumWorkerThreads, &var)); }
  ComPtr<IMFMediaType> in; MFCreateMediaType(&in);
  in->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video); in->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
  in->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_MixedInterlaceOrProgressive);
  MFSetAttributeSize(in.Get(), MF_MT_FRAME_SIZE, w, h);
  HRESULT hr = t->SetInputType(0, in.Get(), 0);
  if (FAILED(hr)) { printf("  input type %08lx\n", hr); return; }
  Picture v{}; if (FAILED(hr = VideoOutput(t.Get(), v))) { printf("  output type %08lx\n", hr); return; }
  t->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
  t->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
  int got = 0, same = 0, late = 0, delay = -1, fed = 0; LONGLONG last = -1; bool ordered = true; std::string bad;
  auto start = std::chrono::steady_clock::now();
  auto pump = [&]() -> HRESULT {
    for (;;) {
      MFT_OUTPUT_STREAM_INFO info{}; t->GetOutputStreamInfo(0, &info);
      MFT_OUTPUT_DATA_BUFFER o{}; ComPtr<IMFSample> s;
      if (!(info.dwFlags & MFT_OUTPUT_STREAM_PROVIDES_SAMPLES)) { s = Sample(nullptr, info.cbSize, 0, 0); o.pSample = s.Get(); }
      DWORD status = 0; HRESULT r = t->ProcessOutput(0, 1, &o, &status);
      if (o.pEvents) o.pEvents->Release();
      if (r == MF_E_TRANSFORM_STREAM_CHANGE) { if (FAILED(r = VideoOutput(t.Get(), v))) return r; continue; }
      if (FAILED(r)) return r;
      if (delay < 0) delay = fed;
      ComPtr<IMFMediaBuffer> b; o.pSample->ConvertToContiguousBuffer(&b);
      LONGLONG time = -1; o.pSample->GetSampleTime(&time); if (time <= last) ordered = false; last = time;
      if (time != (got + (*trick == 'j' ? 6 : 0)) * 1000000LL) ++late;
      BYTE* d; DWORD n; b->Lock(&d, nullptr, &n);
      int cw = v.crop.right - v.crop.left, ch = v.crop.bottom - v.crop.top; Bytes px;
      if (!got) printf("  first picture: %lu bytes, wanted %d\n", n, v.stride * v.h * 3 / 2);
      if ((DWORD)(v.stride * v.h * 3 / 2) <= n) {
        for (int y = 0; y < ch; ++y) { auto* q = d + (y + v.crop.top) * v.stride + v.crop.left; px.insert(px.end(), q, q + cw); }
        for (int y = 0; y < ch / 2; ++y) { auto* q = d + v.stride * v.h + (y + v.crop.top / 2) * v.stride + v.crop.left; px.insert(px.end(), q, q + cw); }
      }
      b->Unlock();
      auto it = sums.find(name + " " + std::to_string(got + (*trick == 'j' ? 6 : 0)));
      if (it != sums.end() && it->second == Md5(px)) ++same; else bad += " " + std::to_string(got);
      ++got;
      if (info.dwFlags & MFT_OUTPUT_STREAM_PROVIDES_SAMPLES) o.pSample->Release();
    }
  };
  HRESULT end = S_OK;
  for (size_t i = 1; i < all.size(); ++i) {
    if (*trick == 'j' && i == 5) { printf("  flush %08lx\n", t->ProcessMessage(MFT_MESSAGE_COMMAND_FLUSH, 0)); i = 7; got = 0; last = -1; }
    if (*trick == 'b' && i == 3) for (size_t k = 8; k < all[i].size(); ++k) all[i][k] = (uint8_t)(k * 37);
    size_t at = i - 1; LONGLONG n = shown.empty() ? (LONGLONG)at : shown[at % shown.size()] + (LONGLONG)(at / shown.size() * shown.size());
    auto s = Sample(all[i].data(), all[i].size(), n * 1000000, 1000000);
    hr = t->ProcessInput(0, s.Get(), 0);
    if (hr == MF_E_NOTACCEPTING) { pump(); hr = t->ProcessInput(0, s.Get(), 0); }
    if (FAILED(hr)) { printf("  input %zu: %08lx\n", i, hr); break; }
    ++fed;
    end = pump(); if (end != MF_E_TRANSFORM_NEED_MORE_INPUT) { printf("  output after %zu: %08lx\n", i, end); break; }
  }
  t->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0); end = pump();
  double ms = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
  printf("  %zu in, %d out, %d as FFmpeg's, first after %d, times in order %d, %d with another time, end %08lx, %.0f ms%s%s\n", all.size() - 1, got, same, delay, ordered, late, end, ms, bad.empty() ? "" : ", other:", bad.c_str());
}

static void Audio(const std::filesystem::path& p) {
  printf("== %s\n", p.stem().string().c_str());
  auto all = Read(p);
  uint32_t rate, ch; memcpy(&rate, all[0].data(), 4); memcpy(&ch, all[0].data() + 4, 4);
  Bytes asc(all[0].begin() + 8, all[0].end());
  auto t = Make(MFT_CATEGORY_AUDIO_DECODER, MFMediaType_Audio, MFAudioFormat_AAC);
  if (!t) return;
  Bytes wave(sizeof(HEAACWAVEINFO) + asc.size());
  auto* i = (HEAACWAVEINFO*)wave.data();
  i->wfx.wFormatTag = WAVE_FORMAT_MPEG_HEAAC; i->wfx.nChannels = (WORD)ch; i->wfx.nSamplesPerSec = rate; i->wfx.wBitsPerSample = 32;
  i->wfx.nAvgBytesPerSec = rate * ch * 4; i->wfx.nBlockAlign = 1; i->wfx.cbSize = (WORD)(wave.size() - sizeof(WAVEFORMATEX));
  i->wAudioProfileLevelIndication = 0xfe;
  memcpy(wave.data() + sizeof(HEAACWAVEINFO), asc.data(), asc.size());
  ComPtr<IMFMediaType> in; MFCreateMediaType(&in);
  HRESULT hr = MFInitMediaTypeFromWaveFormatEx(in.Get(), (WAVEFORMATEX*)wave.data(), (UINT32)wave.size());
  hr = t->SetInputType(0, in.Get(), 0);
  if (FAILED(hr)) { printf("  input type %08lx\n", hr); return; }
  UINT32 bytes = 0;
  auto output = [&]() -> HRESULT {
    ComPtr<IMFMediaType> best;
    for (DWORD k = 0;; ++k) {
      ComPtr<IMFMediaType> type; if (FAILED(t->GetOutputAvailableType(0, k, &type))) break;
      GUID sub; UINT32 c = 0, r = 0, mask = 0; type->GetGUID(MF_MT_SUBTYPE, &sub);
      type->GetUINT32(MF_MT_AUDIO_NUM_CHANNELS, &c); type->GetUINT32(MF_MT_AUDIO_SAMPLES_PER_SECOND, &r); type->GetUINT32(MF_MT_AUDIO_CHANNEL_MASK, &mask);
      printf("  can give %s %u channels %u Hz mask %x\n", sub == MFAudioFormat_Float ? "float" : "pcm", c, r, mask);
      if (sub == MFAudioFormat_Float && !best) { best = type; bytes = c * 4; }
    }
    return best ? t->SetOutputType(0, best.Get(), 0) : E_FAIL;
  };
  if (FAILED(hr = output())) { printf("  output type %08lx\n", hr); return; }
  size_t frames = 0; int got = 0, first = -1; size_t fed = 0; std::set<size_t> sizes; float peak = 0;
  auto pump = [&]() -> HRESULT {
    for (;;) {
      MFT_OUTPUT_STREAM_INFO info{}; t->GetOutputStreamInfo(0, &info);
      auto s = Sample(nullptr, info.cbSize, 0, 0); MFT_OUTPUT_DATA_BUFFER o{}; o.pSample = s.Get(); DWORD status = 0;
      HRESULT r = t->ProcessOutput(0, 1, &o, &status);
      if (o.pEvents) o.pEvents->Release();
      if (r == MF_E_TRANSFORM_STREAM_CHANGE) { printf("  changes after %zu\n", fed); if (FAILED(r = output())) return r; continue; }
      if (FAILED(r)) return r;
      ComPtr<IMFMediaBuffer> b; s->ConvertToContiguousBuffer(&b); BYTE* d; DWORD n; b->Lock(&d, nullptr, &n);
      if (first < 0) first = (int)fed;
      frames += n / bytes; sizes.insert(n / bytes); ++got;
      for (DWORD k = 0; k + 4 <= n; k += 4) peak = std::max(peak, std::abs(*(float*)(d + k)));
      b->Unlock();
    }
  };
  HRESULT end = S_OK;
  for (size_t k = 1; k < all.size(); ++k) {
    auto s = Sample(all[k].data(), all[k].size(), (LONGLONG)k * 200000, 200000);
    hr = t->ProcessInput(0, s.Get(), 0);
    if (FAILED(hr)) { printf("  input %zu: %08lx\n", k, hr); break; }
    ++fed; end = pump(); if (end != MF_E_TRANSFORM_NEED_MORE_INPUT) { printf("  output after %zu: %08lx\n", k, end); break; }
  }
  t->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0); end = pump();
  printf("  %zu in, %d out, %zu frames, first after %d, peak %.3f, end %08lx, sizes", all.size() - 1, got, frames, first, peak, end);
  for (auto n : sizes) printf(" %zu", n); printf("\n");
}

// As in Chromium's thread pool: a thread without COM, the decoder by its class, and two streams one after the other.
static DWORD WINAPI Bare(void* path) {
  ComPtr<IMFTransform> t;
  printf("== by its class\n  without COM %08lx\n", CoCreateInstance(__uuidof(CMSH264DecoderMFT), nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&t)));
  CO_MTA_USAGE_COOKIE cookie; HRESULT hr = CoIncrementMTAUsage(&cookie);
  printf("  with its use counted %08lx %08lx\n", hr, CoCreateInstance(__uuidof(CMSH264DecoderMFT), nullptr, CLSCTX_INPROC_SERVER, IID_PPV_ARGS(&t)));
  if (!t) return 1;
  auto all = Read(*(std::filesystem::path*)path);
  ComPtr<IMFMediaType> in; MFCreateMediaType(&in);
  in->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video); in->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264); MFSetAttributeSize(in.Get(), MF_MT_FRAME_SIZE, 640, 360);
  in->SetUINT32(MF_MT_INTERLACE_MODE, MFVideoInterlace_MixedInterlaceOrProgressive);
  Picture v{}; hr = t->SetInputType(0, in.Get(), 0); HRESULT out = VideoOutput(t.Get(), v); printf("  input %08lx output %08lx\n", hr, out);
  for (int round = 0; round < 3; ++round) {
    int got = 0; LONGLONG first = -99, last = -99;
    auto pump = [&] {
      for (;;) {
        MFT_OUTPUT_STREAM_INFO info{}; t->GetOutputStreamInfo(0, &info); auto s = Sample(nullptr, info.cbSize, 0, 0);
        MFT_OUTPUT_DATA_BUFFER o{}; o.pSample = s.Get(); DWORD status = 0; HRESULT r = t->ProcessOutput(0, 1, &o, &status);
        if (r == MF_E_TRANSFORM_STREAM_CHANGE) { VideoOutput(t.Get(), v); continue; }
        if (FAILED(r)) return r;
        s->GetSampleTime(&last); if (!got++) first = last;
      }
    };
    // The second round starts before zero, as a cut video does.
    for (size_t i = 1; i < all.size(); ++i) { auto s = Sample(all[i].data(), all[i].size(), ((LONGLONG)i - (round == 1 ? 5 : 1)) * 1000000 + 10, 1000000); t->ProcessInput(0, s.Get(), 0); pump(); }
    HRESULT drain = t->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0); HRESULT end = pump(); HRESULT flush = t->ProcessMessage(MFT_MESSAGE_COMMAND_FLUSH, 0);
    printf("  round %d: %d out, times %lld to %lld, drain %08lx end %08lx flush %08lx\n", round, got, first, last, drain, end, flush);
  }
  return 0;
}

// The libraries that came in since the last time.
static void Loaded(const char* after) {
  static std::set<std::string> known;
  HMODULE all[1024]; DWORD n = 0; EnumProcessModules(GetCurrentProcess(), all, sizeof all, &n);
  printf("loaded after %s:", after);
  for (DWORD i = 0; i < n / sizeof(HMODULE); ++i) { char name[MAX_PATH]; GetModuleBaseNameA(GetCurrentProcess(), all[i], name, MAX_PATH); if (known.insert(name).second) printf(" %s", name); }
  printf("\n");
}

int main(int argc, char** argv) {
  setvbuf(stdout, nullptr, _IONBF, 0);
  std::filesystem::path one = "data/high-360.v"; MFStartup(MF_VERSION, MFSTARTUP_LITE);
  HANDLE bare = CreateThread(nullptr, 0, Bare, &one, 0, nullptr); WaitForSingleObject(bare, INFINITE);
  CoInitializeEx(nullptr, COINIT_MULTITHREADED);
  printf("MFStartup %08lx\n", MFStartup(MF_VERSION, MFSTARTUP_LITE));
  Loaded("start");
  std::filesystem::path dir = argc > 1 ? argv[1] : "data";
  std::map<std::string, std::string> sums; std::ifstream f(dir / "sums.txt"); std::string a, b, c;
  while (f >> a >> b >> c) sums[a + " " + b] = c;
  Audio(dir / "lc-stereo.a"); Loaded("sound");
  Video(dir / "high-360.v", sums, false, false); Loaded("video");
  Video(dir / "high-360.v", sums, false, false, "jump"); Video(dir / "high-360.v", sums, false, false, "broken");
  Loaded("both");
  for (auto& e : std::filesystem::directory_iterator(dir)) {
    if (e.path().extension() == ".a") Audio(e.path());
    if (e.path().extension() == ".v") { Video(e.path(), sums, false, false); Video(e.path(), sums, true, true); }
  }
}
