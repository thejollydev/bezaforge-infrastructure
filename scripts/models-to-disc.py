#!/usr/bin/env python3
"""Copy the local AI models onto Blu-ray discs, as a hard copy for use offline.

Why a script and not a role: burning is an act at the desk, one disc at a
time, with a person putting discs in. Ansible installs the tools
(roles/disc-burning); this does the burning. #2104, and the runbook is
docs/runbooks/models-to-disc.md.

The models are the ones Lemonade has downloaded on forge-station, read from
its Hugging Face store (lemonade_hub_cache). Every GGUF file of every model
goes into the set. A file over 4000 MiB is cut into numbered pieces
(<name>.part001, .part002, ...), so each file on a disc stays under the 4 GiB
that every operating system reads, and a model too big for one disc spans
several. Joining the pieces back in order (cat, or the restore scripts on the
disc) gives the original file, checked against its SHA-256.

    models-to-disc.py plan              # lay out a new set: which model on which disc
    models-to-disc.py burn 1            # burn disc 1 of that set, then check it
    models-to-disc.py verify            # check the disc in the drive
    models-to-disc.py software fetch    # download the latest llama.cpp and LM Studio
    models-to-disc.py software burn     # burn them to the software disc, then check it

`plan` saves the set's layout and `burn` burns from it, so a model Lemonade
downloads halfway through a set does not move the rest between discs. A set
whose files have changed since is refused: plan a new one.

Every disc carries README.txt (what the set is and how to restore it),
SHA256SUMS (each file on that disc), MODELS.sha256 (each whole model file of
the set, for after joining) and restore.sh / restore.ps1. xorriso records an
MD5 of the session as it burns, and `verify` reads the disc back against it.

Hashes take a few minutes for the whole store, so they are cached in
~/.cache/models-to-disc/, keyed by each file's path, size and time.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

STORE = Path("/srv/models/lemonade")
DEVICE = "/dev/sr0"
CACHE = Path.home() / ".cache" / "models-to-disc" / "hashes.json"
SOFTWARE = Path("/srv/models/software")  # roles/disc-burning: disc_burning_software_dir
SAVED = Path.home() / ".local" / "state" / "models-to-disc" / "set.json"

PIECE = 4000 * 1024 * 1024  # under ISO 9660's 4 GiB per file, so every OS reads it

# Capacity of each disc type in bytes, less 512 MiB for the file system and
# this script's own files.
RESERVE = 512 * 1024 * 1024
CAPACITIES = {
    "bd25": 25_025_314_816,  # BD-R, one layer
    "bd50": 50_050_629_632,  # BD-R DL, two layers
    "bd100": 100_103_356_416,  # BD-R XL, three layers
}


def human(n):
    return f"{n / 1e9:.1f} GB"


# ------------------------------------------------------------------ models


def find_models(store, only):
    """Each model: its name and its GGUF files, relative to its snapshot."""
    models = []
    for repo in sorted(store.glob("models--*")):
        name = repo.name.split("--", 2)[-1]
        if only and not any(o.lower() in name.lower() for o in only):
            continue
        snaps = sorted((repo / "snapshots").glob("*"))
        if not snaps:
            continue
        snap = snaps[-1]
        if any(snap.rglob("*.partial")) or any(snap.rglob("*.incomplete")):
            print(f"skipping {name}: still downloading", file=sys.stderr)
            continue
        files = sorted(p for p in snap.rglob("*.gguf") if p.is_file())
        if files:
            models.append(
                {
                    "name": name,
                    "files": [
                        {"path": str(f), "rel": f"{name}/{f.relative_to(snap)}", "size": f.stat().st_size}
                        for f in files
                    ],
                }
            )
    return models


def units_of(model):
    """What goes on disc: whole files up to PIECE, and numbered pieces of the rest."""
    units = []
    for f in model["files"]:
        if f["size"] <= PIECE:
            units.append({"src": f["path"], "dest": f["rel"], "offset": 0, "size": f["size"]})
            continue
        count = -(-f["size"] // PIECE)
        for i in range(count):
            offset = i * PIECE
            units.append(
                {
                    "src": f["path"],
                    "dest": f"{f['rel']}.part{i + 1:03d}",
                    "offset": offset,
                    "size": min(PIECE, f["size"] - offset),
                }
            )
    return units


def plan(models, capacity):
    """Largest model first, each whole on the first disc it fits; one that fits
    nowhere starts on the disc with the most room and spills onto new discs."""
    usable = capacity - RESERVE
    discs = []
    for model in sorted(models, key=lambda m: -sum(f["size"] for f in m["files"])):
        units = units_of(model)
        total = sum(u["size"] for u in units)
        fit = next((d for d in discs if usable - d["used"] >= total), None)
        if fit is None and total <= usable:
            fit = {"units": [], "used": 0}
            discs.append(fit)
        if fit is not None:
            fit["units"] += [dict(u, model=model["name"]) for u in units]
            fit["used"] += total
            continue
        disc = max(discs, key=lambda d: usable - d["used"], default=None)
        for u in units:
            if disc is None or usable - disc["used"] < u["size"]:
                disc = {"units": [], "used": 0}
                discs.append(disc)
            disc["units"].append(dict(u, model=model["name"]))
            disc["used"] += u["size"]
    return discs


def set_id(models):
    """Names the set by date and contents, so its discs can be matched."""
    digest = hashlib.sha256(
        json.dumps([(f["rel"], f["size"]) for m in models for f in m["files"]]).encode()
    ).hexdigest()[:6]
    return f"{datetime.date.today():%Y%m%d}-{digest}"


# ------------------------------------------------------------------ hashes


def hashes(models):
    """SHA-256 of each whole file and of each PIECE-sized piece of it, cached."""
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    out = {}
    for f in (f for m in models for f in m["files"]):
        st = os.stat(f["path"])
        key = f"{f['path']}:{st.st_size}:{st.st_mtime_ns}:{PIECE}"
        if key not in cache:
            print(f"hashing {f['rel']} ({human(st.st_size)})", file=sys.stderr)
            whole, pieces, piece, left = hashlib.sha256(), [], hashlib.sha256(), PIECE
            with open(f["path"], "rb") as fh:
                while chunk := fh.read(min(16 * 1024 * 1024, left)):
                    whole.update(chunk)
                    piece.update(chunk)
                    left -= len(chunk)
                    if left == 0:
                        pieces.append(piece.hexdigest())
                        piece, left = hashlib.sha256(), PIECE
            if left != PIECE:
                pieces.append(piece.hexdigest())
            cache[key] = {"whole": whole.hexdigest(), "pieces": pieces}
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(cache))
        out[f["path"]] = cache[key]
    return out


# ------------------------------------------------------------------ disc files

RESTORE_SH = r"""#!/bin/sh
# Joins the pieces of every split model file and checks each model against
# MODELS.sha256. Run it in the folder the discs' models/ folders were copied
# into:   sh restore.sh /path/to/models
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "${1:-.}"
find . -name '*.part001' | while read -r first; do
  base=${first%.part001}
  echo "joining $base"
  cat "$base".part[0-9][0-9][0-9] > "$base"
  rm "$base".part[0-9][0-9][0-9]
