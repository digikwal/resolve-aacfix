# resolve-aacfix

Restores **AAC audio decode** in DaVinci Resolve Studio 21.x on Linux.

Blackmagic ship Resolve with AAC removed for licensing reasons, so a great many
ordinary `.mp4` and `.mov` files import with silent audio. This puts it back —
without giving anything else up.

## Step-by-step setup

1. **Download and verify the latest release.** Open
   [GitHub Releases](https://github.com/digikwal/resolve-aacfix/releases/latest)
   and download both the Linux `.tar.gz` bundle and its `.tar.gz.sha256` file
   into the same directory. You need **Python 3.10+**,
   `binutils` (`readelf`) and `procps` (`pgrep`). Versioned Python commands such as
   `python3.11` are detected automatically; the Python modules and patching payload
   are bundled. Installing a release needs no Git, Docker, compiler or Node.js.

   ```sh
   # Replace VERSION with the release version you downloaded.
   sha256sum -c resolve-aacfix-VERSION-linux-x86_64.tar.gz.sha256
   tar -xzf resolve-aacfix-VERSION-linux-x86_64.tar.gz
   cd resolve-aacfix-VERSION-linux-x86_64
   ```

   Continue only if the checksum reports `OK`. If the releases page is empty,
   the first automated release has not finished yet; source builds are described
   below.

2. **Check the installed version and AAC state before making changes.**

   ```sh
   ./aac-fix status /opt/resolve
   ./aac-fix check /opt/resolve
   ```

   At startup, install, repair, uninstall and recovery show the installed version,
   installation path and initial AAC state. For example:

   ```text
   Resolve installation
     Installed : DaVinci Resolve Studio 21.2.2 (build 9)
     Location  : /opt/resolve
     AAC status: not installed
   ```

   The version/build/edition come from metadata inside the installed binary;
   Resolve is not launched. Unknown or conflicting metadata is reported as
   `unknown`, never inferred from the installer filename or latest supported target.
   `status` also checks library loading and the install record; `check` verifies
   patch signatures and the FFmpeg ABI. Neither command changes installed files.
   If an old/partial patch is reported, follow the repair steps below.

3. **Install the fix.** Close Resolve, then run:

   ```sh
   sudo ./aac-fix install /opt/resolve
   ```

   The command reports four steps: preparation, patching, installation and completion.
   If Resolve is still running, it waits until you close it and press Enter; `q`
   stops. If an old/partial patch is detected, it asks for the original installer
   and waits for explicit repair confirmation. Required actions never continue on
   a timer. Without an interactive terminal, the command stops with instructions.

4. **Verify the result and test playback.**

   ```sh
   ./aac-fix status /opt/resolve
   ```

   A successful install reports `AAC support: ACTIVE`. Start Resolve and test a
   short video-containing MP4/MOV and MKV with AAC audio. See the format limitations
   and the distinction between automated checks and GUI playback in [Caveats](#caveats).

5. **Uninstall or recover when needed.**

   ```sh
   sudo ./aac-fix uninstall /opt/resolve   # restore the kept originals
   sudo ./aac-fix recover /opt/resolve     # recover an interrupted operation
   ```

   Use `recover` after a power loss or forced kill, before launching Resolve.
   A later install also offers recovery and waits for your input first. Ordinary
   copy errors or Ctrl-C restore the previous file set automatically. Old/partial
   fixes without a journal use `repair`, described below.

Replace `/opt/resolve` throughout if your installation is elsewhere. Allow several
GB of temporary space on that installation's filesystem. Redirected output has no
color codes; `NO_COLOR=1` also disables colors in a terminal. Long `.deb` build
steps show periodic updates and keep a detailed log on failure.

## Repairing an older or partial AAC patch

`aac-fix install` detects an unbound patched binary, old backups, missing/truncated
libraries and libraries whose stock AAC-disable configuration has been replaced.
It pauses and asks for the **original Linux Studio `.run` installer for that same
build**. You can also start the repair directly:

```sh
sudo ./aac-fix repair /opt/resolve
# Or provide the source up front; confirmation is still required:
sudo ./aac-fix repair /opt/resolve --installer /path/to/DaVinci_Resolve_Studio_21.2.2_Linux.run
```

A directory containing one `.run`, or an already extracted original tree with
`bin/resolve` and `libs/`, also works. Reading `.run` files needs **squashfs-tools**
(`unsquashfs`). The installer is read directly; it is never executed.

The repair verifies the same GNU build ID or, when absent, the fingerprint of
Resolve's complete `.rodata` section. A different build is rejected. It shows a
repair plan and waits for you to type **REPAIR**. Only the binary, four FFmpeg
libraries and the fix's own backups/record are replaced. Originals come from the
matching installer; the AAC fix is prepared from them and committed as one
recoverable transaction. Old unverified backups are not used as a baseline.
Projects, preferences and other installed components are outside the repair scope.

For unattended use, provide both `--installer PATH` and **`--yes`**; this explicitly
confirms repair but never bypasses build/source checks. Without an interactive
terminal or explicit confirmation, repair stops before changing installed files.
An unreadable build fingerprint or damage outside these five files still requires
a full Resolve reinstall. A build match identifies the version; it does not
authenticate the download, so use your original Blackmagic installer.

> **Almost all of this work — the reverse engineering, the binary patches, the
> tooling, and these docs — was done by Claude** (Anthropic's Claude Code). It is
> published in that spirit: the reasoning is written down at length in
> [`docs/`](docs/), including the parts that were wrong.

---

## What it does

AAC is blocked in two places, and lifting either one alone achieves nothing:

1. **`bin/resolve`** never asks for AAC. Eight [e9patch] trampolines un-gate the
   `aac ` fourcc and AAC codec-id paths for QuickTime (`.mp4`/`.mov`/`.m4a`) and
   Matroska, and route them to FFmpeg.
2. **`libs/libav*.so`** — Blackmagic's bundled FFmpeg has the AAC decoder
   compiled *out*. Four drop-in replacements with identical sonames put it back.

`aac-fix status` reports both, and warns about the half-installed case, because
"binary patched, libs not" fails silently as no audio.

**Every binary change is purely additive.** Each trampoline acts only when the
value is AAC and otherwise lets the original instruction run untouched. No
existing instruction is rewritten. AC-3, FLAC, ALAC, MP3, PCM, the `NONE` fourcc
and Blackmagic's AV3A / "Audio Vivid" demuxer all keep working, and `uninstall`
restores the original binary byte-for-byte.

Patch sites are found by **version-independent byte signatures**, not hardcoded
offsets. On a build it does not recognise, the patcher refuses cleanly and writes
nothing.

## Caveats

Please read these before installing.

- **Studio only.** Built and tested against DaVinci Resolve **Studio**. The free
  version has not been tested at all.
- **Resolve 21 only, through Studio 21.2.2.** On the supplied Linux 21.2.2
  installer, all QuickTime and Matroska signatures resolve, all eight trampolines
  are installed, the four replacement libraries load, and uninstall restores the
  original files byte-for-byte. The changed QuickTime register layout is supported.
  GUI playback on 21.2.2 still needs testing on a licensed workstation with a GPU.
  Earlier playback testing covered 21.0.4; signatures were also validated on
  21.0.0 and 21.0.3. See [the validation record](docs/compatibility.md).
  **If the patcher refuses, or something misbehaves, please [file an
  issue](../../issues)** with your exact Resolve version and the output of
  `./aac-fix status`. A refusal is a broken feature, not a broken install: it
  writes nothing.
- **Linux, x86-64 only.**
- **Works:** `.mp4`, `.mov`, `.m4a`, and `.mkv` **that contain a video track**.
  LC-AAC and HE-AAC.
- **Does not work:** raw `.aac` (ADTS), `.ts`, `.flv`, `.latm`, MXF. These use
  other decoder classes inside Resolve that have not been analysed. See
  [`docs/further-work.md`](docs/further-work.md) — the groundwork makes them much
  cheaper than the first one was.
- **Audio-only MKV is silent — and that is a pre-existing Resolve bug, not this
  patch.** An MKV with no video track plays no audio in Resolve *for any codec*:
  it reproduces with native FLAC, AC-3 and MP3 audio-only MKVs, which Resolve
  supports and which this patch does not touch. It remains true for AAC. Put a
  video track in the file, or use another container.
- **HE-AAC sample rate:** only *explicit* SBR/PS signalling is handled. Implicit
  SBR and the AOT=31 escape will report the base sample rate.
- **Close Resolve before installing or uninstalling.** The command waits for you
  to close it and acknowledge the next step.
- **No warranty.** This modifies a large proprietary binary in place. It keeps a
  verified backup and refuses to restore a corrupt one, but you should be able to
  reinstall Resolve if you need to.
- **After a Resolve upgrade:** install the fix again from the new stock binary.
  Old backups are refreshed as a complete set. Uninstall refuses to restore a
  backup if the current installation no longer matches its install record.
  For older unbound or partial fixes, `aac-fix repair` obtains clean originals
  from the matching installer without requiring a full reinstall.

## Licensing

AAC and AC-3 were removed from a shipping product for **licensing, not
technical, reasons**. This is interoperability work on a binary you have already
installed on your own machine. Whether re-enabling these codecs is appropriate
for a given use — especially for distributed output — is a licensing question,
and it is out of scope here.

The FFmpeg libraries use the maintained **6.1.7** release with the same ABI majors
as Resolve's FFmpeg 6.0 libraries, including upstream security fixes absent from
6.0.1. Original filenames are retained for Resolve's existing symlinks. The
AV3A backport preserves Blackmagic's private codec ID; see [build details](docs/ffmpeg-libs.md).
They are a plain LGPL build using FFmpeg's own native AAC
decoder: no `--enable-gpl`, no `--enable-nonfree`, no external codec libraries.

## Building a patched `.deb`

On Debian/Ubuntu/Mint you can build a patched package straight from Blackmagic's
`.run` installer, so the fix survives reinstalls:

```sh
./aac-fix build-deb DaVinci_Resolve_Studio_21.0.4_Linux.run
```

This wraps [makeresolvedeb] unmodified (downloaded pinned and SHA-256 verified).
Needs `fakeroot`, `dpkg-deb`, `curl`, and roughly 8 GB of free disk.

## Building from source

```sh
git clone https://github.com/digikwal/resolve-aacfix.git && cd resolve-aacfix
scripts/dev-setup.sh          # e9patch + trampoline, capstone/pyelftools, FFmpeg
sudo ./aac-fix install
```

The FFmpeg build targets **glibc 2.28** whatever you build it on: Resolve's own
binary references at most `GLIBC_2.27`, and Blackmagic's supported baseline for
Resolve 21 is Rocky Linux 8 (glibc 2.28). Libraries built on a current distro
reference `GLIBC_2.35` and would install fine and then fail to load on a machine
where Resolve runs perfectly well. So `build-ffmpeg.sh` runs the compile inside a
`rockylinux:8` container unless the host is already that old, then verifies the
glibc floor of what it produced and fails if it is too high — locally and in CI
alike. That needs `docker` or `podman`; see
[`docs/ffmpeg-libs.md`](docs/ffmpeg-libs.md#targeting-glibc-228).

## Automated GitHub releases

Pushes to `master` run lint, Python tests, toolchain checks and release tests.
After those pass, CI builds the bundled dependencies and runs **semantic-release**.
Conventional Commit messages determine the fix's version independently of the
Resolve version:

- `fix: ...`, `feat: ...` and `perf: ...` increase the patch version by one
  (for example, `1.2.3` → `1.2.4`).
- A breaking change marked with `!` (such as `fix!: ...`) or a
  `BREAKING CHANGE:` footer increases the minor version and resets the patch
  version (for example, `1.2.3` → `1.3.0`).
- Documentation and maintenance commits alone do not create a release.

Each release increments the version once, regardless of the number of commits;
any breaking change in that release selects the minor increment. This is the
project's custom version policy; breaking changes do not increment the major version.

Without an existing release tag, the first release is `1.0.0`. CI packages and
smoke-tests the exact archive before creating a `vX.Y.Z` tag and publishing a
GitHub Release with release notes, the Linux bundle and its SHA-256 checksum.
Pull requests run the checks without publishing. Node.js is only used for this
maintainer tooling. See [release maintenance](docs/packaging.md#automated-releases)
for the workflow and local checks.

## Documentation

| | |
|---|---|
| [`docs/reverse-engineering.md`](docs/reverse-engineering.md) | how AAC was removed and how each removal was found and undone — the QuickTime and Matroska paths in detail |
| [`docs/further-work.md`](docs/further-work.md) | how to continue: the macOS binary as an answer key, the methods that worked, the mistakes that cost days, and concrete starting points for `.aac`/`.ts` |
| [`docs/tooling.md`](docs/tooling.md) | the tracer, the coverage differ, the gdb scripts and the `.text` scanners |
| [`docs/ffmpeg-libs.md`](docs/ffmpeg-libs.md) | Blackmagic's recovered configure line, soname matching, the AV3A backport |
| [`docs/packaging.md`](docs/packaging.md) | the installer's safety properties, `build-deb`, release layout |
| [`docs/notes/`](docs/notes/) | the original unedited session notes, dead ends included |

## Credits

- [e9patch] by Gregory J. Duck et al. — the trampoline rewriter that makes a
  purely-additive patch of a 653 MB stripped non-PIE binary possible at all.
- [makeresolvedeb] by Daniel Tufvesson.
- [FFmpeg](https://ffmpeg.org).
- The AV3A demuxer backport, © 2024 Shuai Liu, via OpenHarmony's FFmpeg fork.
- Schulte, Brown & Folts, *A Broad Comparative Evaluation of x86-64 Binary
  Rewriters*, CSET 2022 ([doi](https://doi.org/10.1145/3546096.3546112)) — the
  evidence behind choosing a purely-additive trampoline approach.

Licenses and exact pinned sources: [`THIRD-PARTY.md`](THIRD-PARTY.md).
This project's own code is MIT ([`LICENSE`](LICENSE)).

Nothing here contains any part of DaVinci Resolve. It patches a copy you already
have.

[e9patch]: https://github.com/GJDuck/e9patch
[makeresolvedeb]: https://www.danieltufvesson.com/makeresolvedeb
