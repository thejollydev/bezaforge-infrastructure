#!/usr/bin/env python3
"""Play on another machine with a controller connected to this one (#2180).

controller-bridge toggle HOST   turn the forwarding on or off (the menu entry)
controller-bridge serve HOST    forward every DualSense until stopped (the unit)
controller-bridge forward HOST HIDRAW   forward one controller (run by serve)
controller-bridge receive       present one controller here (run over SSH)

`forward` reads the controller's raw reports from hidraw and `receive` gives
them to the kernel through /dev/uhid, so the game host sees a real DualSense
and its own driver does the rest. Output reports (rumble, lights) and feature
reports travel back the same way.
"""

import fcntl
import glob
import json
import os
import re
import select
import signal
import struct
import subprocess
import sys
import time

UNIT = "controller-bridge.service"
PHYS = "controller-bridge"
# Sony DualSense and DualSense Edge.
CONTROLLERS = {(0x054C, 0x0CE6), (0x054C, 0x0DF2)}

# A frame is a type byte, a 16-bit length and the payload.
HELLO, INPUT, ALIVE, GET_REPLY, SET_REPLY = b"H", b"I", b"K", b"F", b"T"
READY, OUTPUT, GET, SET = b"R", b"O", b"G", b"S"

# linux/uhid.h
UHID_DESTROY, UHID_START, UHID_STOP, UHID_OUTPUT = 1, 2, 3, 6
UHID_GET_REPORT, UHID_GET_REPORT_REPLY = 9, 10
UHID_CREATE2, UHID_INPUT2 = 11, 12
UHID_SET_REPORT, UHID_SET_REPORT_REPLY = 13, 14
UHID_EVENT_SIZE = 4380
EIO = 5

EVIOCGRAB = 0x40044590
HIDIOCSFEATURE, HIDIOCGFEATURE = 0xC0004806, 0xC0004807

ALIVE_EVERY = 0.5
# With the link gone, the last stick position would stay held on the game
# host, and the kernel refuses the same controller a second time.
GIVE_UP_AFTER = 3.0


def say(text):
    print(text, file=sys.stderr, flush=True)


def notify(text, icon="input-gamepad"):
    subprocess.run(
        ["notify-send", "--app-name=Controller", f"--icon={icon}", "Controller", text],
        check=False,
        stderr=subprocess.DEVNULL,
    )


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def send(fd, kind, payload=b""):
    write_all(fd, kind + struct.pack("<H", len(payload)) + payload)


class Frames:
    """Splits what arrives on a file descriptor into frames."""

    def __init__(self, fd):
        self.fd, self.buffer = fd, b""

    def read(self):
        """Return the complete frames, or None when the other end is gone."""
        data = os.read(self.fd, 65536)
        if not data:
            return None
        self.buffer += data
        frames = []
        while len(self.buffer) >= 3:
            end = 3 + struct.unpack_from("<H", self.buffer, 1)[0]
            if len(self.buffer) < end:
                break
            frames.append((self.buffer[:1], self.buffer[3:end]))
            self.buffer = self.buffer[end:]
        return frames


# ---- the machine the controller is connected to -------------------------


def describe(hidraw):
    """Return what identifies a controller, or None for any other device."""
    device = f"/sys/class/hidraw/{hidraw}/device"
    try:
        with open(f"{device}/uevent", encoding="utf-8") as f:
            found = dict(line.split("=", 1) for line in f.read().splitlines() if "=" in line)
        bus, vendor, product = (int(x, 16) for x in found["HID_ID"].split(":"))
        if (vendor, product) not in CONTROLLERS or found.get("HID_PHYS") == PHYS:
            return None
        with open(f"{device}/report_descriptor", "rb") as f:
            descriptor = f.read()
    except (OSError, KeyError, ValueError):
        return None
    return {
        "bus": bus,
        "vendor": vendor,
        "product": product,
        "name": found.get("HID_NAME", "Controller"),
        "uniq": found.get("HID_UNIQ", ""),
        "descriptor": descriptor.hex(),
    }


