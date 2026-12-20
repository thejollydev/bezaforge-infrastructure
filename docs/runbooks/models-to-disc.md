# Local AI models to Blu-ray

The models Lemonade keeps on forge-station are copied to Blu-ray, as a hard
copy for use without the internet (#2104). A set is replaced when better
models come out, so the discs are ordinary BD-R, not archival M-DISC.

- **The drive**: a USB Blu-ray writer, a Panasonic UJ-272 in a generic case
  (CB31005), plugged into forge-station when a set is burned. It writes BD-R,
  dual-layer included. `roles/disc-burning` installs xorriso and puts the
  workstation user in the `optical` group, which takes effect at the next
  login.
- **The discs**: BD-R DL, 50 GB (46.6 GB usable), by default. `--disc bd25`
  or `--disc bd100` plan for the others.
- **The models**: every GGUF file in Lemonade's store, `/srv/models/lemonade`,
  the ones `lemonade_models` downloads (`roles/lemonade`). A file over
  4000 MiB is cut into numbered pieces, and a model larger than a disc spans
  two.

## Burn a set

From the repository root on forge-station:

```bash
scripts/models-to-disc.py plan
```

It prints which model goes on which disc and saves the layout. Label each disc
with the set's id and its number as it is burned. Then, one blank disc at a
time:

```bash
scripts/models-to-disc.py burn 1
```

The first run hashes every model file, a few minutes for the whole store, and
caches the result. On a blank disc the drive spends a minute or two preparing
it before writing starts, and the progress line sits at a few hundred blocks
and 0.0x meanwhile: that is normal. The 6x BD-R DL discs in use are Ritek DR3 underneath (`Media product:` in
`xorriso -outdev /dev/sr0 -toc`), and for those the UJ-272 offers 2x and 4x
(`-list_speeds`), not the 6x on its box. Discs 1 to 3 of the first set wrote
at 2.1x, about 9.5 MB/s, about 80 minutes each, whether the script asked for
nothing or for `max`; it now asks for 4x by name. The drive's USB bridge is
USB 2.0 whatever port it is in, but that carries more than 4x needs. After
writing, the whole disc is read back against the MD5 xorriso recorded for
the session as it burned, with a progress line, and ejected. Disc 3's check
took about 35 minutes, reading at up to 6x. A disc that does not check out says
so: burn that number again on a new disc.

A burn can fail at the very end, on "Closing track/session", with a SCSI
drive error, after every block is written. The software disc of the first
set did (sense 4/09/90) and was closed and whole all the same. Before
burning again, look and check: `xorriso -indev /dev/sr0 -toc` shows whether
the disc is closed, and `scripts/models-to-disc.py verify` checks it as the
burn would have.

The drive came with a separate USB-C to USB-A power cable, and the maker
recommends using it alongside the data cable. Disc 1 was burned without it.

A disc already in the drive can be checked at any time:

```bash
scripts/models-to-disc.py verify
```

## The software disc

One disc holds what runs the models on another computer: llama.cpp's newest
stable release, its x64 builds for Linux and Windows (CPU, Vulkan, ROCm and
both CUDA lines with their runtimes), the Apple Silicon build and the source,
and LM Studio's installers for Linux, Windows and Apple Silicon. About 6.5 GB.
They are kept in `/srv/models/software`, one folder per version
(`roles/disc-burning`, `disc_burning_software_dir`).

```bash
scripts/models-to-disc.py software fetch
```

```bash
scripts/models-to-disc.py software burn
```

`fetch` downloads the newest of each that is not already there, checking
llama.cpp's files against the SHA-256 GitHub publishes for them. `burn` writes
the newest folder of each, with a README saying which build is for which
computer, and checks the disc as a model disc is checked. Older versions can be
deleted from the folder once a newer disc is burned.

LM Studio's documentation says it runs offline once it has models, but not
whether its first launch downloads its engine. llama.cpp on the same disc
needs nothing.

## Restore

Each disc's `README.txt` says what is in the set, which discs hold each model,
and how to restore it, on Linux, macOS or Windows: copy the `models/` folder of
every disc that holds the model into one folder, run `restore.sh` (or
`restore.ps1`) on that folder to join the pieces, and it checks each file
against `MODELS.sha256`. The software to run them is on the separate software
disc.
