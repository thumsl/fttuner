#!/usr/bin/env python3
"""Record what the ECU on the USB cable gives for every parameter of its map slots, for the tests to replay
(tests/test_recorded_ecu.py reads every recording it finds as an ECU is read, and compares with FuelTech's code).

Why: the simulated ECU holds what fttune's own encoder made, and a real one holds what its firmware keeps. Where the
two are not the same, only the real one's bytes show it, and a recording shows it again every time the tests run.

It only reads: the ECU's answer about itself, which slot is in use, each slot's name, every parameter of every slot
(command 512) and, from map format 182 on, the hashes of them (command 528). Nothing is written to the ECU, and the
live values are not asked for. fttune must not be running: one program at a time talks to an ECU. Run from tuner/:

    python3 -I -B tools/record_ecu.py           every slot, into logs/ecu/<serial>-<date>.json
    python3 -I -B tools/record_ecu.py --slot 1  that slot alone (counted from 1, as on the ECU's screen)

A recording is its owner's data: logs/ is ignored by git, and a recording belongs in no repository.
"""
import argparse
import datetime
import hashlib
import json
import os
import sys
import time

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TUNER)

from fttune import demo, layout, sending                            # noqa: E402
from fttune.link import Link                                        # noqa: E402
from fttune.session import _slot_count                              # noqa: E402
from fttune.unit import Refused, Unit                               # noqa: E402
from ftflash import usb                                             # noqa: E402
from ftflash.transport import TransportError                        # noqa: E402

# beside the owner's logs, in the main checkout also when this runs from a worktree of it: where the tests look
FOLDER = os.path.join(os.path.dirname(TUNER).split(os.sep + os.path.join(".claude", "worktrees"))[0], "tuner", "logs", "ecu")
HASHES_FROM = 182                       # FT Manager asks for hashes from this map format on


def record(unit, status, slots, say=print):
    """{"status", "in_use", "names", "slots", "hashes", "about"} of the ECU ``unit`` talks to; see the module's text."""
    compat = status.compat
    known = compat if layout.known(compat) else demo._nearest_known(compat)
    if known is None:
        raise SystemExit("fttune has no layout of any map format here (tools/gen_layout.py makes one), so it does not "
                         "know which parameters to ask for")
    order = [parameter for parameter in layout.read_order(known) if parameter != sending.TUNERS_PASSWORD]
    began = time.monotonic()
    while time.monotonic() - began < 2.0 and unit.live.snapshot()[3] is None:
        time.sleep(0.05)                # its real-time packets say which slot is in use
    in_use = unit.live.snapshot()[3]
    found = {"about": "", "status": unit.status_payload.hex(), "in_use": in_use, "names": {}, "slots": {}, "hashes": {},
             "absent": {}, "enciphered": {}}
    for slot in slots:
        began = time.monotonic()
        held, absent, enciphered, failed = {}, [], [], []
        for parameter in order:
            try:
                answer = unit.read_kept(parameter, slot=slot)
            except IOError as exc:
                failed.append((parameter, str(exc)))
                continue
            if answer is None:
                absent.append(parameter)
            elif answer[1]:
                enciphered.append(parameter)        # under a tuner's password: what came is not recorded
            else:
                held[parameter] = answer[0]
        took = time.monotonic() - began
        try:
            name = unit.slot_name(slot, in_use if in_use is not None else slot)
        except IOError:
            name = ""
        hashes = {}
        if compat >= HASHES_FROM:
            try:
                hashes = unit.hashes(list(held), slot=slot)
            except (Refused, IOError) as exc:
                say("  slot %d: no hashes (%s)" % (slot + 1, exc))
        of_the_bytes = sum(1 for parameter, data in held.items() if hashes.get(parameter) == hashlib.sha224(data).digest())
        say("  slot %d (%r): %d parameters in %.1f s, %d absent, %d under a password, %d failed; hashes: %d, of which %d are "
            "of the bytes read" % (slot + 1, name, len(held), took, len(absent), len(enciphered), len(failed), len(hashes),
                                   of_the_bytes))
        for parameter, why in failed[:5]:
            say("    parameter %d: %s" % (parameter, why))
        found["names"][str(slot)] = name
        found["slots"][str(slot)] = {str(parameter): data.hex() for parameter, data in held.items()}
        found["hashes"][str(slot)] = {str(parameter): data.hex() for parameter, data in hashes.items()}
        found["absent"][str(slot)], found["enciphered"][str(slot)] = absent, enciphered
    found["about"] = ("What an ECU gave on %s: product %d, firmware %d, map format %d, variation %d. Its status answer, "
                      "and for each map slot recorded every parameter as command 512 gave it%s and the hash command 528 "
                      "gave for it. The parameters asked are those of fttune's layout of map format %d. The owner's "
                      "data: kept on this computer only, never in a repository."
                      % (datetime.date.today().isoformat(), status.product_id, status.version, compat, status.product_var,
                         "" if in_use is None else " (slot %d was in use: what it gives is its working copy)" % (in_use + 1),
                         known))
    return found


def main():
    parser = argparse.ArgumentParser(description="Record what the ECU on the USB cable gives for every parameter of its map "
                                                 "slots, for the tests to replay. It only reads.")
    parser.add_argument("--slot", type=int, help="one slot alone, counted from 1")
    args = parser.parse_args()
    try:
        transport = usb.UsbTransport()
    except TransportError as exc:
        raise SystemExit("no ECU to talk to: %s (is fttune running? only one program at a time can)" % exc)
    problem = transport.layout_problem()
    if problem:
        transport.shutdown()
        raise SystemExit("this ECU's USB interface is not what FT Manager expects: %s" % problem)
    link = Link(transport, poll_ms=20).start()
    try:
        unit = Unit(link)
        status = unit.status()
        if status is None:
            raise SystemExit("the ECU's firmware does not answer (ignition on, or USB power?)")
        count = _slot_count(status)
        slots = list(range(count)) if args.slot is None else [args.slot - 1]
        if not all(0 <= slot < count for slot in slots):
            raise SystemExit("this ECU has map slots 1 to %d" % count)
        print("ECU: product %d, firmware %d, map format %d" % (status.product_id, status.version, status.compat))
        found = record(unit, status, slots)
    finally:
        link.close()
    name = "".join(ch for ch in status.serial if ch.isalnum()) or "unit"
    os.makedirs(FOLDER, exist_ok=True)
    path = os.path.join(FOLDER, "%s-%s.json" % (name, datetime.datetime.now().strftime("%Y%m%d-%H%M")))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(found, fh)
    print("recorded in %s" % path)


if __name__ == "__main__":
    main()
