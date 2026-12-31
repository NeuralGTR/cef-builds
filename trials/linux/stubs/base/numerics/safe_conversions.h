#pragma once
namespace base { template <typename T, typename F> T checked_cast(F f) { return static_cast<T>(f); } }
