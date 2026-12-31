// Just enough of Chromium's base for system_ffmpeg.cc of the patch to be compiled and tried without Chromium.
#pragma once
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <span>
namespace base {
template <typename T>
struct span : std::span<T> {
  using std::span<T>::span;
  span(std::span<T> s) : std::span<T>(s) {}
  void copy_from(span<const T> from) { if (from.size() != this->size()) abort(); memcpy(this->data(), from.data(), from.size() * sizeof(T)); }
};
template <typename T> span(T*, size_t) -> span<T>;
}  // namespace base
