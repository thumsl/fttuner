"""The simulated ECU's log memory: what its datalogger would have recorded of a few drives of its made-up engine.

It is laid out the way FT Manager's code reads an ECU's log memory (Device.ReadDataloggerDir, FormDatalogger.ReadLog
and the log converters of the map formats from 134 on), and the way two logs read out of a real ECU were (an FT550,
firmware 5.31, map format 182, on 15 November 2026: 1,426 pages, 78 channels, 25.8 seconds; and 11,791 pages, 81
channels, 205 seconds). So it can show that fttune reads and hands on what FuelTech's code expects; it cannot show
all a real ECU writes.

What FuelTech's reading code settles, in our words:
  - The memory is pages of 256 bytes. Its first ten pages are a list of page numbers (16 bits, high byte first),
    ended by 0xFFFF. A log runs from one listed page to the next; the page where a log starts begins with 0xAAAA.
  - A log is read as 16-bit words, high byte first. Every page of it after the first begins with 0x5555, which is
    not part of the log.
  - The log's words: 0xAAAA, the log's version, the map slot it was recorded on, the number of channels; from map
    format 149 on, eight words of odometer and hour meter; then for each group of switches two words (which of the
    group's sixteen bits are in use, and how often the group is sampled), then the cut channel (its kind and how
    often), then each further channel (its kind and how often), up to the number of channels. How often is a
    period in milliseconds. Then the samples: the channels in the order they were listed, sorted by their period
    (those of one period keep their order); for each millisecond from 1 to 1000, again and again, each channel
    whose period divides it gives one word, its value in the channel's own scaling.
  - Of the first group of switches, the word's bit 8 is the fuel cut on the overrun and bits 2 to 5 the gear.
  - A word of the cut channel holds what cuts in its high byte (FT Manager's numbers for the causes, from 1: 2 is
    the rev limiter, and cause N is read into channel 7000 + N) and how much, in per cent, in its low byte.

Seen in both real logs, and done so here: the version word is 6 (at map format 182); every group of switches is
sampled like the others, also those with no bit in use, which then give words of 0; the cut channel's kind is 117;
the log is whole pages, its last page full of readings, every page after the first beginning with 0x5555. They
sampled most channels every 10 ms and some every 20; these logs take longer periods, to stay small.

ASSUMPTION, all of the rest:
  - the version word at other map formats (6 here too), the odometer and hour meter (made-up numbers; the real
    logs had 0, and 1551 and 1588, units not known), and that the rev limiter cuts near the red line by so much;
  - that the directory lists where each log starts and, last, the page after the newest log, and that its unused
    rest and every page no log uses read 0xFF;
  - what a read past the end of the memory (refused: address not found) or of another memory (refused: invalid
    memory) is answered, and how fast it answers (DemoUnit.memory_delay_s).
For map formats before 134 FuelTech's code interleaves the samples another way: the memory is left empty there.
"""
from . import catalog

DATALOGGER = 5                          # Device.MemoryType.DataloggerFlash
PAGE, DIRECTORY_PAGES = 256, 10
LOG_MARK, PAGE_MARK, ERASED = 0xAAAA, 0x5555, 0xFFFF
CUT_OFF, GEAR_SHIFT = 0x0100, 2         # in the first group of switches: the fuel cut on the overrun, where the gear starts
CUT_KIND = 117                          # the kind written for the cut channel (seen in a real log)
VERSION = 6                             # the log's version word (seen at map format 182)
REV_LIMITER = 2                         # FT Manager's number for the cut of the rev limiter (CutTypeEnum.CUT_HARD_CUT_RPM)

# what it records, and every how many milliseconds: engine speed, throttle, MAP, lambda, ignition advance, injection
# time, injector duty, lambda target, engine and air temperature, battery
LOGGED = [(24, 20), (0, 20), (1, 20), (231, 50), (55, 50), (25, 50), (98, 100), (151, 100), (3, 200), (2, 200), (8, 200)]
SWITCHES_EVERY_MS = CUT_EVERY_MS = 20
# the drives in it, oldest first: (seconds, where in the engine's cycle it starts). The newest is the short one.
DRIVES = [(180, 3.0), (300, 11.0), (40, 0.0)]


def groups_of_switches(compat):
    """How many groups of switches the header of a log of this map format has (FuelTech's converters)."""
    for last, count in ((128, 2), (145, 3), (149, 4), (155, 5), (157, 6), (162, 8), (170, 9)):
        if compat <= last:
            return count
    return 10


def capacity(pages):
    """How many words of a log fit in this many pages: every page after the first gives one to its mark."""
    return pages * PAGE // 2 - (pages - 1)


def _int16(value):
    return max(-32768, min(32767, int(round(value)))) & 0xFFFF


