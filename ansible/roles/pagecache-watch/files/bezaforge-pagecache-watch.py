#!/usr/bin/env python3
"""bezaforge-pagecache-watch: catch page-cache corruption when it happens.

Managed by Ansible, roles/pagecache-watch (#1973). Do not edit on the host.

WHY
---
forge-ops has served corrupted file contents three times (Gitea 2026-10-14,
ClickHouse 2026-11-07, OpenProject 2026-11-17, #1849). Each time the copy in
the page cache was wrong while the copy on disk was right, and the damage had
one fingerprint: bit 0x02 of byte 0 of 32-bit words, clustered within cache
lines. Each was found only when an application broke. This watches for it
directly, so the next event is caught when it happens, and recorded with the
conditions around it.

HOW
---
It keeps a list of large files that never change (container image layers and
system files) and, for each, a SHA-256 taken by reading straight from disk with
O_DIRECT. Every run it hashes each file through the normal, cached read path,
which is where the corruption appeared. A file whose size, mtime or inode
changed is re-baselined, not reported.

On a mismatch it reads the file again, cached and from disk, and classifies:
  cache    the disk copy matches the baseline and the cached copy does not:
           the fault this exists for. The file's cached pages are then dropped
           (POSIX_FADV_DONTNEED), so applications re-read good data from disk.
  disk     the disk copy itself no longer matches: a different problem.
  transient the second cached read matched: a fault seen once.
Each event is written as JSON under the state directory, with every differing
byte (offset, expected, found, XOR), the offset pattern, temperatures, load and
the kernel, and logged to the journal at error priority. Metrics go to the
node_exporter textfile collector for Grafana's alerts.

Standard library only.
"""

import fnmatch
import glob
import hashlib
import json
import mmap
import os
import socket
import sys
import time

CHUNK = 4 * 1024 * 1024
ALIGN = 4096


def log(level, msg):
    # systemd reads the <N> prefix as the priority: 3 = error, 4 = warning, 6 = info.
    print(f"<{level}>{msg}", file=sys.stderr if level <= 4 else sys.stdout, flush=True)


def load_config(path):
    with open(path) as f:
        cfg = json.load(f)
    cfg.setdefault("roots", [])
    cfg.setdefault("exclude", [])
    cfg.setdefault("budget_bytes", 4 * 1024**3)
    cfg.setdefault("min_file_bytes", 1024**2)
    cfg.setdefault("rescan_seconds", 86400)
    cfg.setdefault("max_diffs_recorded", 4096)
    return cfg


def test_flip(path, pos, b):
    """Test hook only: PAGECACHE_WATCH_TEST_FLIP=path:offset flips bit 0x02 there in cached reads."""
    flip = os.environ.get("PAGECACHE_WATCH_TEST_FLIP")
    if not flip:
        return b
    fpath, foff = flip.rsplit(":", 1)
    foff = int(foff)
    if fpath == path and pos <= foff < pos + len(b):
        b = bytearray(b)
        b[foff - pos] ^= 0x02
        b = bytes(b)
    return b


def hash_buffered(path):
    h = hashlib.sha256()
    with open(path, "rb", buffering=0) as f:
        pos = 0
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(test_flip(path, pos, b))
            pos += len(b)
    return h.hexdigest()


def read_direct(path):
    """Yield the file's bytes read with O_DIRECT, bypassing the page cache."""
    fd = os.open(path, os.O_RDONLY | os.O_DIRECT)
    buf = mmap.mmap(-1, CHUNK)  # page-aligned, as O_DIRECT requires
    try:
        while True:
            n = os.readv(fd, [buf])
            if n <= 0:
                break
            yield bytes(buf[:n])
            if n < CHUNK:
                break
    finally:
        buf.close()
        os.close(fd)


def hash_direct(path):
    h = hashlib.sha256()
    for b in read_direct(path):
        h.update(b)
    return h.hexdigest()


def identity(st):
    return [st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev]


def scan(cfg):
    """Choose the watched files: the largest regular files under the roots."""
    found = []
    seen = set()
    per_root = {}
    for pattern in cfg["roots"]:
        matched = sorted(glob.glob(pattern))
        per_root[pattern] = 0
        for root in matched:
            for dirpath, dirnames, filenames in os.walk(root):
                for name in filenames:
                    p = os.path.join(dirpath, name)
                    if any(fnmatch.fnmatch(p, ex) for ex in cfg["exclude"]):
                        continue
                    try:
                        st = os.lstat(p)
                    except OSError:
                        continue
                    if not (st.st_mode & 0o170000 == 0o100000):
                        continue
                    if st.st_size < cfg["min_file_bytes"]:
                        continue
                    key = (st.st_dev, st.st_ino)
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append((st.st_size, p))
                    per_root[pattern] += 1
    found.sort(key=lambda t: (-t[0], t[1]))
    chosen, total = [], 0
    for size, p in found:
        if total + size > cfg["budget_bytes"]:
            continue
        chosen.append(p)
        total += size
    return sorted(chosen), per_root