done
sums="$here/MODELS.sha256"
[ -f "$sums" ] || sums=MODELS.sha256
# Only the models copied here are checked.
if command -v sha256sum >/dev/null; then sha256sum -c --ignore-missing "$sums"
else shasum -a 256 -c --ignore-missing "$sums"; fi
"""

RESTORE_PS1 = r"""# Joins the pieces of every split model file and checks each model against
# MODELS.sha256, for Windows. Run it in the folder the discs' models\ folders
# were copied into:
#   powershell -ExecutionPolicy Bypass -File restore.ps1 C:\path\to\models
param([string]$Dir = ".")
$ErrorActionPreference = "Stop"
$sums = Join-Path $PSScriptRoot "MODELS.sha256"
Set-Location -LiteralPath $Dir
if (-not (Test-Path -LiteralPath $sums)) { $sums = "MODELS.sha256" }
Get-ChildItem -Recurse -Filter *.part001 | ForEach-Object {
  $base = $_.FullName -replace '\.part001$', ''
  Write-Host "joining $base"
  $out = [IO.File]::Create($base)
  Get-ChildItem -LiteralPath $_.DirectoryName -Filter ((Split-Path $base -Leaf) + ".part*") |
    Sort-Object Name | ForEach-Object {
      $in = [IO.File]::OpenRead($_.FullName); $in.CopyTo($out); $in.Close()
      Remove-Item -LiteralPath $_.FullName
    }
  $out.Close()
}
# Only the models copied here are checked.
$checked = 0; $bad = 0
Get-Content -LiteralPath $sums | ForEach-Object {
  if ($_ -match '^([0-9a-fA-F]{64})  (.+)$') {
    $want = $Matches[1]; $file = $Matches[2]
    if (Test-Path -LiteralPath $file) {
      Write-Host -NoNewline "checking ${file}: "
      $got = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
      $checked++
      if ($got -ieq $want) { Write-Host "OK" } else { Write-Host "FAILED"; $bad++ }
    }
  }
}
if ($checked -eq 0) { Write-Host "none of the models in MODELS.sha256 is in this folder"; exit 1 }
if ($bad -gt 0) { Write-Host "$bad model file(s) did NOT match: copy them off the discs again"; exit 1 }
Write-Host "every model here matches"
"""


def readme(sid, n, discs, models, hs):
    where = {}
    for i, d in enumerate(discs, 1):
        for u in d["units"]:
            where.setdefault(u["model"], set()).add(i)
    lines = [
        f"Local AI models, set {sid}, disc {n} of {len(discs)}",
        "",
        "Open-weight language models in GGUF format, the format llama.cpp,",
        "Lemonade, Ollama, LM Studio and most local tools read. The software",
        "to run them is on the separate software disc.",
        "",
        "The set:",
    ]
    for m in sorted(models, key=lambda m: m["name"]):
        size = sum(f["size"] for f in m["files"])
        discs_of = ", ".join(str(i) for i in sorted(where[m["name"]]))
        lines.append(f"  {m['name']:<40} {human(size):>9}   disc {discs_of}")
    lines += [
        "",
        "On this disc:",
        *sorted({f"  {u['model']}" for u in discs[n - 1]["units"]}),
        "",
        "To restore a model:",
        "  1. Copy the models/ folder of every disc that holds it into one",
        "     folder on the computer, merging the folders.",
        "  2. A file over 4000 MiB was cut into pieces, <name>.part001,",
        "     .part002 and so on. Join them in order:",
        "       Linux or macOS:  sh restore.sh <that folder>",
        "       Windows:         powershell -ExecutionPolicy Bypass -File restore.ps1 <that folder>",
        "     or by hand:  cat <name>.part??? > <name>   (Windows: copy /b <name>.part001+<name>.part002 <name>)",
        "  3. Both scripts check every joined file against MODELS.sha256.",
        "  4. Run it: llama-server -m <file>.gguf, and open http://127.0.0.1:8080.",
        "     A model in several files (-00001-of-00002.gguf) is opened by its",
        "     first file. A vision model's image reader is mmproj-*.gguf:",
        "     add --mmproj <that file>.",
        "",
        f"Written {datetime.date.today():%Y-%m-%d} by models-to-disc.py (bezaforge-infrastructure).",
    ]
    return "\n".join(lines) + "\n"


def disc_files(tmp, sid, n, discs, models, hs):
    disc = discs[n - 1]
    (tmp / "README.txt").write_text(readme(sid, n, discs, models, hs))
    sums = []
    for u in disc["units"]:
        digest = hs[u["src"]]["pieces"][u["offset"] // PIECE]
        sums.append(f"{digest}  models/{u['dest']}")
    (tmp / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    whole = [f"{hs[f['path']]['whole']}  {f['rel']}" for m in models for f in m["files"]]
    (tmp / "MODELS.sha256").write_text("\n".join(whole) + "\n")
    (tmp / "restore.sh").write_text(RESTORE_SH)
    (tmp / "restore.ps1").write_text(RESTORE_PS1)


# ------------------------------------------------------------------ software

LLAMA = "ggml-org/llama.cpp"
LMSTUDIO = ["linux/x64", "win32/x64", "darwin/arm64"]


def llama_wanted(name, build):
    """The x64 builds for Linux and Windows, CPU, Vulkan, ROCm and every CUDA
    line with its runtime, and the Apple Silicon build."""
    pre = f"llama-{build}-bin-"
    if name == f"{pre}macos-arm64.tar.gz":
        return True
    for os_, ext in (("ubuntu", ".tar.gz"), ("win", ".zip")):
        if not name.endswith(ext) or "arm64" in name:
            continue
        if name in (f"{pre}ubuntu-x64.tar.gz", f"{pre}ubuntu-vulkan-x64.tar.gz",
                    f"{pre}win-cpu-x64.zip", f"{pre}win-vulkan-x64.zip"):
            return True
        for kind in ("rocm-", "cuda-"):
            if name.startswith(f"{pre}{os_}-{kind}") and name.endswith(f"-x64{ext}"):
                return True
        if name.startswith("cudart-llama-") and f"-{os_}-cuda-" in name and name.endswith(f"-x64{ext}"):
            return True
    return False


def github(path):
    req = urllib.request.Request(f"https://api.github.com/{path}", headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def download(url, dest, size=None, sha256=None):
    if dest.exists() and (size is None or dest.stat().st_size == size):
        print(f"have {dest.name}")
        return
    print(f"downloading {dest.name}" + (f" ({size / 1e6:.0f} MB)" if size else ""))
    h = hashlib.sha256()
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "models-to-disc"})
    with urllib.request.urlopen(req) as r, open(part, "wb") as out:
        while chunk := r.read(4 * 1024 * 1024):
            out.write(chunk)
            h.update(chunk)
    if sha256 and h.hexdigest() != sha256:
        part.unlink()
        sys.exit(f"{dest.name} does not match the SHA-256 its publisher gives: not kept")
    part.rename(dest)


def software_fetch(args):
    """The newest stable llama.cpp release and the newest LM Studio, each in
    a folder named for its version under SOFTWARE; a version already there is
    kept as it is."""
    stable = github(f"repos/{LLAMA}/releases/latest")
    tag_url = next(a["browser_download_url"] for a in stable["assets"] if a["name"] == "nightly-tag.txt")
    with urllib.request.urlopen(tag_url) as r:
        build = r.read().decode().strip()
    llama_dir = args.software / f"llama.cpp-{stable['tag_name']}-{build}"
    llama_dir.mkdir(parents=True, exist_ok=True)
    release = github(f"repos/{LLAMA}/releases/tags/{build}")
    for a in sorted(release["assets"], key=lambda a: a["name"]):
        if llama_wanted(a["name"], build):
            digest = (a.get("digest") or "").removeprefix("sha256:") or None
            download(a["browser_download_url"], llama_dir / a["name"], a["size"], digest)
    download(f"https://github.com/{LLAMA}/archive/refs/tags/{build}.tar.gz", llama_dir / f"llama.cpp-{build}-source.tar.gz")

    for platform in LMSTUDIO:
        req = urllib.request.Request(f"https://lmstudio.ai/download/latest/{platform}", method="HEAD",
                                     headers={"User-Agent": "models-to-disc"})
        with urllib.request.urlopen(req) as r:
            url, size = r.url, int(r.headers.get("Content-Length") or 0) or None
        version = url.rstrip("/").split("/")[-2]
        lm_dir = args.software / f"lm-studio-{version}"
        lm_dir.mkdir(parents=True, exist_ok=True)
        download(url, lm_dir / url.rsplit("/", 1)[-1], size)
    print(f"done: {args.software}")


def software_latest(software):
    """The newest folder of each program."""
    picked = []
    for prefix in ("llama.cpp-", "lm-studio-"):
        dirs = sorted((d for d in software.glob(f"{prefix}*") if d.is_dir()), key=lambda d: d.stat().st_mtime)
        if not dirs:
            sys.exit(f"no {prefix.rstrip('-')} in {software}: run `models-to-disc.py software fetch`")
        picked.append(dirs[-1])
    return picked


SOFTWARE_README = """Software to run the local AI models, burned {date}

