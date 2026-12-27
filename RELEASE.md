The Chromium Embedded Framework's "minimal" distribution, built from CEF's unchanged sources with the H.264 and AAC decoders of Chromium's FFmpeg
switched on, for each system whose name is in a file here. The settings are in the `.args.gn` file, the checksum in `.sha256`.

These settings also let Chromium play HEVC with a decoder of the system. No HEVC decoder is in these files.

H.264, AAC and HEVC are covered by patents in some countries. No patent licence comes with these files: whoever distributes
them has to find out whether one is needed. The licences of CEF and Chromium are inside the archives.
