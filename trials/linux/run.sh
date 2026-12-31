#!/bin/sh
# Installs a compiler and the system's FFmpeg, then tries it. "full": with the packages beside Fedora's and
# openSUSE's own; "beside": with the library that RPM Fusion puts beside Fedora's.
set -e
if command -v apt-get; then export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq g++ libssl-dev git libavcodec-dev
elif command -v dnf; then
  dnf install -y -q gcc-c++ openssl-devel git findutils util-linux ffmpeg-free-devel
  if [ -n "$1" ]; then dnf install -y -q "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm"; fi
  if [ "$1" = full ]; then dnf install -y -q ffmpeg-devel --allowerasing; fi
  if [ "$1" = beside ]; then dnf install -y -q libavcodec-freeworld; fi
elif command -v pacman; then pacman -Syu --noconfirm --needed gcc openssl git ffmpeg
else
  zypper -n in -l gcc-c++ libopenssl-devel git findutils "pkgconfig(libavcodec)"
  if [ "$1" = full ]; then
    zypper -n ar -cfp 90 https://ftp.gwdg.de/pub/linux/misc/packman/suse/openSUSE_Tumbleweed/ packman
    zypper -n --gpg-auto-import-keys dup -l --from packman --allow-vendor-change
  fi
fi > /tmp/log 2>&1 || { tail -30 /tmp/log; exit 1; }
I=$(ls -d /usr/include/libavcodec /usr/include/*/libavcodec 2>/dev/null | head -1)
gcc -std=gnu2x -w -O1 -I "${I%/*}" /trials/linux/try.c -o /tmp/try -ldl
/tmp/try /trials/windows/data
find / -xdev -name "libavcodec.so.*" -type l 2>/dev/null
# The patch's own part that does it. As somebody who can't write to the system's folders: else it refuses to load from them.
mkdir -p /tmp/own && cd /tmp/own && git init -q && git apply --include="media/base/system_ffmpeg.*" /patches/linux-ffmpeg.patch
g++ -std=c++20 -O1 -g -Wall -Wno-attributes -I . -I /trials/linux/stubs /trials/linux/patched.cc media/base/system_ffmpeg.cc -o /tmp/patched -ldl -lcrypto -lpthread
chmod 755 /tmp/own /tmp/patched
"/tmp/patched" /trials/windows/data none
setpriv --reuid=65534 --regid=65534 --clear-groups /tmp/patched /trials/windows/data "$2"
