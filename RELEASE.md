The Chromium Embedded Framework's "minimal" distribution, for each system whose name is in a file here. It is built from CEF's and Chromium's sources
with the changes in `patches/`: the system decodes H.264 and AAC, and no decoder for them is in these files. On Linux that is the FFmpeg that
the system has. The settings are in the `.args.gn` file, the checksum in `.sha256`.

These settings also let Chromium play HEVC with a decoder of the system. No HEVC decoder is in these files.

H.264, AAC and HEVC are covered by patents in some countries. No patent licence comes with these files: whoever distributes
them has to find out whether one is needed. The licences of CEF and Chromium are inside the archives.
