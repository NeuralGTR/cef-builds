# CEF builds with H.264 and AAC

Builds of the [Chromium Embedded Framework](https://github.com/chromiumembedded/cef) (CEF) that play MP4 video, for the
built-in browser of [NeuralGTR](https://github.com/NeuralGTR/NeuralGTR)'s coming native desktop app. The CEF project's
[own builds](https://cef-builds.spotifycdn.com/index.html) leave these formats out. The sources are CEF's and Chromium's, at the version in
`VERSION`, with the changes in `patches/`, which are only about these formats.

| System | Built on | Hours, on GitHub's free machines | Parts |
| --- | --- | --- | --- |
| `macosarm64` | `xcode-27`, Apple silicon | 17, measured | 4 |
| `macosx64` | the same, for the other processor | about 17 | 4 |
| `linux64` | `ubuntu-24.04` | 8 to 12 | 2 to 3 |
| `linuxarm64` | the same, for the other processor | 13 to 18 | 3 to 4 |
| `windows64` | `windows-2022` | 32 to 40 | 7 to 8 |
| `windowsarm64` | the same, for the other processor | 50 to 60 | 10 to 12 |

**All but `macosx64` have been built.** The hours without "measured" are still the estimates from before that, from what
[ungoogled-chromium](https://github.com/ungoogled-software)'s public builds of Chromium took on the same machines in December 2026, with some room, as
CEF is a little more than Chromium. A build needs 60 GB of disk, and stops in the first minutes if there is less.

- **Processors:** Google gives out its compiler for x64 on Windows and Linux, so what is for ARM is built there too. CEF's own scripts can do that.
- **Windows is built on Windows.** Chromium can be built for it on Linux, but only with files of Visual Studio and the Windows SDK, packed up on a Windows
  computer and put somewhere for each job. Those are Microsoft's and not ours to give out, and Chromium's page on it says nothing about builds as final as these.

This project isn't affiliated with CEF, Chromium or Google.

## How a build works

A job on GitHub's machines may run for six hours, and Chromium takes longer. So **Build** (`build.yml`) is a chain of parts
(`part.yml`) for one system, all driven by `build.py`. All systems can be built at the same time:

1. The first part fetches the sources with CEF's `automate-git.py` and writes the build files. It stops there if a decoder is in them that shouldn't be, or the other way round.
2. Each part compiles until 295 minutes after its start (270 on Windows), packs the whole tree and hands it to the next one.
3. The part that finishes checks the decoders again and makes the archive, with its SHA-256 and settings, as the artifact `cef-<system>`.

The system decodes H.264 and AAC, and no decoder for them is built in. Chromium by itself has the system decode H.264 only
where its hardware can, and of AAC only one rare kind. Our changes for that are in `patches/`; the first part makes them to Chromium's sources and compiles them before all else.
On Windows, `win-h264.patch` adds a decoder that uses Windows' own software one, for videos that the graphics card doesn't take and for computers without one. `win-h264-files.patch` lets it get H.264 from files in the form it reads.
It takes no video smaller than 64x64, and Windows has no AAC with 7.1 channels. `trials/windows` shows what Windows' decoders do with small streams, without Chromium
(`try-windows.yml`). Windows N has no decoders without Microsoft's Media Feature Pack, and plays neither format until that is installed.
On Linux, `linux-ffmpeg.patch` loads the FFmpeg that the system has (4.4 to 9.1) before the sandbox of the pages closes, and decodes with it in the page's own process.
It takes it only from the system's folders and only where the user can't change it, and calls nothing but FFmpeg's own decoders for the two formats. Fedora and openSUSE
leave the one for H.264 out: there RPM Fusion's `libavcodec-freeworld` or Packman's FFmpeg adds it. Without FFmpeg neither format plays, unless the graphics card decodes the video.
`trials/linux` tries that part of the patch with the FFmpeg of eight systems, without Chromium (`try-linux.yml`). A new version of FFmpeg needs a line in `kLayouts`.

A part that fails keeps its tree for five days. After a repair, start **Build** for the same system with that run's number and the part's
number, and it goes on from there. For a machine that was lost, "Re-run failed jobs" is enough.

**Publish** puts the archive of a finished run into the release of its version. It is started by hand for each system, after the archive has been tried,
and never replaces a published file. When the same version is built again with other changes of ours, count `REVISION` up first: its files get a release of their own,
such as `<version>-2`.

## A new version

Write it into `VERSION`, as CEF names it (`158.0.7+g8900448+chromium-158.0.8127.108`), and 1 into `REVISION`. A new branch of CEF can need another
Xcode: see CEF's [branches and building](https://chromiumembedded.github.io/cef/branches_and_building) and `XCODE` in `build.py`.
The same page names the Windows SDK (`WINDOWS_SDK`). GitHub's machines don't have it, so each part installs it from Microsoft, and only when Microsoft signed it.

## Patents

H.264, AAC and HEVC are covered by patents in some countries. The system decodes H.264 and AAC, and no decoder for them is in these files. For HEVC none is either:
the settings let Chromium use the one of macOS, of Windows or of the graphics card's driver on Linux, where there is one. These files come without a patent licence; whoever distributes them
has to find out whether one is needed.

## Tests

```bash
python3 -m unittest discover tests
```

They need `zstd` and GNU tar (`brew install gnu-tar zstd`).

## Licence

The build scripts are under the [MIT licence](LICENSE). The archives they make are not: those carry the licences of CEF and
Chromium, which are inside them.