def snapshot_conditions():
    cond = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "host": socket.gethostname()}
    try:
        cond["kernel"] = os.uname().release
        with open("/proc/loadavg") as f:
            cond["loadavg"] = f.read().split()[:3]
        with open("/proc/uptime") as f:
            cond["uptime_s"] = float(f.read().split()[0])
        with open("/proc/meminfo") as f:
            mi = dict(line.split(":", 1) for line in f)
        cond["mem_available_kb"] = int(mi["MemAvailable"].split()[0])
        cond["cached_kb"] = int(mi["Cached"].split()[0])
    except (OSError, KeyError, ValueError):
        pass
    temps = {}
    for d in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(os.path.join(d, "name")) as f:
                name = f.read().strip()
        except OSError:
            continue
        for t in glob.glob(os.path.join(d, "temp*_input")):
            label = os.path.basename(t)[: -len("_input")]
            try:
                lf = t[: -len("_input")] + "_label"
                if os.path.exists(lf):
                    with open(lf) as f:
                        label = f.read().strip()
                with open(t) as f:
                    temps[f"{name}/{label}"] = int(f.read()) / 1000
            except (OSError, ValueError):
                continue
    cond["temps_c"] = temps
    return cond


def compare(path, limit):
    """Read the file cached and from disk side by side, and record every difference."""
    hc, hd = hashlib.sha256(), hashlib.sha256()
    diffs, count, pos = [], 0, 0
    with open(path, "rb", buffering=0) as f:
        for d in read_direct(path):
            c = test_flip(path, pos, f.read(len(d)))
            hc.update(c)
            hd.update(d)
            if c != d:
                for i in range(min(len(c), len(d))):
                    if c[i] != d[i]:
                        count += 1
                        if len(diffs) < limit:
                            diffs.append({"offset": pos + i, "expected": d[i], "found": c[i],
                                          "xor": d[i] ^ c[i]})
            pos += len(d)
        rest = f.read()
        hc.update(rest)
    summary = {"differing_bytes": count, "offset_mod_4": {}, "xor_values": {},
               "cache_lines_64b": len({x["offset"] // 64 for x in diffs}),
               "pages_4k": len({x["offset"] // 4096 for x in diffs})}
    for x in diffs:
        k = str(x["offset"] % 4)
        summary["offset_mod_4"][k] = summary["offset_mod_4"].get(k, 0) + 1
        v = f"0x{x['xor']:02x}"
        summary["xor_values"][v] = summary["xor_values"].get(v, 0) + 1
    return hc.hexdigest(), hd.hexdigest(), summary, diffs


def drop_cache(path):
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def investigate(path, entry, cfg, state_dir):
    """A cached hash differed from the baseline. Find out what kind of fault it is."""
    cached_sha, direct_sha, summary, diffs = compare(path, cfg["max_diffs_recorded"])
    cached_ok = cached_sha == entry["sha256"]
    direct_ok = direct_sha == entry["sha256"]
    if direct_ok and not cached_ok:
        kind = "cache"
    elif not direct_ok:
        kind = "disk"
    else:
        kind = "transient"
    event = {"kind": kind, "path": path, "baseline_sha256": entry["sha256"],
             "baseline_taken": entry["taken"], "conditions": snapshot_conditions()}
    if kind == "cache":
        event["summary"], event["diffs"] = summary, diffs
        event["cache_dropped"] = drop_cache(path)
    elif kind == "disk":
        event["note"] = "The disk copy no longer matches the O_DIRECT baseline."
    os.makedirs(os.path.join(state_dir, "events"), exist_ok=True)
    name = time.strftime("%Y%m%dT%H%M%S") + f"-{kind}.json"
    with open(os.path.join(state_dir, "events", name), "w") as f:
        json.dump(event, f, indent=1)
    msg = f"PAGE CACHE MISMATCH kind={kind} file={path}"
    if "summary" in event:
        s = event["summary"]
        msg += (f" bytes={s['differing_bytes']} offset_mod_4={s['offset_mod_4']}"
                f" xor={s['xor_values']} cache_dropped={event['cache_dropped']}")
    msg += f" event={name}"
    log(3, msg)
    return kind


def write_metrics(path, m):
    if not path:
        return
    lines = [
        "# HELP bezaforge_pagecache_watch_last_run_timestamp_seconds When the page-cache watch last finished a run.",
        "# TYPE bezaforge_pagecache_watch_last_run_timestamp_seconds gauge",
        f"bezaforge_pagecache_watch_last_run_timestamp_seconds {m['last_run']}",
        "# HELP bezaforge_pagecache_watch_files Files hashed in the last run.",
        "# TYPE bezaforge_pagecache_watch_files gauge",
        f"bezaforge_pagecache_watch_files {m['files']}",
        "# HELP bezaforge_pagecache_watch_bytes Bytes hashed through the page cache in the last run.",
        "# TYPE bezaforge_pagecache_watch_bytes gauge",
        f"bezaforge_pagecache_watch_bytes {m['bytes']}",
        "# HELP bezaforge_pagecache_watch_duration_seconds How long the last run took.",
        "# TYPE bezaforge_pagecache_watch_duration_seconds gauge",
        f"bezaforge_pagecache_watch_duration_seconds {m['duration']:.1f}",
        "# HELP bezaforge_pagecache_watch_mismatches_total Mismatches found since the watch was installed, by kind.",
        "# TYPE bezaforge_pagecache_watch_mismatches_total counter",
    ]
    for kind in ("cache", "disk", "transient"):
        lines.append(f'bezaforge_pagecache_watch_mismatches_total{{kind="{kind}"}} {m["counts"].get(kind, 0)}')
    lines += [
        "# HELP bezaforge_pagecache_watch_last_mismatch_timestamp_seconds When the last mismatch was found; 0 if never.",
        "# TYPE bezaforge_pagecache_watch_last_mismatch_timestamp_seconds gauge",
        f"bezaforge_pagecache_watch_last_mismatch_timestamp_seconds {m['last_mismatch']}",
    ]
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def main():
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else "/etc/bezaforge/pagecache-watch.json")
    state_dir = cfg["state_dir"]
    os.makedirs(state_dir, exist_ok=True)
    state_path = os.path.join(state_dir, "state.json")
    try:
        with open(state_path) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    state.setdefault("files", {})
    state.setdefault("counts", {})
    state.setdefault("last_mismatch", 0)
    state.setdefault("scanned", 0)

    start = time.time()
    # A changed root, exclude, budget or size floor means a different file set.
    selection = json.dumps([cfg["roots"], cfg["exclude"], cfg["budget_bytes"], cfg["min_file_bytes"]])
    if (start - state["scanned"] > cfg["rescan_seconds"] or not state.get("watch")
            or state.get("selection") != selection):
        chosen, per_root = scan(cfg)
        state["watch"] = chosen
        state["per_root"] = per_root
        state["scanned"] = start
        state["selection"] = selection
        state["files"] = {p: e for p, e in state["files"].items() if p in set(chosen)}
        log(6, f"scan: watching {len(chosen)} files; files over the size floor per root: {per_root}")

    files = hashed = baselined = 0
    for path in state["watch"]:
        try:
            st = os.stat(path)
        except OSError:
            continue
        entry = state["files"].get(path)
        try:
            if entry is None or entry["identity"] != identity(st):
                entry = {"identity": identity(st), "sha256": hash_direct(path),
                         "taken": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
                if identity(os.stat(path)) != entry["identity"]:
                    continue  # changed while reading; try again next run
                state["files"][path] = entry
                baselined += 1
            digest = hash_buffered(path)
            if identity(os.stat(path)) != entry["identity"]:
                continue
        except OSError as e:
            log(4, f"cannot read {path}: {e}")
            continue
        files += 1
        hashed += st.st_size
        if digest != entry["sha256"]:
            kind = investigate(path, entry, cfg, state_dir)
            state["counts"][kind] = state["counts"].get(kind, 0) + 1
            state["last_mismatch"] = int(time.time())

    duration = time.time() - start
    tmp = state_path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, state_path)
    write_metrics(cfg.get("metric_file"), {
        "last_run": int(time.time()), "files": files, "bytes": hashed, "duration": duration,
        "counts": state["counts"], "last_mismatch": state["last_mismatch"]})
    log(6, f"run: {files} files, {hashed / 1024**3:.2f} GiB through the page cache, "
           f"{baselined} new baselines, {duration:.1f}s, mismatches so far {state['counts'] or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