def cut_word(engine, values):
    """What the cut channel says at a moment: the rev limiter cuts when the engine is close to the most it revs to,
    the closer the more (ASSUMPTION: how close and how much). 0 when nothing cuts."""
    top = min(max(step[2] for step in engine.CYCLE), engine.redline * 0.97)
    over = values.get(catalog.RPM, 0.0) / top - 0.99
    return 0 if over <= 0 else (REV_LIMITER << 8) | max(2, min(90, int(round(over * 4000))))


def log_words(engine, compat, seconds, start_t, slot, number):
    """The words of one log of ``seconds`` of the engine, cut at the end of its last page, and what it recorded:
    (words, {"periods": {channel: ms}, "raw": {channel: [raw values]}, "switches": [words of the first group],
    "cuts": [words of the cut channel]})."""
    known = catalog.channels(compat)
    logged = [(channel, every) for channel, every in LOGGED if channel in known]
    groups = groups_of_switches(compat)
    words = [LOG_MARK, VERSION, slot, groups + 1 + len(logged)]
    if compat >= 149:
        hours = 40 + number
        words += [0, 1234 + 7 * number, 0, 56 + number, 0, hours * 3600 // 60, 0, number * 3]
    # "switches" and "unused" stand for the groups of switches (the first one's, and those with no bit in use), "cut"
    # for the cut channel
    listed = ([("switches", SWITCHES_EVERY_MS)] + [("unused", SWITCHES_EVERY_MS)] * (groups - 1) + [("cut", CUT_EVERY_MS)]
              + logged)
    words += [CUT_OFF, SWITCHES_EVERY_MS] + [0, SWITCHES_EVERY_MS] * (groups - 1) + [CUT_KIND, CUT_EVERY_MS]
    for channel, every in logged:
        words += [channel, every]
    order = sorted(listed, key=lambda entry: entry[1])        # a stable sort: one period keeps the listed order
    per_second = sum(1000 // every for _, every in listed if every)
    pages = 1
    while capacity(pages) < len(words) + seconds * per_second:
        pages += 1
    wanted = capacity(pages) - len(words)
    recorded = {"periods": dict(logged), "raw": {channel: [] for channel, _ in logged}, "switches": [], "cuts": []}
    values, last, ms = None, None, 0
    dues = [[entry for entry in order if entry[1] and tick % entry[1] == 0] for tick in range(1, 1001)]
    while wanted > 0:
        for due in dues:
            ms += 1
            if not due:
                continue
            now = start_t + ms / 1000.0
            if values is None or now - last >= SWITCHES_EVERY_MS / 1000.0:
                values = engine.at(now, 0.0 if last is None else now - last)
                last = now
            for kind, _ in due:
                if wanted <= 0:
                    break
                if kind == "switches":
                    cut = values.get(catalog.TPS, 0.0) < 1.0 and values.get(catalog.RPM, 0.0) > 1800
                    word = CUT_OFF if cut else 0
                    recorded["switches"].append(word)
                elif kind == "cut":
                    word = cut_word(engine, values)
                    recorded["cuts"].append(word)
                elif kind == "unused":
                    word = 0
                else:
                    raw = _int16(values.get(kind, 0.0) / known[kind].factor)
                    recorded["raw"][kind].append(raw - 0x10000 if raw >= 0x8000 else raw)
                    word = raw
                words.append(word)
                wanted -= 1
            if wanted <= 0:
                break
    return words, recorded


def laid_out(words):
    """A log's words as the bytes of its pages: every page after the first begins with the page mark."""
    out = bytearray()
    first = 128
    out += b"".join(word.to_bytes(2, "big") for word in words[:first])
    for start in range(first, len(words), 127):
        out += PAGE_MARK.to_bytes(2, "big") + b"".join(word.to_bytes(2, "big") for word in words[start:start + 127])
    return bytes(out)


class Memory:
    """The log memory: its directory, its logs and what each recorded. Made the first time it is read."""

    def __init__(self, engine, compat, slot):
        self.data = bytearray(b"\xff" * (DIRECTORY_PAGES * PAGE))
        self.logs = []                  # [{"number", "start", "end", "recorded"}]
        if compat < 134:
            return                      # FuelTech's code reads these formats' samples another way: nothing is made up
        page = DIRECTORY_PAGES
        entries = [page]
        for number, (seconds, start_t) in enumerate(DRIVES, 1):
            words, recorded = log_words(engine, compat, seconds, start_t, slot, number)
            data = laid_out(words)
            self.logs.append({"number": number, "start": page * PAGE, "end": page * PAGE + len(data), "recorded": recorded})
            self.data += data
            page += len(data) // PAGE
            entries.append(page)
        for at, entry in enumerate(entries):
            self.data[at * 2:at * 2 + 2] = entry.to_bytes(2, "big")

    def read(self, address, size):
        """What it holds there; what no log uses reads 0xFF."""
        part = bytes(self.data[address:address + size])
        return part + b"\xff" * (size - len(part))