The models are on the model discs, as GGUF files. Either program below runs
them. Nothing here needs the internet.

{llama}/ : llama.cpp, the engine most local AI tools are built on. Unpack
the build for the computer and run, from that folder:
    llama-server -m <model>.gguf          (Windows: llama-server.exe)
then open http://127.0.0.1:8080 in a browser for a chat page.
Which build:
    ubuntu-x64 / win-cpu-x64       any x64 computer, on the processor alone
    ubuntu-vulkan / win-vulkan     most graphics cards, AMD, Intel or NVIDIA
    ubuntu-rocm / win-rocm         AMD cards, usually faster than Vulkan
    ubuntu-cuda / win-cuda         NVIDIA cards, unpacked together with the
                                   cudart- file of the same CUDA version; the
                                   older CUDA line is for older cards and drivers
    macos-arm64                    Apple Silicon Macs
The -source.tar.gz is the code, for a computer none of the builds fits.
A model in several files is opened by its first (-00001-of-) file; a vision
model also takes --mmproj <its mmproj-*.gguf>.

{lmstudio}/ : LM Studio, a desktop app for chatting with the models.
Install it (Linux: make the .AppImage executable and run it), then add the
model files by its "import" or by placing them in its models folder. Its
documentation says it runs offline once it has models; whether its first
launch needs to download its engine was not checked.

