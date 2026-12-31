#pragma once
#include <initializer_list>
#include <string>
#include <string_view>
namespace base { inline std::string StrCat(std::initializer_list<std::string_view> all) { std::string s; for (auto a : all) s += a; return s; } }
