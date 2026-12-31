#pragma once
#include <cstdlib>
#define CHECK(a) do { if (!(a)) abort(); } while (0)
#define CHECK_LT(a, b) CHECK((a) < (b))
#define CHECK_GE(a, b) CHECK((a) >= (b))
