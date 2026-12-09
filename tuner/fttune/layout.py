"""How a map format keeps the settings of a tune in an ECU's parameters, and the way back.

A tune's settings (everything outside its tables) are kept in some thirty blocks of bytes, one parameter each,
as flat records: numbers of fixed width and scale, bits, named choices as numbers, texts of fixed length, and
two lists with a count. Where each setting goes and what a value becomes is not written here: it is data,
data/layout_<format>.json, which a generator kept in a private lab, out of this repository, makes by asking
FuelTech's own converters (Converter_126 to Converter_189 of FT Manager) what they do with each setting, and checks
against them. This module only
follows that data. Tables are fttune/tables.py's.

What is done here is the converter and nothing else: what FT Manager does to a tune before it sends it and
after it read one is not (fttune/tidy.py). A setting whose bytes the generator could not reproduce exactly is
listed as such in the data: it is not changed here (Unknown) and a decoded tune does not give it as read.

A setting is named by its place in a tune file, in ElementTree's own form: "Config/IdlePID_KD", and where
things repeat "a/b[3]/c" for the third b (counted from 1; the first is "a/b/c", and "a/b[1]/c" is taken too).
"""
import base64
import copy
import decimal
import gzip
import json
import math
import os
import re
import struct
import xml.etree.ElementTree as ET

from . import catalog, mapfile, tables

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
_TABLE_PART = re.compile(r"/(Linhas|Colunas|Tabela)(/|$)")
_FIRST = re.compile(r"\[1\](?=/|$)")


class Unknown(Exception):
    """No checked layout for a map format, or a setting it cannot place or reproduce."""


# ---- the data -------------------------------------------------------------------------------------------------

_layouts = {}


def _file(compat):
    return os.path.join(DATA, "layout_%d.json" % int(compat))


def _load(compat, checked=True):
    """The layout of a map format; Unknown if there is none, or (``checked``) if its checks did not pass."""
    compat = int(compat)
    if compat not in _layouts:
        try:
            with open(_file(compat)) as fh:
                _layouts[compat] = Layout(json.load(fh))
        except FileNotFoundError:
            raise Unknown("there is no layout for map format %d" % compat)
    found = _layouts[compat]
    if checked and not found.checked:
        raise Unknown("the layout of map format %d did not pass its checks" % compat)
    return found


def forget():
    """Read the data files again when next asked (after the generator wrote them)."""
    _layouts.clear()


def canonical(path):
    """A setting's place as the layout names it: without "[1]"."""
    return _FIRST.sub("", path.strip("/"))


class Layout:
    """One format's data. "parameters" and "read_order": what an ECU holds, in FT Manager's orders; "pieces": for
    each of them the converter's block it is ([block, first byte, length], length None for the whole block);
    "blocks": each settings block of the converter (aliases too) as the tune probed has it, which the fields are
    written over; "tables": the blocks that are tables; "settings": {place: {"type", "fields": [[block, where,
    codec number]], "exact", "also": blocks it changes besides its own}}; "lists": the lists whose length varies;
    "not_held", "structure" (dictionaries' keys), "unreproduced" {place: why}; "template": the tune a decoding
    starts from; "fresh": a fresh tune of the format; "checks": what the generator's checks found."""

    def __init__(self, data):
        self.data = data
        self.compat = data["format"]
        self.checked = bool(data.get("checked"))
        self.write_order = data["parameters"]
        self.read_order = data["read_order"]
        self.pieces = {int(k): v for k, v in data["pieces"].items()}         # held parameter -> [block, start, length]
        self.blocks = {int(k): bytes.fromhex(v) for k, v in data["blocks"].items()}
        self.tables = data["tables"]
        self.codecs = data["codecs"]
        self.types = data["types"]
        self.settings = data["settings"]           # path -> {"type", "fields": [...], "exact": bool}
        self.not_held = set(data["not_held"])
        self.structure = set(data.get("structure", []))
        self.lists = data.get("lists", [])
        self.constants = data.get("constants", {})   # parameter -> [[path, text]]: what its decoding sets regardless
        self.by_block = {}
        for path, entry in self.settings.items():
            for field in entry["fields"]:
                self.by_block.setdefault(field[0], []).append((path, field))
        self.list_of = {}                          # a list's place -> its description
        for entry in self.lists:
            self.list_of[entry["path"]] = entry
        self._template = None

    def template(self):
        """The text of a tune of this format as the converter leaves a fresh one (no parameters given)."""
        if self._template is None:
            self._template = gzip.decompress(base64.b64decode(self.data["template"]))
        return self._template

    def template_values(self):
        """{place: text} of the tune the decoding starts from."""
        if getattr(self, "_template_values", None) is None:
            self._template_values = leaves(ET.fromstring(self.template()))
        return self._template_values

    def base_values(self):
        """{place: text} of the tune probed, whose bytes the blocks start from."""
        return self.data.get("base_values", {})

    def settings_by_shape_missing(self):
        return ()

    def setting(self, path):
        path = canonical(path)
        entry = self.settings.get(path)
        if entry is not None:
            return path, entry
        if path in self.not_held or path in self.structure:
            return path, None
        found = self._in_list(path)
        if found is not None:
            return path, found[2]
        raise Unknown("map format %d has no setting %s" % (self.compat, path))

    def _in_list(self, path):
        """(the list, the item's number counted from 0, the item's setting) for a place inside one of the lists."""
        for entry in self.lists:
            prefix = entry["path"] + "/" + entry["item"]
            if path.startswith(prefix) and "fields" in entry:
                rest = path[len(prefix):]
                match = re.match(r"(?:\[(\d+)\])?/(.+)$", rest)
                if match:
                    number = int(match.group(1) or 1) - 1
                    inner = entry["fields"].get(match.group(2))
                    if inner is not None and number < entry["capacity"]:
                        return entry, number, inner
        return None


