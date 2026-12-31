#!/bin/sh
# Installs a compiler and the system's FFmpeg, then tries it. "full": with the packages beside Fedora's and openSUSE's own.
set -e
if command -v apt-get; then export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq gcc libc6-dev libavcodec-dev
elif command -v dnf; then
  dnf install -y -q gcc ffmpeg-free-devel
  if [ "$1" = full ]; then
    dnf install -y -q "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm"
    dnf swap -y -q ffmpeg-free ffmpeg --allowerasing || dnf install -y -q ffmpeg-libs --allowerasing
  fi
elif command -v pacman; then pacman -Syu --noconfirm --needed gcc ffmpeg
else
  zypper -n in -l gcc "pkgconfig(libavcodec)"
  if [ "$1" = full ]; then
    zypper -n ar -cfp 90 https://ftp.gwdg.de/pub/linux/misc/packman/suse/openSUSE_Tumbleweed/ packman
    zypper -n --gpg-auto-import-keys dup -l --from packman --allow-vendor-change
  fi
fi > /tmp/log 2>&1 || { tail -30 /tmp/log; exit 1; }
I=$(ls -d /usr/include/libavcodec /usr/include/*/libavcodec 2>/dev/null | head -1)
gcc -std=gnu2x -w -O1 -I "${I%/*}" /trials/linux/try.c -o /tmp/try -ldl
/tmp/try /trials/windows/data
