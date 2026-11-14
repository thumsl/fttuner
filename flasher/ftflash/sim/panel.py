"""Text view of the virtual ECU.

The "screen" box shows what the unit's display would be showing as far as that is known:
in update mode, the processor / step / percentage the updater sends to the display
processor (that message is all the real screen has to go on, too). The normal dashboard
and whatever a real unit draws while a bootloader is being rewritten are not simulated,
and the view says so instead of inventing them.
"""
from .. import model
from ..bootmap import DASH, ECU, USB

SCREEN_WIDTH = 34           # inner width of the screen box
BAR_WIDTH = 24

STEP_WORDS = {"erase": "erasing", "write": "writing", "working": "working"}
TARGET_WORDS = {"ECU": "engine computer (ECU)", "DASH": "display (DASH)", "USB": "USB bridge (USB)"}
CHIP_TITLES = ((ECU, "Engine computer"), (DASH, "Display"), (USB, "USB bridge"))


def _box(lines):
    out = ["┌" + "─" * SCREEN_WIDTH + "┐"]
    for line in lines:
        out.append("│" + line[:SCREEN_WIDTH].center(SCREEN_WIDTH) + "│")
    out.append("└" + "─" * SCREEN_WIDTH + "┘")
    return out


def _bar(percent):
    filled = round(BAR_WIDTH * percent / 100)
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def screen_lines(ecu):
    """The unit's screen as a fixed-size text box."""
    screen = ecu.screen()
    product = model.PRODUCT_NAMES.get(ecu.product_id, "ECU")
    if screen.mode == "none":
        body = ["", "(this unit has no display)", "", ""]
    elif screen.mode == "dark":
        body = ["", "(screen dark)", "", ""]
    elif screen.mode == "dashboard":
        body = ["%s  %s  %s" % (product, model.version_text(ecu.version), model.LANGUAGES.get(ecu.language, "?")),
                "", "dashboard running", "(gauges not simulated)"]
    elif screen.mode == "starting":
        body = [product, "", "starting up...", ""]
    elif screen.mode == "bootloader-update":
        body = ["display is rewriting", "its own bootloader", "", "(real screen not simulated)"]
    elif screen.percent is None:
        body = ["UPDATE MODE", "", "waiting for data", ""]
    else:
        body = ["UPDATE MODE", TARGET_WORDS.get(screen.target, screen.target),
                "%s  %d%%" % (STEP_WORDS.get(screen.step, screen.step), screen.percent), _bar(screen.percent)]
    return _box(body)


def _chip_line(ecu, dev, title):
    chip = ecu.chip(dev)
    if chip.mode == "absent":
        return "%-16s not fitted" % title
    if chip.mode == "dead":
        return "%-16s BRICKED - bootloader destroyed" % title
    loader = "bootloader %s" % model.version_text(chip.boot_version)
    if chip.mode == "boot":
        state = "in bootloader, %d KB in flash" % (chip.written_bytes() // 1024)
    elif chip.mode == "updater":
        phase = model.UPDATER_STATE_NAMES.get(ecu._updater_phase(chip), "?")
        state = "running %s: %s" % (chip.running.name, phase)
    else:
        state = "running %s %s" % (chip.running.name, model.version_text(chip.running.version))
    return "%-16s %-16s %s" % (title, loader, state)


def render(ecu):
    """The whole view: screen box, one line per processor, settings memory, latest event."""
    product = model.PRODUCT_NAMES.get(ecu.product_id, "ECU")
    lines = ["Virtual %s (simulated unit, not real hardware)   t = %.1f s" % (product, ecu.clock.now())]
    lines += ["  " + line for line in screen_lines(ecu)]
    lines += [_chip_line(ecu, dev, title) for dev, title in CHIP_TITLES]
    lines.append("%-16s %s" % ("Settings memory", "maps ERASED (factory reset)" if ecu.maps_were_reset else "maps untouched"))
    if not ecu.powered:
        lines.append("%-16s OFF" % "Power")
    lines.append("%-16s %s" % ("Last event", ecu.events[-1][1] if ecu.events else "-"))
    return lines