# ---- what is asked of it --------------------------------------------------------------------------------------

def known(compat):
    """Whether there is a layout for this map format that passed its checks against FuelTech's converter."""
    try:
        _load(compat)
        return True
    except Unknown:
        return False


def parameters(compat):
    """Every parameter of a tune as an ECU of this format holds them, in the order FT Manager writes them."""
    return list(_load(compat).write_order)


def whole_block(compat, parameter):
    """Whether ``parameter`` is, on its own, a whole block of settings of map format ``compat``: not a table, and not
    one of several parameters a block is held in. (An ECU may keep such a block longer than the format's converter
    writes it: see decode.)"""
    lay = _load(compat)
    piece = lay.pieces.get(parameter)
    return piece is not None and piece[0] in lay.blocks and \
        sum(1 for other in lay.pieces.values() if other[0] == piece[0]) == 1


def read_order(compat):
    """The same parameters in the order FT Manager reads them."""
    return list(_load(compat).read_order)


def held(compat, path):
    """Whether an ECU of this format keeps this setting at all. Unknown if the format has no such setting."""
    found = _load(compat).setting(path)[1]
    return found is not None


def exact(compat, path):
    """Whether this setting's bytes are reproduced exactly (only such a setting is changed or read here)."""
    found = _load(compat).setting(path)[1]
    return found is not None and found.get("exact", True)


def choices(compat, path):
    """The names a setting with named choices takes, in the converter's order of their numbers; None for any other."""
    lay = _load(compat)
    found = lay.setting(path)[1]
    kind = found["type"] if found else lay.data["kinds"].get(canonical(path))
    facts = lay.types.get(kind) if kind else None
    if not facts or facts.get("kind") != "enum":
        return None
    return [name for name, _ in sorted(facts["names"], key=lambda nv: nv[1])]


# ---- reading a tune's settings --------------------------------------------------------------------------------

def leaves(root):
    """{place: text} of every setting of a tune's XML (tables left out), places as the layout names them."""
    found = {}

    def walk(node, place):
        if len(node) == 0:
            found[place] = node.text or ""
            return
        if node.find("Linhas") is not None:                # a table (a linearisation's Tabela is a list)
            return
        counts = {}
        for child in node:
            counts[child.tag] = counts.get(child.tag, 0) + 1
            number = counts[child.tag]
            walk(child, (place + "/" if place else "") + child.tag + ("[%d]" % number if number > 1 else ""))

    for child in root:
        walk(child, child.tag)
    return found


def _values(tune):
    """The settings of a MapFile (kept with it while it is not changed: MapFile.stamp)."""
    kept = getattr(tune, "_layout_leaves", None)
    if kept is not None and kept[0] == tune.stamp:
        return kept[1]
    found = leaves(tune._root)
    tune._layout_leaves = (tune.stamp, found)
    return found


def _counts(root, place):
    node = root.find(place)
    return 0 if node is None else len(node)


# ---- numbers as .NET has them ---------------------------------------------------------------------------------

def _rounded(x, how):
    if how == "even":                       # Convert.ToInt16 and its kind: to the nearest, a half to the even one
        return int(round(x))
    if how == "trunc":                      # a cast: toward zero
        return int(math.trunc(x))
    if how == "away":
        return int(math.floor(abs(x) + 0.5)) * (1 if x >= 0 else -1)
    if how == "floor":
        return int(math.floor(x))
    raise ValueError(how)


def _single(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _limits(width, signed):
    bits = 8 * width
    return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)


def xml_number(value, kind):
    """A number as XmlSerializer writes it: the shortest digits that read back the same, written out in full from
    1E-05 to below 1E+15 and with an exponent outside that, as .NET does."""
    if kind not in ("Double", "Single", "Decimal"):
        return str(int(value))
    if value != value:
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "INF" if value > 0 else "-INF"
    text = _shortest_single(value) if kind == "Single" else repr(float(value))
    if "e" not in text and "n" not in text and 1e-5 <= abs(value) < 1e15:
        return text[:-2] if text.endswith(".0") else text           # the usual case: written out already
    sign, digits, exponent = decimal.Decimal(text).as_tuple()
    digits = "".join(map(str, digits)).rstrip("0") or "0"
    trailing = len("".join(map(str, decimal.Decimal(text).as_tuple()[1]))) - len(digits)
    power = exponent + trailing + len(digits) - 1          # the decimal exponent of the first digit
    minus = "-" if sign and digits != "0" else ("-" if sign else "")
    if digits == "0":
        return "-0" if sign else "0"
    if -5 < power < 15:
        if power >= len(digits) - 1:
            body = digits + "0" * (power - len(digits) + 1)
        elif power >= 0:
            body = digits[:power + 1] + "." + digits[power + 1:]
        else:
            body = "0." + "0" * (-power - 1) + digits
        return minus + body
    mantissa = digits[0] + ("." + digits[1:] if len(digits) > 1 else "")
    return "%s%sE%s%02d" % (minus, mantissa, "-" if power < 0 else "+", abs(power))


def _shortest_single(value):
    for digits in range(1, 10):
        text = "%.*g" % (digits, value)
        if _single(float(text)) == value:
            return repr(float(text))
    return repr(value)


