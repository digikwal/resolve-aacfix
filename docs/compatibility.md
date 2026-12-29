# Resolve Studio compatibility

Latest 21.x target checked on **2026-12-29**: **21.2.2**, from
[Blackmagic's download catalog](https://www.blackmagicdesign.com/api/support/us/downloads.json).

| Version | Evidence | Remaining validation |
|---|---|---|
| Studio 21.0.0, 21.0.3 | Historical signature validation | Re-test with this release's FFmpeg 6.1.7 libraries |
| Studio 21.0.4 | Historical full playback test with the previous payload | Re-test playback with the updated libraries |
| Studio 21.2.2 Linux x86-64 | User-supplied installer; all signatures, 8/8 trampolines, library loading, install/status/uninstall | GUI playback on a licensed GPU workstation |

The 21.2.2 QuickTime dispatcher keeps its fourcc in **r12d**, replacing r15d in
the earlier layout. The signature engine accepts both explicitly and requires
exactly one matching location across the alternatives. The patch passes the
decoded register to `redirect`; it does not guess an address from a version string.
All other QuickTime and Matroska signatures matched the supplied binary unchanged.

Original 21.2.2 binary SHA-256:

```text
a67c6b866da7e5ba96c3ff6873c9d7e5f535d47951a1c75124384204513bd94c
```

Validated locally:

- Startup detects **DaVinci Resolve Studio 21.2.2 (build 9)** from the supplied
  binary's embedded metadata, including the Studio edition marker.
- `aac-fix check`: all QuickTime and Matroska sites and all four library ABI majors match.
- `aac-fix install`: e9tool reports `num_patched = 8 / 8 (100.00%)`.
- `aac-fix status`: all four libraries load, AAC exists and the install hashes match.
- All **61** versioned FFmpeg imports in the 21.2.2 binary are exported by the
  replacement library set.
- `aac-fix uninstall`: the original binary and library set are restored.
- Legacy repair: a patched 21.2.2 binary with mixed libraries and its install record
  removed was repaired from the supplied `.run`; all five new original backups
  matched the pristine installer, and uninstall restored their original hashes.
- FFmpeg 6.1.7 built against glibc 2.28; SONAME, RUNPATH, codec inventory,
  AV3A ID 86119 and LGPL configuration checks pass.
- Native AAC encode/decode smoke test: five decoded stereo frames at 48000 Hz
  from silent input. This tests the shipped libraries, not Resolve's GUI playback.

The test installer and extracted binary are ignored by Git and excluded from
release archives. No part of Resolve is redistributed.

To repeat the read-only compatibility check on an installed copy:

```sh
./aac-fix check /opt/resolve
```

After installing, import a short `.mp4` or `.mov` with AAC, then a video-containing
`.mkv` with AAC. Check audio playback and sample rate. Recheck AC-3, FLAC, ALAC,
MP3 and PCM clips before using the installation for production work. Existing
format limitations in the README still apply; a signature match alone does not
prove playback correctness.
