// What a Linux system's own FFmpeg does with H.264 and AAC, without Chromium: loaded while running, as the engine would do it.
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <glob.h>
#include <libavcodec/avcodec.h>
#include <libavutil/channel_layout.h>
#include <libavutil/opt.h>
#include <libavutil/pixdesc.h>
#include <libavutil/md5.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define FUNCTIONS(F) F(avcodec_version) F(avcodec_configuration) F(avcodec_find_decoder_by_name) F(avcodec_alloc_context3) F(avcodec_open2) F(avcodec_send_packet) \
  F(avcodec_receive_frame) F(avcodec_flush_buffers) F(avcodec_free_context) F(avcodec_parameters_alloc) F(avcodec_parameters_to_context) F(avcodec_parameters_free) \
  F(av_packet_alloc) F(av_packet_free) F(av_new_packet) F(av_packet_unref)
#define OF_UTIL(F) F(av_frame_alloc) F(av_frame_free) F(av_frame_unref) F(av_mallocz) F(av_md5_sum) F(av_log_set_level) F(av_opt_set_int) F(av_get_pix_fmt)
#define DECLARE(f) static typeof(&f) p_##f;
FUNCTIONS(DECLARE) OF_UTIL(DECLARE)

struct packets { char head[4096]; int head_size, count; unsigned char* data[400]; int size[400]; };
static int read_all(const char* path, struct packets* p) {
  FILE* f = fopen(path, "rb"); unsigned n; memset(p, 0, sizeof *p);
  if (!f || fread(&n, 4, 1, f) != 1 || n >= sizeof p->head) return 0;
  p->head_size = fread(p->head, 1, n, f);
  while (p->count < 400 && fread(&n, 4, 1, f) == 1) { p->data[p->count] = malloc(n); p->size[p->count] = fread(p->data[p->count], 1, n, f); ++p->count; }
  fclose(f); return 1;
}
static AVCodecContext* open_one(const AVCodec* codec, const void* extra, int size, int rate, int channels) {
  AVCodecContext* c = p_avcodec_alloc_context3(codec);
  AVCodecParameters* q = p_avcodec_parameters_alloc();
  q->codec_type = codec->type; q->codec_id = codec->id;
  if (size) { q->extradata = p_av_mallocz(size + AV_INPUT_BUFFER_PADDING_SIZE); memcpy(q->extradata, extra, size); q->extradata_size = size; }
  p_avcodec_parameters_to_context(c, q); p_avcodec_parameters_free(&q);
  if (rate) c->sample_rate = rate;
#if LIBAVCODEC_VERSION_INT < AV_VERSION_INT(59, 24, 100)
  c->channels = channels;
#else
  c->ch_layout.nb_channels = channels;
#endif
  if (p_av_opt_set_int(c, "threads", 3, 0) < 0) printf("threads not set\n");
  return p_avcodec_open2(c, codec, NULL) < 0 ? NULL : c;
}
static char sums[60000];
static void video(const char* path, const char* name, const AVCodec* codec) {
  struct packets p; if (!read_all(path, &p)) return;
  AVCodecContext* c = open_one(codec, 0, 0, 0, 0);
  if (!c) { printf("  %-12s not opened\n", name); return; }
  AVPacket* k = p_av_packet_alloc(); AVFrame* f = p_av_frame_alloc(); int out = 0, same = 0, bad = 0, first = -1; char order[4000] = "";
  for (int i = 0; i <= p.count; ++i) {
    if (i < p.count) { p_av_new_packet(k, p.size[i]); memcpy(k->data, p.data[i], p.size[i]); k->pts = i; if (p_avcodec_send_packet(c, k) < 0) ++bad; p_av_packet_unref(k); }
    else p_avcodec_send_packet(c, NULL);
    while (p_avcodec_receive_frame(c, f) >= 0) {
      if (first < 0) first = i;
      int w = f->width, h = f->height; unsigned char *all = malloc(w * h * 3 / 2), *o = all, md5[16]; char line[100];
      if (f->format == AV_PIX_FMT_YUV420P) {
        for (int y = 0; y < h; ++y, o += w) memcpy(o, f->data[0] + y * f->linesize[0], w);
        for (int y = 0; y < h / 2; ++y) for (int x = 0; x < w / 2; ++x) { *o++ = f->data[1][y * f->linesize[1] + x]; *o++ = f->data[2][y * f->linesize[2] + x]; }
        p_av_md5_sum(md5, all, w * h * 3 / 2);
        int n = sprintf(line, "%s %d ", name, out); for (int j = 0; j < 16; ++j) n += sprintf(line + n, "%02x", md5[j]);
        if (strstr(sums, line)) ++same;
        int is = -1; for (int q = 0; q < p.count; ++q) { char t[100]; sprintf(t, "%s %d %s", name, q, strrchr(line, ' ') + 1); if (strstr(sums, t)) is = q; }
        sprintf(order + strlen(order), " %d", is);
      }
      free(all); ++out; p_av_frame_unref(f);
    }
  }
  printf("  %-12s %d packets, %d pictures, %d the same, %d refused, first after %d\n", name, p.count, out, same, bad, first + 1);
  if (same != out) printf("    came as%s\n", order);
}
static void sound(const char* path, const char* name, const AVCodec* codec) {
  struct packets p; if (!read_all(path, &p)) return;
  unsigned rate, channels; memcpy(&rate, p.head, 4); memcpy(&channels, p.head + 4, 4);
  AVCodecContext* c = open_one(codec, p.head + 8, p.head_size - 8, rate, channels);
  if (!c) { printf("  %-12s not opened\n", name); return; }
  AVPacket* k = p_av_packet_alloc(); AVFrame* f = p_av_frame_alloc(); int frames = 0, samples = 0, bad = 0, r = 0, ch = 0, format = -1;
  for (int i = 0; i <= p.count; ++i) {
    if (i < p.count) { p_av_new_packet(k, p.size[i]); memcpy(k->data, p.data[i], p.size[i]); if (p_avcodec_send_packet(c, k) < 0) ++bad; p_av_packet_unref(k); }
    else p_avcodec_send_packet(c, NULL);
    while (p_avcodec_receive_frame(c, f) >= 0) {
      ++frames; samples += f->nb_samples; r = f->sample_rate; format = f->format;
#if LIBAVCODEC_VERSION_INT < AV_VERSION_INT(59, 24, 100)
      ch = f->channels;
#else
      ch = f->ch_layout.nb_channels;
#endif
      p_av_frame_unref(f);
    }
  }
  printf("  %-12s said %u Hz %u ch, %d packets: %d frames, %d samples, %d Hz %d ch format %d, %d refused\n", name, rate, channels, p.count, frames, samples, r, ch, format, bad);
}
static int count_in(const char* folder) { DIR* d = opendir(folder); int n = -2; while (d && readdir(d)) ++n; if (d) closedir(d); return n; }
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }
static long memory(void) { char l[200]; long sum = 0, kb; FILE* f = fopen("/proc/self/smaps_rollup", "r"); while (f && fgets(l, sizeof l, f)) if (sscanf(l, "Private_Dirty: %ld", &kb) == 1) sum = kb; if (f) fclose(f); return sum; }
int main(int argc, char** argv) {
  double start = now(); int fds = count_in("/proc/self/fd"); long before = memory();
  char file[4096]; snprintf(file, sizeof file, "%s/sums.txt", argv[1]); FILE* f = fopen(file, "r"); if (f) { sums[fread(sums, 1, sizeof sums - 1, f)] = 0; fclose(f); }
  snprintf(file, sizeof file, "libavcodec.so.%d", LIBAVCODEC_VERSION_MAJOR);
  void* codec = dlopen(file, RTLD_NOW | RTLD_LOCAL); if (!codec) { printf("NOT LOADED %s\n", dlerror()); return 1; }
  snprintf(file, sizeof file, "libavutil.so.%d", LIBAVUTIL_VERSION_MAJOR);
  void* util = dlopen(file, RTLD_NOW | RTLD_LOCAL); if (!util) { printf("NOT LOADED %s\n", dlerror()); return 1; }
#define FROM_CODEC(f) if (!(p_##f = dlsym(codec, #f))) printf("missing " #f "\n");
#define FROM_UTIL(f) if (!(p_##f = dlsym(util, #f))) printf("missing " #f "\n");
  FUNCTIONS(FROM_CODEC) OF_UTIL(FROM_UTIL)
  printf("loading: %.0f ms, %ld KB, %d threads, %d files more open\n", now() - start, memory() - before, count_in("/proc/self/task"), count_in("/proc/self/fd") - fds);
  p_av_log_set_level(AV_LOG_QUIET);
  unsigned v = p_avcodec_version(); Dl_info where; dladdr((void*)p_avcodec_version, &where);
  printf("libavcodec %u.%u.%u from %s\n", v >> 16, v >> 8 & 255, v & 255, where.dli_fname);
  printf("layout: packet data %zu size %zu pts %zu; frame data %zu line %zu width %zu samples %zu format %zu pts %zu rate %zu; parameters extra %zu size %zu\n", offsetof(AVPacket, data), offsetof(AVPacket, size),
         offsetof(AVPacket, pts), offsetof(AVFrame, data), offsetof(AVFrame, linesize), offsetof(AVFrame, width), offsetof(AVFrame, nb_samples), offsetof(AVFrame, format), offsetof(AVFrame, pts), offsetof(AVFrame, sample_rate),
         offsetof(AVCodecParameters, extradata), offsetof(AVCodecParameters, extradata_size));
#define AT(f) printf(" " #f "=%zu", offsetof(AVFrame, f));
  printf("AVFrame:"); AT(extended_data) AT(height) AT(sample_aspect_ratio) AT(color_range) AT(color_primaries) AT(color_trc) AT(colorspace) AT(crop_top) AT(sample_rate) AT(buf) AT(flags)
#if LIBAVCODEC_VERSION_INT < AV_VERSION_INT(59, 24, 100)
  AT(channel_layout) AT(channels)
#else
  AT(ch_layout.u.mask) AT(ch_layout.nb_channels)
#endif
  printf("\nAVCodecParameters: type=%zu id=%zu; AVCodec: type=%zu id=%zu; H264=%d AAC=%d FLTP=%d\nformats:", offsetof(AVCodecParameters, codec_type), offsetof(AVCodecParameters, codec_id), offsetof(AVCodec, type), offsetof(AVCodec, id), AV_CODEC_ID_H264, AV_CODEC_ID_AAC, AV_SAMPLE_FMT_FLTP);
  const char* formats[] = {"yuv420p", "yuvj420p", "yuv422p", "yuvj422p", "yuv444p", "yuvj444p", "yuv420p10le", "yuv422p10le", "yuv444p10le"};
  for (int i = 0; i < 9; ++i) printf(" %s=%d", formats[i], p_av_get_pix_fmt(formats[i]));
  printf("\n");
  const char* names[] = {"h264", "libopenh264", "aac", "libfdk_aac"};
  for (int n = 0; n < 4; ++n) {
    const AVCodec* one = p_avcodec_find_decoder_by_name(names[n]); printf("== %s: %s\n", names[n], one ? "there" : "NOT THERE"); if (!one) continue;
    glob_t g; snprintf(file, sizeof file, "%s/*.%s", argv[1], n < 2 ? "v" : "a"); glob(file, 0, 0, &g);
    for (size_t i = 0; i < g.gl_pathc; ++i) { char name[200]; strcpy(name, strrchr(g.gl_pathv[i], '/') + 1); *strrchr(name, '.') = 0; (n < 2 ? video : sound)(g.gl_pathv[i], name, one); }
    globfree(&g);
  }
  printf("loaded for it: "); fflush(stdout); f = fopen("/proc/self/maps", "r"); char line[4096], last[4096] = "";
  int count = 0; while (fgets(line, sizeof line, f)) { char* s = strstr(line, "/"); if (s && strstr(s, ".so") && strcmp(s, last)) { strcpy(last, s); ++count; } } printf("%d libraries\n", count);
  return 0;
}