# ---- one field ------------------------------------------------------------------------------------------------
# A field is [block, where, codec number]. Where: [first byte, width] for a number, a named choice kept as a
# number and a text; [[byte, bit], ...] for bits (bit 0 the lowest of its byte; the first listed is the lowest of
# the number they make). A codec says how a value becomes that field and the way back: see the generator.

def _read_int(buffer, where, codec):
    first, width = where
    return int.from_bytes(buffer[first:first + width], codec.get("e", "big"), signed=codec.get("s", False))


def _write_int(buffer, where, codec, number):
    first, width = where
    low, high = _limits(width, codec.get("s", False))
    if codec.get("wrap"):
        number &= (1 << (8 * width)) - 1
        if codec.get("s") and number > high:
            number -= 1 << (8 * width)
    if not low <= number <= high:
        raise ValueError("does not fit")
    buffer[first:first + width] = number.to_bytes(width, codec.get("e", "big"), signed=codec.get("s", False))


def _read_bits(buffer, where):
    number = 0
    for i, (byte, bit) in enumerate(where):
        if buffer[byte] >> bit & 1:
            number |= 1 << i
    return number


def _write_bits(buffer, where, number):
    for i, (byte, bit) in enumerate(where):
        if number >> i & 1:
            buffer[byte] |= 1 << bit
        else:
            buffer[byte] &= ~(1 << bit) & 0xFF


def encode_value(codec, text, kind, types, buffer, where):
    """Put a setting's text into its field of ``buffer``. ValueError where the converter would refuse the value or
    where it cannot be reproduced."""
    how = codec["k"]
    if how == "bits":
        if text not in codec["enc"]:
            raise ValueError("%r is not one of its values" % text)
        _write_bits(buffer, where, codec["enc"][text])
    elif how == "nbits":                    # a whole number kept in bits of a flags word: only what fits them
        number = number_of(text, kind)
        if number != int(number) or not 0 <= number < 1 << len(where):
            raise ValueError("takes whole numbers from 0 to %d" % ((1 << len(where)) - 1))
        _write_bits(buffer, where, int(number))
    elif how == "int":                      # a named choice kept as its number
        names = dict(types[kind]["names"])
        if text.startswith("#") and text[1:].lstrip("-").isdigit():
            _write_int(buffer, where, codec, int(text[1:]))       # a number no name stands for, as decode gives it
            return
        if text not in names:
            raise ValueError("%r is not one of its names" % text)
        _write_int(buffer, where, codec, names[text])
    elif how == "number":
        _write_int(buffer, where, codec, number_to_int(codec, text, kind))
    elif how == "text":
        first, width = where
        if codec["enc"] == "low":           # each character's lower byte, as a cast of a .NET char gives it
            raw = text.encode("utf-16-le")[0::2][:width]
        else:
            raw = text.encode(codec["enc"])[:width]
        buffer[first:first + width] = raw + bytes([codec["pad"]]) * (width - len(raw))
    elif how == "raw":
        first, width = where
        raw = base64.b64decode(text)
        if len(raw) != width:
            raise ValueError("takes %d bytes" % width)
        buffer[first:first + width] = raw
    else:
        raise ValueError("this setting's bytes are not known")


_WHOLE = ("Byte", "SByte", "Int16", "UInt16", "Int32", "UInt32", "Int64", "UInt64")
_WHOLE_TEXT = re.compile(r"\s*[+-]?\d+\s*\Z")
_REAL_TEXT = re.compile(r"\s*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?\s*\Z")


def number_of(text, kind):
    """The number a setting's text says, read as FT Manager's loader reads a number of that kind. ValueError where the
    loader would not read it (a whole number written with a point or an exponent, say): a tune file that holds such a
    text does not open in FT Manager, so it is not encoded here either."""
    if kind in _WHOLE:
        if not _WHOLE_TEXT.match(text):
            raise ValueError("takes a whole number")
    elif not _REAL_TEXT.match(text):
        raise ValueError("takes a number")
    return float(text)


def number_to_int(codec, text, kind):
    value = number_of(text, kind)
    if kind == "Single":
        value = _single(value)
    if codec.get("pre"):
        value = value + codec["pre"]
    op, c = codec["op"], codec["c"]
    if op == "div":
        x = value / c
    elif op == "mul":
        x = value * c
    elif op == "idiv":                      # whole numbers divided as whole numbers
        x = float(int(value / c)) if abs(value) < 2 ** 52 else value / c
    else:
        x = value
    if kind == "Single" and codec.get("single"):
        x = _single(x)
    first_low, first_high = _limits(codec["w"], codec.get("s", False))
    rounding = codec.get("r", "even")
    if codec.get("clamp") and x == x:
        x = max(float(first_low), min(float(first_high), x))
    if not codec.get("wrap"):
        if rounding == "even" and not first_low - 0.5 <= x < first_high + 0.5:
            raise ValueError("out of range")
        if rounding == "trunc" and not first_low - 1 < x < first_high + 1:
            raise ValueError("out of range")
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError("out of range")
    number = _rounded(x, rounding) + codec.get("post", 0)
    if number == 0 and codec.get("zero") is not None:
        number = codec["zero"]
    return number