def connected():
    names = (os.path.basename(p) for p in glob.glob("/sys/class/hidraw/*"))
    return sorted(n for n in names if describe(n))


def hold(hidraw):
    """Keep this machine's desktop and games from reacting to the controller."""
    held = []
    for path in glob.glob(f"/sys/class/hidraw/{hidraw}/device/input/input*/event*"):
        try:
            fd = os.open("/dev/input/" + os.path.basename(path), os.O_RDONLY)
            fcntl.ioctl(fd, EVIOCGRAB, 1)
            held.append(fd)
        except OSError:
            pass  # the motion sensors and touchpad are not the user's to open
    return held


def answer(pad, link, kind, payload):
    """Carry out one request from the game host on the real controller."""
    request, body = payload[:4], payload[4:]
    try:
        if kind == OUTPUT:
            os.write(pad, payload)
        elif kind == GET:
            report = bytearray(body[:1]) + bytearray(255)
            size = fcntl.ioctl(pad, HIDIOCGFEATURE | len(report) << 16, report)
            send(link, GET_REPLY, request + bytes(report[:size]))
        elif kind == SET:
            fcntl.ioctl(pad, HIDIOCSFEATURE | len(body) << 16, bytearray(body))
            send(link, SET_REPLY, request + b"\0")
    except OSError:
        if not still_there(pad):
            raise
        if kind == GET:
            send(link, GET_REPLY, request)
        elif kind == SET:
            send(link, SET_REPLY, request + bytes([EIO]))


def still_there(fd):
    return os.path.exists(os.readlink(f"/proc/self/fd/{fd}"))


