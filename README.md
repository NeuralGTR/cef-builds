# CEF builds with H.264 and AAC

Builds of the [Chromium Embedded Framework](https://github.com/chromiumembedded/cef) (CEF) that play MP4 video, for the
built-in browser of [NeuralGTR](https://github.com/NeuralGTR/NeuralGTR)'s coming native desktop app. The CEF project's
[own builds](https://cef-builds.spotifycdn.com/index.html) leave these formats out. Nothing else is changed: the sources are CEF's and
Chromium's, at the version in `VERSION`.

Only macOS on Apple silicon so far. This project isn't affiliated with CEF, Chromium or Google.

## How a build works

A job on GitHub's machines may run for six hours, and Chromium takes longer. So **Build** (`build.yml`) is a chain of parts
(`part.yml`), all driven by `build.py`:

1. The first part fetches the sources with CEF's `automate-git.py` and writes the build files. It stops there if they leave a decoder out.
2. Each part compiles until 295 minutes after its start, packs the whole tree and hands it to the next one.
3. The part that finishes checks the decoders again and makes the archive, with its SHA-256 and settings, as the artifact `cef-macosarm64`.

A part that fails keeps its tree for five days. After a repair, start **Build** with that run's number and the part's
number, and it goes on from there. For a machine that was lost, "Re-run failed jobs" is enough.

**Publish** puts the archive of a finished run into a release. It is started by hand, after the archive has been tried,
and never replaces a published file.

## A new version

Write it into `VERSION`, as CEF names it (`158.0.7+g8900448+chromium-158.0.8127.108`). A new branch of CEF can need another
Xcode: see CEF's [branches and building](https://chromiumembedded.github.io/cef/branches_and_building) and `XCODE` in `build.py`.

## Patents

H.264, AAC and HEVC are covered by patents in some countries. No HEVC decoder is in these files, but the settings also let Chromium play
HEVC with the decoder of macOS. These files come without a patent licence; whoever distributes them
has to find out whether one is needed.

## Tests

```bash
python3 -m unittest discover tests
```

They need `zstd` and GNU tar (`brew install gnu-tar zstd`).

## Licence

The build scripts are under the [MIT licence](LICENSE). The archives they make are not: those carry the licences of CEF and
Chromium, which are inside them.