def decode_value(codec, buffer, where, kind, types, current):
    """The text a setting gets from its field (``current``: what it held before, which some values leave)."""
    how = codec["k"]
    if how == "bits":
        number = _read_bits(buffer, where)
        found = codec["dec"].get(str(number))
        return current if found is None else found
    if how == "int":
        number = _read_int(buffer, where, codec)
        found = codec["dec"].get(str(number))
        if found is not None:
            return found
        by_number = {v: n for n, v in types[kind]["names"]}
        if number in by_number and not codec.get("only_listed"):
            return by_number[number]
        if codec.get("unknown") == "keep":
            return current
        # the converter keeps a number no name stands for as that number: written "#n" here, as no tune file can
        # hold it (FT Manager could not save such a tune either)
        return "#%d" % number
    if how == "number":
        signed = codec["d"].get("s", codec.get("s", False))
        first, width = where
        number = int.from_bytes(buffer[first:first + width], codec.get("e", "big"), signed=signed)
        return int_to_text(codec, number, kind)
    if how == "nbits":
        return str(_read_bits(buffer, where))
    if how == "raw":
        first, width = where
        return base64.b64encode(bytes(buffer[first:first + width])).decode()
    if how == "text":
        first, width = where
        raw = bytes(buffer[first:first + width])
        if codec.get("cut") == "cut" and b"\x00" in raw:
            raw = raw[:raw.index(b"\x00")]
        elif codec.get("cut") == "drop":
            raw = raw.replace(b"\x00", b"")
        text = raw.decode(codec.get("dec_enc", codec["enc"]), "replace")
        if codec.get("strip"):
            text = text.rstrip(codec["strip"])
        return text
    return current


def int_to_text(codec, number, kind):
    dec = codec["d"]
    x = float(number)
    if dec.get("floor") and x < 0:
        x = 0.0
    if dec.get("pre"):
        x = x + dec["pre"]
    if dec["op"] == "mul":
        x = x * dec["c"]
    elif dec["op"] == "div":
        x = x / dec["c"]
    if dec.get("post"):
        x = x + dec["post"]
    if kind == "Single":
        x = _single(x)
    if kind in ("Double", "Single", "Decimal"):
        return xml_number(x, kind)
    whole = dec.get("r")
    return str(_rounded(x, whole) if whole else int(x))


# ---- a whole tune ---------------------------------------------------------------------------------------------

def _text_of(lay, values, path):
    text = values.get(path)
    if text is None:
        text = lay.template_values().get(path)
        if text is None:
            raise Unknown("the tune has no setting %s, and map format %d keeps one" % (path, lay.compat))
    return text


def _items(values, entry):
    """[{place inside the item: text}] of a list's items in a tune, in order."""
    prefix = entry["path"] + "/" + entry["item"]
    found = {}
    for path, text in values.items():
        if path.startswith(prefix):
            match = _ITEM.match(path, len(prefix))
            if match:
                found.setdefault(int(match.group(1) or 1), {})[match.group(2)] = text
    return [found[k] for k in sorted(found)]


_ITEM = re.compile(r"(?:\[(\d+)\])?/(.+)$")


def _shifted(where, by):
    if isinstance(where[0], int):
        return [where[0] + by, where[1]]
    return [[byte + by, bit] for byte, bit in where]


def _scale(lay, entry, channel, values):
    """(encoding codec, decoding) of a list's number scaled by the channel its item names."""
    spec = entry["scales"].get(channel)
    if spec is None:
        raise Unknown("map format %d: how numbers of channel %s are kept is not known" % (lay.compat, channel))
    if "by" not in spec:
        return spec["enc"], spec["dec"]
    other = values.get(spec["by"])
    if other is None:
        raise Unknown("map format %d: %s is not in the tune" % (lay.compat, spec["by"]))
    if spec.get("divide"):
        divisor = float(other)
        if divisor == 0:
            zero = spec.get("zero")
            if zero is None:
                raise Unknown("map format %d: channel %s with %s at 0" % (lay.compat, channel, spec["by"]))
            return zero["enc"], zero["dec"]
        return ({"k": "number", "op": "div", "c": 1.0 / divisor, "r": "even", "w": 2, "s": True, "e": "big", "clamp": True},
                {"op": "div", "c": divisor})
    case = spec["cases"].get(other)
    if case is None:
        raise Unknown("map format %d: channel %s with %s at %s" % (lay.compat, channel, spec["by"], other))
    return case["enc"], case["dec"]