SHA256SUMS lists every file, to check one copied off this disc.
"""


def software_burn(args):
    llama_dir, lm_dir = software_latest(args.software)
    status = media_status(args.device)
    if not status.startswith("is blank"):
        sys.exit(f"the disc in {args.device} {status}: put in a blank disc")
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        sums = []
        for d in (llama_dir, lm_dir):
            for f in sorted(d.iterdir()):
                if f.name.endswith(".part"):
                    sys.exit(f"{f} is an unfinished download: run `software fetch` again")
                h = hashlib.sha256()
                with open(f, "rb") as fh:
                    while chunk := fh.read(16 * 1024 * 1024):
                        h.update(chunk)
                sums.append(f"{h.hexdigest()}  {d.name}/{f.name}")
        (tmp / "SHA256SUMS").write_text("\n".join(sums) + "\n")
        (tmp / "README.txt").write_text(SOFTWARE_README.format(
            date=f"{datetime.date.today():%Y-%m-%d}", llama=llama_dir.name, lmstudio=lm_dir.name))
        argv = [
            xorriso(), "-outdev", args.device,
            "-volid", f"AI_SOFTWARE_{datetime.date.today():%Y%m%d}",
            "-joliet", "on", "-compliance", "joliet_long_names",
            "-md5", "on", "-close", "on", "-speed", "4x",
            "-map", str(tmp / "README.txt"), "/README.txt",
            "-map", str(tmp / "SHA256SUMS"), "/SHA256SUMS",
            "-map", str(llama_dir), f"/{llama_dir.name}",
            "-map", str(lm_dir), f"/{lm_dir.name}",
            "-commit",
        ]
        print(f"burning the software disc: {llama_dir.name}, {lm_dir.name}")
        subprocess.run(argv, check=True)
    cmd_verify(args)


def cmd_software(args):
    {"fetch": software_fetch, "burn": software_burn}[args.action](args)


# ------------------------------------------------------------------ commands


def xorriso():
    path = shutil.which("xorriso")
    if not path:
        sys.exit("xorriso is not installed: apply roles/disc-burning (--tags disc-burning)")
    return path


def media_status(device):
    r = subprocess.run([xorriso(), "-outdev", device], capture_output=True, text=True)
    for line in (r.stdout + r.stderr).splitlines():
        if line.startswith("Media status"):
            return line.split(":", 1)[1].strip()
    sys.exit(f"cannot read the disc in {device}:\n{r.stderr.strip()}")


def cmd_plan(args):
    models = find_models(args.store, args.models)
    discs = plan(models, CAPACITIES[args.disc])
    sid = set_id(models)
    for m in models:
        for f in m["files"]:
            f["mtime_ns"] = os.stat(f["path"]).st_mtime_ns
    SAVED.parent.mkdir(parents=True, exist_ok=True)
    SAVED.write_text(json.dumps({"id": sid, "disc": args.disc, "models": models, "discs": discs}))
    print(f"set {sid}: {len(models)} models on {len(discs)} {args.disc} discs, saved to {SAVED}\n")
    for i, d in enumerate(discs, 1):
        print(f"disc {i}  {human(d['used'])} of {human(CAPACITIES[args.disc] - RESERVE)}")
        per = {}
        for u in d["units"]:
            per[u["model"]] = per.get(u["model"], 0) + u["size"]
        for name, size in per.items():
            print(f"  {name:<40} {human(size):>9}")
    return models, discs


def load_set():
    if not SAVED.exists():
        sys.exit("no set planned yet: run `models-to-disc.py plan` first")
    saved = json.loads(SAVED.read_text())
    for f in (f for m in saved["models"] for f in m["files"]):
        try:
            st = os.stat(f["path"])
        except FileNotFoundError:
            sys.exit(f"{f['rel']} is gone since the set was planned: plan a new set")
        if (st.st_size, st.st_mtime_ns) != (f["size"], f["mtime_ns"]):
            sys.exit(f"{f['rel']} changed since the set was planned: plan a new set")
    return saved["id"], saved["models"], saved["discs"]


def cmd_burn(args):
    sid, models, discs = load_set()
    if not 1 <= args.number <= len(discs):
        sys.exit(f"the set has discs 1 to {len(discs)}")
    status = media_status(args.device)
    if not status.startswith("is blank"):
        sys.exit(f"the disc in {args.device} {status}: put in a blank disc")
    hs = hashes(models)
    disc = discs[args.number - 1]
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        disc_files(tmp, sid, args.number, discs, models, hs)
        argv = [
            xorriso(), "-outdev", args.device,
            "-volid", f"MODELS_{sid.replace('-', '_')}_{args.number}"[:32],
            "-joliet", "on", "-compliance", "joliet_long_names",
            "-md5", "on", "-close", "on", "-speed", "4x",
        ]
        for name in ("README.txt", "SHA256SUMS", "MODELS.sha256", "restore.sh", "restore.ps1"):
            argv += ["-map", str(tmp / name), f"/{name}"]
        for u in disc["units"]:
            argv += ["-cut_out", u["src"], str(u["offset"]), str(u["size"]), f"/models/{u['dest']}"]
        argv += ["-commit"]
        print(f"burning disc {args.number} of {len(discs)}, set {sid}, {human(disc['used'])}")
        subprocess.run(argv, check=True)
    cmd_verify(args)


N = r"[\d.]+[kmgt]?"


def count(text):
    """A block count as xorriso prints it, "9876543" or shortened "10.2m"."""
    scale = {"k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4}.get(text[-1].lower(), 1)
    return int(float(text.rstrip("kmgtKMGT")) * scale)


def cmd_verify(args):
    print(f"reading the whole disc in {args.device} back against the MD5 recorded when it was burned")
    # -check_media reads every block and compares it with the session MD5 tag
    # the burn wrote (-md5 on), and unlike -check_md5_r it reports progress.
    # -md5 on goes before -indev, or the tags are not looked for. A missing
    # session tag counts as a failure: then nothing was compared.
    p = subprocess.Popen(
        [xorriso(), "-return_with", "FAILURE", "32", "-md5", "on", "-read_speed", "max",
         "-indev", args.device,
         "-check_media", "event=FAILURE", "chunk_size=64s", "async_chunks=16", "--"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    out, total, last = [], 0, -1
    for line in p.stdout:
        out.append(line)
        if m := re.search(r"Media summary: .*?(\d+) data blocks", line):
            total = int(m.group(1))
        elif m := re.search(rf"({N})(?: of ({N}))? blocks read in ([\d.]+) *(\w*)", line):
            # xorriso's wording varies: "N of M blocks read in S s , X.Xx" on a
            # drive, "N blocks read in S seconds" on an image, and past ten
            # million blocks N and M are shortened, as in "10.2m". Anything
            # not understood is shown as xorriso wrote it.
            done, secs = count(m.group(1)), float(m.group(3))
            total = count(m.group(2)) if m.group(2) else total
            unit = m.group(4).lower()
            secs *= 3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1
            pct = 100 * done / total if total else 0
            if int(pct) != last or done >= total:
                last = int(pct)
                left = max(0, (total - done) * secs / done / 60) if done and total else 0
                print(f"  {pct:5.1f}%  {done * 2048 / 1e9:5.1f} GB read, "
                      f"{done * 2048 / secs / 1e6 if secs else 0:4.1f} MB/s, about {left:.0f} min left")
        elif "blocks read" in line or "read in" in line:
            print("  " + line.strip())
        elif "MD5" in line or "md5_" in line or "FAILURE" in line:
            print(line.rstrip())
    p.wait()
    out = "".join(out)
    bad = (p.returncode or "md5_mismatch" in out or "NON-MATCHING" in out
           or "Found matching MD5 session tag" not in out
           or re.search(r"Media region :.*, [-] ", out))
    if bad:
        sys.exit("the disc did NOT check out: burn this disc again")
    print("the disc checks out")
    if not args.no_eject:
        subprocess.run([xorriso(), "-outdev", args.device, "-eject", "all"], capture_output=True)


def main():
    sys.stdout.reconfigure(line_buffering=True)  # progress shows as it happens, piped or not
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", type=Path, default=STORE, help=f"Lemonade's model store (default {STORE})")
    ap.add_argument("--disc", choices=CAPACITIES, default="bd50", help="disc type, for plan (default bd50, BD-R DL)")
    ap.add_argument("--device", default=DEVICE, help=f"the drive (default {DEVICE})")
    ap.add_argument("--models", nargs="+", help="for plan: only models whose names contain one of these")
    ap.add_argument("--no-eject", action="store_true", help="leave the disc in the drive afterwards")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="show which models go on which disc").set_defaults(func=cmd_plan)
    b = sub.add_parser("burn", help="burn one disc of the set, then check it")
    b.add_argument("number", type=int)
    b.set_defaults(func=cmd_burn)
    sub.add_parser("verify", help="check the disc in the drive").set_defaults(func=cmd_verify)
    sw = sub.add_parser("software", help="fetch llama.cpp and LM Studio, or burn them to the software disc")
    sw.add_argument("action", choices=["fetch", "burn"])
    sw.add_argument("--software", type=Path, default=SOFTWARE, help=f"where they are kept (default {SOFTWARE})")
    sw.set_defaults(func=cmd_software)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