def forward(host, hidraw):
    about = describe(hidraw)
    if not about:
        return 1
    pad = os.open(f"/dev/{hidraw}", os.O_RDWR | os.O_NONBLOCK)
    held = hold(hidraw)
    ssh = subprocess.Popen(
        [
            "ssh", "-T",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=5",
            "-o", "ControlPath=none",
            "-o", "Compression=no",
            "-o", "ServerAliveInterval=1",
            "-o", "ServerAliveCountMax=3",
            host, "exec /usr/local/bin/controller-bridge receive",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        bufsize=0,
    )
    # A game on the other machine does not count as use of this one, which
    # would otherwise go to sleep in the middle of it.
    awake = None
    link, frames = ssh.stdin.fileno(), Frames(ssh.stdout.fileno())
    ready = False
    try:
        send(link, HELLO, json.dumps(about).encode())
        alive = time.monotonic()
        while True:
            readable = select.select([pad, frames.fd], [], [], ALIVE_EVERY)[0]
            if pad in readable:
                send(link, INPUT, os.read(pad, 4096))
            if frames.fd in readable:
                arrived = frames.read()
                if arrived is None:
                    break
                for kind, payload in arrived:
                    if kind == READY and not ready:
                        ready = True
                        awake = subprocess.Popen(
                            [
                                "systemd-inhibit", "--what=idle:sleep",
                                "--who=controller-bridge",
                                f"--why=A controller is playing on {host}", "cat",
                            ],
                            stdin=subprocess.PIPE,
                        )
                        say(f"{about['uniq'] or hidraw} is playing on {host}")
                        notify(f"Playing on {host}.")
                    else:
                        answer(pad, link, kind, payload)
            if time.monotonic() - alive >= ALIVE_EVERY:
                send(link, ALIVE)
                alive = time.monotonic()
    except OSError as error:
        say(f"{about['uniq'] or hidraw}: {error.strerror}")
    finally:
        for fd in held:
            os.close(fd)
        ssh.terminate()
        if awake:
            awake.stdin.close()
            awake.wait()
        if ready:
            say(f"{about['uniq'] or hidraw} stopped playing on {host}")
    return 0 if ready else 1


def serve(host):
    running, retry, told = {}, {}, False
    while True:
        now = time.monotonic()
        for name in [n for n, p in running.items() if p.poll() is not None]:
            if running.pop(name).returncode and not told:
                told = True
                notify(f"Could not reach {host}. Still trying.", "dialog-warning")
            retry[name] = now + 2
        present = connected()
        for name in present:
            if name in running:
                continue
            # A second for udev to give the user the new device's files.
            if now >= retry.setdefault(name, now + 1):
                running[name] = subprocess.Popen([sys.argv[0], "forward", host, name])
        for name in [n for n in retry if n not in present]:
            del retry[name]
        if not present:
            told = False
        time.sleep(0.5)


def toggle(host):
    def unit(*command):
        return subprocess.run(["systemctl", "--user", *command, UNIT], check=False).returncode

    if unit("is-active", "--quiet") == 0:
        unit("stop")
        notify("Off. The controller plays on this machine.")
        return 0
    unit("reset-failed", "--quiet")
    if unit("start"):
        notify("Could not start. See: journalctl --user -u controller-bridge", "dialog-error")
        return 1
    if not connected():
        notify(f"On. Press the PS button to play on {host}.")
    return 0


# ---- the machine the game runs on ---------------------------------------


def receive():
    uhid = os.open("/dev/uhid", os.O_RDWR | os.O_CLOEXEC)
    frames, created, settled = Frames(0), False, None

    def event(kind, payload=b""):
        os.write(uhid, (struct.pack("<I", kind) + payload).ljust(UHID_EVENT_SIZE, b"\0"))

    try:
        while True:
            watched = [frames.fd] + ([uhid] if created else [])
            readable = select.select(watched, [], [], GIVE_UP_AFTER)[0]
            if not readable:
                return 1
            if frames.fd in readable:
                arrived = frames.read()
                if arrived is None:
                    return 0
                heard = time.monotonic()
                for kind, payload in arrived:
                    if kind == INPUT and created:
                        event(UHID_INPUT2, struct.pack("<H", len(payload)) + payload)
                    elif kind == HELLO and not created:
                        about = json.loads(payload)
                        descriptor = bytes.fromhex(about["descriptor"])
                        event(
                            UHID_CREATE2,
                            struct.pack(
                                "<128s64s64sHHIIII",
                                about["name"].encode()[:127], PHYS.encode(),
                                about["uniq"].encode()[:63], len(descriptor),
                                about["bus"], about["vendor"], about["product"], 0x0100, 0,
                            )
                            + descriptor,
                        )
                        created = True
                    elif kind == GET_REPLY:
                        data = payload[4:]
                        event(
                            UHID_GET_REPORT_REPLY,
                            payload[:4] + struct.pack("<HH", 0 if data else EIO, len(data)) + data,
                        )
                    elif kind == SET_REPLY:
                        event(UHID_SET_REPORT_REPLY, payload[:4] + struct.pack("<H", payload[4]))
            elif time.monotonic() - heard > GIVE_UP_AFTER:
                return 1
            if settled and time.monotonic() >= settled:
                send(1, READY)  # the driver has had time to turn it down
                settled = None
            if created and uhid in readable:
                data = os.read(uhid, UHID_EVENT_SIZE)
                kind, body = struct.unpack_from("<I", data)[0], data[4:]
                if kind == UHID_START:
                    settled = time.monotonic() + 1
                elif kind == UHID_STOP:
                    # The driver turned it down, most likely because this
                    # controller is still connected here by itself.
                    return 1
                elif kind == UHID_OUTPUT:
                    send(1, OUTPUT, body[: struct.unpack_from("<H", body, 4096)[0]])
                elif kind == UHID_GET_REPORT:
                    send(1, GET, body[:5])
                elif kind == UHID_SET_REPORT:
                    size = struct.unpack_from("<H", body, 6)[0]
                    send(1, SET, body[:4] + body[8 : 8 + size])
    finally:
        if created:
            event(UHID_DESTROY)


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    command, arguments = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if command == "toggle" and len(arguments) == 1:
        return toggle(arguments[0])
    if command == "serve" and len(arguments) == 1:
        return serve(arguments[0])
    if command == "forward" and len(arguments) == 2 and re.fullmatch(r"hidraw\d+", arguments[1]):
        return forward(*arguments)
    if command == "receive" and not arguments:
        return receive()
    say(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