def _encode_list(lay, entry, buffer, values):
    if entry.get("kind") == "keyed":
        for byte, bit in entry["bits"].values():
            if entry["absent"]:
                buffer[byte] |= 1 << bit
            else:
                buffer[byte] &= ~(1 << bit) & 0xFF
        done = set()
        for item in _items(values, entry):
            key = item.get(entry["key"])
            if key in done or key not in entry["bits"]:
                continue
            done.add(key)
            byte, bit = entry["bits"][key]
            on = entry["on"].get(item.get(entry["flag"]))
            if on is None:
                raise ValueError("%s: %r is either on or off" % (entry["flag"], item.get(entry["flag"])))
            buffer[byte] = buffer[byte] | (1 << bit) if on else buffer[byte] & ~(1 << bit) & 0xFF
        return
    items = _items(values, entry)
    drop = entry.get("drop") or {}
    if drop.get("names"):
        items = [i for i in items if i.get(drop["field"]) not in drop["names"]]
    used = len(items)
    start, stride = entry["start"], entry["stride"]
    if entry.get("count"):
        used = min(used, entry["capacity"])
    elif used > entry["capacity"] and entry.get("grows"):
        buffer.extend(bytes((used - entry["capacity"]) * stride))     # an older format: the block grows with them
    elif used > entry["capacity"]:
        raise ValueError("%s holds at most %d items, the tune has %d" % (entry["path"], entry["capacity"], used))
    defaults = entry.get("defaults", {})
    for j in range(used):
        item = items[j]
        here = start + j * stride
        for rest, inner in entry["fields"].items():
            if inner.get("doubt") and not (rest in entry.get("scaled", ()) and entry.get("scales")):
                raise Unknown("%s/%s: not reproduced exactly" % (entry["path"], rest))
            text = item.get(rest, defaults.get(rest))
            for _, where, codec in inner["fields"]:
                if rest in entry.get("scaled", ()):
                    codec = _scale(lay, entry, item.get(entry["key"], defaults.get(entry["key"])), values)[0]
                try:
                    encode_value(codec, text, inner["type"], lay.types, buffer, _shifted(where, here))
                except (ValueError, UnicodeError, OverflowError) as exc:
                    raise ValueError("%s[%d]/%s: %r cannot be kept (%s)" % (entry["path"], j + 1, rest, text, exc))
    for j in range(used, entry["capacity"]):
        here = start + j * stride
        if entry["fill"]["kind"] == "fields":     # each field of an empty slot as the converter fills it
            for rest, (at, hexed) in entry["fill"]["fields"].items():
                buffer[here + at:here + at + len(hexed) // 2] = bytes.fromhex(hexed)
        elif entry["fill"]["kind"] != "last":
            raise Unknown("%s: empty slots of a kind fttune does not know" % entry["path"])
        elif j == 0:
            raise ValueError("%s needs at least one item" % entry["path"])
        else:
            buffer[here:here + stride] = buffer[here - stride:here]
    if entry.get("count"):
        first, width = entry["count"]
        buffer[first:first + width] = used.to_bytes(width, "big")


def _encode_block(lay, block, values, refuse_inexact=True):
    buffer = bytearray(lay.blocks[block])
    for entry in lay.lists:
        if entry["block"] == block:
            _encode_list(lay, entry, buffer, values)
    for path, (_, where, number) in lay.by_block.get(block, ()):
        entry = lay.settings[path]
        if entry.get("keyed"):
            continue                            # its list puts it in
        text = _text_of(lay, values, path)
        if not entry.get("exact", True):
            if text == lay.base_values().get(path) or not refuse_inexact:
                continue                        # the bytes of the tune probed stand: they are the converter's for it
            raise Unknown("%s: map format %d keeps it in a way fttune does not reproduce exactly" % (path, lay.compat))
        codec = lay.codecs[number]
        if codec["k"] == "case":
            codec = codec["cases"].get(_text_of(lay, values, codec["by"]))
            if codec is None:
                raise Unknown("%s: how map format %d keeps it with %s at %s is not known"
                              % (path, lay.compat, lay.codecs[number]["by"], _text_of(lay, values, lay.codecs[number]["by"])))
        try:
            encode_value(codec, text, entry["type"], lay.types, buffer, where)
        except (ValueError, UnicodeError, OverflowError) as exc:
            raise ValueError("%s: %r cannot be kept in map format %d (%s)" % (path, text, lay.compat, exc))
    return bytes(buffer)


def blocks_of(tune, compat=None, every=True):
    """{block: bytes}: the converter's own blocks for a MapFile (every one it has, aliases too, unless not
    ``every``: then those an ECU holds), tables included. Unknown, ValueError as encode."""
    lay = _load(compat or tune.compat)
    return _blocks(lay, tune, every)


def _blocks(lay, tune, every=True):
    values = _values(tune)
    wanted = sorted(lay.blocks) if every else sorted({p[0] for p in lay.pieces.values() if p[0] in lay.blocks})
    found = {block: _encode_block(lay, block, values) for block in wanted}
    kinds = catalog.tables(lay.compat)
    for parameter in lay.tables:
        if parameter not in kinds:
            raise Unknown("map format %d has table %d and fttune does not know it" % (lay.compat, parameter))
        found[parameter] = tables.encode(tables.from_xml(kinds[parameter], tune._root.find(kinds[parameter].path)))
    return found


def encode(tune, compat=None):
    """{parameter: bytes}: what an ECU of the format holds for a MapFile, its settings and tables, each parameter as
    the ECU holds it (one block of the converter's may be held as two parameters). Unknown if there is no checked
    layout for the format or the tune holds a setting it does not reproduce; ValueError naming the setting where a
    value does not fit (the converter's own conversions are not imitated outside the range of a field)."""
    lay = _load(compat or tune.compat)
    found = _blocks(lay, tune, every=False)
    held = {}
    for parameter in lay.write_order:
        block, first, size = lay.pieces[parameter]
        held[parameter] = found[block] if size is None else found[block][first:first + size]
    return held


def _whole(lay, held):
    """The converter's blocks from parameters as an ECU holds them. A block of settings with any piece of it missing
    is left out (decode keeps the fresh tune's values for it); a table missing is Unknown."""
    blocks, lacking = {}, set()
    for parameter in lay.read_order:
        block, first, size = lay.pieces[parameter]
        data = held.get(parameter)
        if data is None:
            if block not in lay.blocks:
                raise Unknown("an ECU of map format %d holds parameter %d, and it is not among those given"
                              % (lay.compat, parameter))
            lacking.add(block)
            continue
        blocks.setdefault(block, {})[first] = bytes(data)
    return {block: b"".join(part for _, part in sorted(parts.items())) for block, parts in blocks.items()
            if block not in lacking}


def decode(compat, held, header=None):
    """A MapFile: the tune in ``held`` ({parameter: bytes}, as an ECU holds them) as FuelTech's converter makes it,
    and nothing after. ``header`` may say "product_id", "product_var", "firmware" and "name". The settings an ECU
    does not hold have the values of a fresh tune; those fttune does not reproduce exactly are listed in the
    result's ``unread`` and are not to be taken as read. A block of settings ``held`` lacks (any piece of it) keeps
    the fresh tune's values, and its settings are in ``unread`` too; a table it lacks is Unknown. A block of settings
    given longer than the format's is read as far as the format goes, as the converter reads it; the result's
    ``longer`` says which and by how many bytes ({block: bytes}). One given shorter is Unknown."""
    lay = _load(compat)
    return _decode(lay, held, header)


def _decode(lay, held, header=None, blocks=None):
    blocks = blocks if blocks is not None else _whole(lay, held)
    root = ET.fromstring(lay.template())
    places = _places(root)
    header = header or {}
    for tag, key in (("Versao_COMPAT", None), ("ProductID", "product_id"), ("ProductVar", "product_var"),
                     ("Versao_GERAL", "firmware"), ("Name", "name")):
        node = root.find(tag)
        if node is not None:
            node.text = str(lay.compat) if key is None else str(header[key]) if key in header else node.text
    kinds = catalog.tables(lay.compat)
    order = []
    for parameter in lay.read_order:
        block = lay.pieces[parameter][0]
        if block not in order:
            order.append(block)
    unread = set(p for p, e in lay.settings.items() if not e.get("exact", True)) | set(lay.data.get("decoded_only", ()))
    refused = set(lay.data.get("setdata_refuses", ()))     # blocks the converter's SetData throws on: not read
    unread |= {p for p, e in lay.settings.items() if any(f[0] in refused for f in e["fields"])}
    longer = {}                                             # block -> how many bytes more the ECU gave than the format's
    for block in order:
        if block not in blocks:                     # not given: its settings stay as the fresh tune has them
            unread |= {p for p, e in lay.settings.items() if any(f[0] == block for f in e["fields"])}
            unread |= {p for p in places for entry in lay.lists if entry["block"] == block
                       and p.startswith(entry["path"] + "/")}
            for entry in lay.lists:                 # and its lists, which the template holds filled to the brim
                if entry["block"] == block and entry.get("kind") != "keyed":
                    _as_fresh(lay, root, entry["path"])
            continue
        data = blocks[block]
        if block in refused:
            continue
        if block in lay.blocks:
            size = len(lay.blocks[block])
            grown = any(l["block"] == block and l.get("grows") for l in lay.lists) and len(data) > size
            if len(data) < size:
                raise Unknown("block %d of map format %d has %d bytes, not %d" % (block, lay.compat, len(data), size))
            if len(data) > size and not grown:
                # An ECU may keep a block longer than FuelTech's converter for its map format knows (an FT550 on
                # firmware 5.31, map format 182: four bytes more of 296, ten more of 856). The converter reads its own
                # fields one after the other and never looks at what follows them, so that is not read here either.
                # A block held in several parameters is another matter: which of them is the longer one is not known.
                if sum(1 for piece in lay.pieces.values() if piece[0] == block) != 1:
                    raise Unknown("block %d of map format %d has %d bytes, not %d" % (block, lay.compat, len(data), size))
                longer[block] = len(data) - size
                data = data[:size]
            later = []
            for path, (_, where, number) in lay.by_block.get(block, ()):
                codec = lay.codecs[number]
                if codec["k"] == "case":
                    later.append((path, where, codec))
                    continue
                if codec.get("read") is False or path in unread:
                    continue
                node = places.get(path)
                if node is None:
                    continue
                entry = lay.settings[path]
                node.text = decode_value(codec, data, where, entry["type"], lay.types, node.text or "")
            for path, where, codec in later:            # kept as another setting says: that one is read by now
                node, by = places.get(path), places.get(codec["by"])
                inner = codec["cases"].get(by.text if by is not None else None)
                if node is None or path in unread:
                    continue
                if inner is None:
                    raise Unknown("%s: how map format %d reads it with %s at %s is not known"
                                  % (path, lay.compat, codec["by"], by.text if by is not None else None))
                if inner.get("read") is not False:
                    node.text = decode_value(inner, data, where, lay.settings[path]["type"], lay.types, node.text or "")
            for entry in lay.lists:
                # a list the converter's SetData reads at all (in some formats it leaves FT Manager's channel
                # settings as a fresh tune has them)
                if entry["block"] == block and entry.get("kind") != "keyed" and any(
                        codec.get("read") is not False for inner in entry["fields"].values() for _, _, codec in inner["fields"]):
                    _decode_list(lay, entry, root, places, data)
        elif block in kinds:
            table = tables.decode(kinds[block], data)
            if table.rows and table.columns:
                _put_table(root, kinds[block], table)
            else:                       # as FT Manager's FixEmptyTables leaves an empty one: as in a fresh tune
                _put_fresh_table(lay, root, kinds[block])
    # a MapFile made as for a tune file, then given the tree already built (writing it out and reading it in again
    # would take as long as all the rest)
    tune = mapfile.MapFile("map format %d" % lay.compat, text=b"<Adjust/>")
    tune._root = root
    tune.fields = {child.tag: (child.text or "").strip() for child in root if len(child) == 0}
    tune.unread = unread
    tune.longer = longer
    return tune


def _as_fresh(lay, root, path):
    """Make a list of the tune being decoded what a fresh tune has there: the template holds every list with as many
    items as it can have, to be decoded into, where FuelTech's converter, given nothing for the list's block, leaves
    the list as a new tune has it (the log channels' settings: none)."""
    node, fresh_node = root.find(path), fresh(lay.compat)._root.find(path)
    if node is None or fresh_node is None:
        return
    for child in list(node):
        node.remove(child)
    node.text = fresh_node.text
    for child in fresh_node:
        node.append(copy.deepcopy(child))


def _decode_list(lay, entry, root, places, data):
    """A list's items from a block, into the tune's XML (``places`` is brought up to date)."""
    node = root.find(entry["path"])
    if node is None:
        return
    start, stride = entry["start"], entry["stride"]
    count = entry.get("count")
    if count:
        number = min(int.from_bytes(data[count[0]:count[0] + count[1]], "big"), entry["capacity"])
    elif entry.get("count_setting"):
        number = int(places[entry["count_setting"]].text)
        room = max(entry["capacity"], (len(data) - start) // stride) if entry.get("grows") else entry["capacity"]
        if not 0 <= number <= room:
            raise ValueError("%s says %d items, and the block has room for %d" % (entry["count_setting"], number, room))
    else:
        number = None                               # as many as the tune has: the items are read in place
    defaults = entry.get("defaults", {})
    values = {path: n.text for path, n in places.items()}
    if number is None:
        items = [child for child in node if child.tag == entry["item"]]
    else:
        for child in [c for c in node if c.tag == entry["item"]]:
            node.remove(child)
        items = []
        for j in range(number):
            item = ET.SubElement(node, entry["item"])
            for rest, text in entry.get("default_order", []):
                parent = item
                for step in rest.split("/")[:-1]:
                    found = parent.find(step)
                    parent = found if found is not None else ET.SubElement(parent, step)
                ET.SubElement(parent, rest.split("/")[-1]).text = text
            items.append(item)
    for j, item in enumerate(items):
        here = start + j * stride
        decoded = {}
        for rest, inner in entry["fields"].items():
            target = item.find(rest)
            if target is None:
                continue
            for _, where, codec in inner["fields"]:
                if rest in entry.get("scaled", ()):
                    continue
                if codec.get("read") is False:
                    continue
                current = defaults.get(rest, target.text or "") if number is not None else target.text or ""
                target.text = decode_value(codec, data, _shifted(where, here), inner["type"], lay.types, current)
            decoded[rest] = target.text
        for rest in entry.get("scaled", ()):
            target = item.find(rest)
            inner = entry["fields"][rest]
            if target is None or not inner["fields"]:
                continue
            _, dec = _scale(lay, entry, decoded.get(entry["key"]), values)
            where = _shifted(inner["fields"][0][1], here)
            raw = int.from_bytes(data[where[0]:where[0] + where[1]], "big", signed=True)
            target.text = int_to_text({"d": dec}, raw, inner["type"])
    if number is not None:
        prefix = entry["path"] + "/" + entry["item"]
        for path in [p for p in places if p.startswith(prefix)]:
            del places[path]
        for j, item in enumerate(items):
            for path, leaf in _places_under(item, "%s%s" % (prefix, "[%d]" % (j + 1) if j else "")).items():
                places[path] = leaf


def _places_under(node, place):
    found = {}

    def walk(n, p):
        if len(n) == 0:
            found[p] = n
            return
        counts = {}
        for child in n:
            counts[child.tag] = counts.get(child.tag, 0) + 1
            walk(child, p + "/" + child.tag + ("[%d]" % counts[child.tag] if counts[child.tag] > 1 else ""))

    walk(node, place)
    return found


def _places(root):
    found = {}

    def walk(node, place):
        if len(node) == 0:
            found[place] = node
            return
        if node.find("Linhas") is not None:                # a table (a linearisation's Tabela is a list)
            return
        counts = {}
        for child in node:
            counts[child.tag] = counts.get(child.tag, 0) + 1
            number = counts[child.tag]
            walk(child, (place + "/" if place else "") + child.tag + ("[%d]" % number if number > 1 else ""))

    for child in root:
        walk(child, child.tag)
    return found


def _put_table(root, kind, table):
    node = root.find(kind.path)
    if node is None or (not table.rows and not table.columns):
        return                                  # an empty table: the converter's fresh one stands
    for child in list(node):
        node.remove(child)
    number = lambda parent, value: _element(parent, "double", xml_number(value, "Double"))
    rows, columns, cells = ET.SubElement(node, "Linhas"), ET.SubElement(node, "Colunas"), ET.SubElement(node, "Tabela")
    for value in table.rows:
        number(rows, value)
    for value in table.columns:
        number(columns, value)
    for row, line in zip(table.rows, table.cells):
        item = ET.SubElement(cells, "Item")
        number(ET.SubElement(item, "Key"), row)
        inner = ET.SubElement(ET.SubElement(item, "Value"), "SerializableDictionaryOfDoubleDouble")
        for column, value in zip(table.columns, line):
            cell = ET.SubElement(inner, "Item")
            number(ET.SubElement(cell, "Key"), column)
            number(ET.SubElement(cell, "Value"), value)


def _put_fresh_table(lay, root, kind):
    kept = lay.data.get("fresh_tables", {}).get(str(kind.parameter))
    if kept is not None:
        fresh = ET.fromstring(kept)
    else:
        if getattr(lay, "_fresh_root", None) is None:              # read once for every decode of the format
            lay._fresh_root = ET.fromstring(gzip.decompress(base64.b64decode(lay.data["fresh"])))
        fresh = lay._fresh_root.find(kind.path)
    node = root.find(kind.path)
    if fresh is None or node is None:
        return
    for child in list(node):
        node.remove(child)
    for child in fresh:
        node.append(copy.deepcopy(child))


def _element(parent, tag, text):
    node = ET.SubElement(parent, tag)
    node.text = text
    return node


def setting_bytes(compat, before, after):
    """What changing a tune from ``before`` to ``after`` changes in an ECU's memory, by the converter's blocks:
    {parameter: ({position: byte before}, {position: byte after})}, as sending.setting_bytes gives it. ``before`` is
    a MapFile or a tune file's bytes; ``after`` too, or {place: text} of the settings changed. Only settings are
    compared (tables: tables.patch). Unknown where a changed setting is not reproduced exactly; ValueError where a
    value does not fit or a block would change its size."""
    lay = _load(compat)
    if isinstance(before, (bytes, bytearray)):
        before = mapfile.MapFile("before", data=bytes(before))
    old = _values(before)
    if isinstance(after, dict):
        new = dict(old)
        for path, text in after.items():
            path = canonical(path)
            if path not in old:
                raise Unknown("the tune has no setting %s" % path)
            new[path] = str(text)
    else:
        if isinstance(after, (bytes, bytearray)):
            after = mapfile.MapFile("after", data=bytes(after))
        new = _values(after)
    changed = [p for p in set(old) | set(new) if old.get(p) != new.get(p)]
    touched = set()
    for path in changed:
        entry = lay.settings.get(path)
        if entry is None:
            listed = [l for l in lay.lists if path.startswith(l["path"] + "/")]
            if listed:
                found = lay._in_list(path)
                if found is not None and found[2].get("doubt"):
                    raise Unknown("%s: map format %d keeps it in a way fttune does not reproduce exactly" % (path, lay.compat))
                touched.update(l["block"] for l in listed)     # an item of a list (or the list's length) changed
            continue                                # else a setting the ECU does not keep
        if not entry.get("exact", True):
            raise Unknown("%s: map format %d keeps it in a way fttune does not reproduce exactly, so it is not changed"
                          % (path, lay.compat))
        touched.update(field[0] for field in entry["fields"])
        touched.update(entry.get("also", ()))
    result = {}
    for block in sorted(touched):
        a, b = _encode_block(lay, block, old), _encode_block(lay, block, new)
        if len(a) != len(b):
            raise ValueError("the change would alter the size of block %d" % block)
        at = [i for i in range(len(a)) if a[i] != b[i]]
        if at:
            result[block] = ({i: a[i] for i in at}, {i: b[i] for i in at})
    return result


def fresh(compat):
    """A MapFile: a tune of this map format as FuelTech's code makes a fresh one (its converter given no parameters):
    FT Manager's starting value of every setting and table. It is there for a format whose layout did not pass its
    checks too. Unknown if there is no layout for the format."""
    lay = _load(compat, checked=False)
    text = gzip.decompress(base64.b64decode(lay.data["fresh"]))
    return mapfile.MapFile("a fresh tune of map format %d" % lay.compat, text=b'<?xml version="1.0"?>\n' + text)


def _setting_from(lay, blocks, path, values):
    """The text one setting gets from the converter's blocks (the others' texts in ``values``), as decode gives it;
    None where no block it is read from is given."""
    path = canonical(path)
    entry = lay.settings.get(path)
    text = values.get(path)
    if entry is not None:
        order = []
        for parameter in lay.read_order:
            if lay.pieces[parameter][0] not in order:
                order.append(lay.pieces[parameter][0])
        for block in order:
            for block_, where, number in entry["fields"]:
                if block_ != block or block not in blocks:
                    continue
                codec = lay.codecs[number]
                if codec["k"] == "case":
                    codec = codec["cases"].get(values.get(codec["by"]))
                    if codec is None:
                        raise Unknown(path)
                if codec.get("read") is False:
                    continue
                text = decode_value(codec, blocks[block], where, entry["type"], lay.types, text or "")
        return text
    found = lay._in_list(path)
    if found is None:
        return text
    entry, number, inner = found
    data = blocks.get(entry["block"])
    if data is None:
        return text
    count = entry.get("count")
    if count:
        held = min(int.from_bytes(data[count[0]:count[0] + count[1]], "big"), entry["capacity"])
    elif entry.get("count_setting"):
        held = int(_setting_from(lay, blocks, entry["count_setting"], values) or 0)
    else:
        held = entry.get("capacity", number + 1)
    if number >= held:
        return None                             # the list read back is shorter: there is no such item
    here = entry["start"] + number * entry["stride"]
    rest = path.split("/")[-1] if "/" not in path[len(entry["path"]) + len(entry["item"]) + 1:] else None
    rest = re.match(re.escape(entry["path"] + "/" + entry["item"]) + r"(?:\[\d+\])?/(.+)$", path).group(1)
    if rest in entry.get("scaled", ()):
        key_path = path[:len(path) - len(rest)] + entry["key"]
        channel = _setting_from(lay, blocks, key_path, values)
        _, dec = _scale(lay, entry, channel, values)
        where = _shifted(inner["fields"][0][1], here)
        return int_to_text({"d": dec}, int.from_bytes(data[where[0]:where[0] + 2], "big", signed=True), inner["type"])
    for _, where, codec in inner["fields"]:
        if codec.get("read") is not False:
            text = decode_value(codec, data, _shifted(where, here), inner["type"], lay.types, text or "")
    return text
