"""FuelTech map files (.ftm): what FT Manager saves a tune as.

A map file is an XML document holding every table and setting of one map in plain numbers (FT
Manager writes it with .NET's XmlSerializer from its Adjust object). It comes in three wrappings:
bare XML, gzip, and the one newer FT Manager versions save (ProcessFile): the gzip-compressed XML,
AES-encrypted with a key that every such file names itself, followed by the parts its owner locked
with a password, and a trailer. That wrapping is not a password protection: FT Manager opens it
without asking for anything. Tests compare what is read here with FuelTech's own loader.
"""
import contextlib
import copy
import gc
import gzip
import hashlib
import threading
import xml.etree.ElementTree as ET

from . import aes, catalog
from .i18n import later, said, tr
from .tables import Table, from_xml

# ProcessFile.ID1: the mark near the end of a wrapped file; the key is its SHA-256 (AES128.Decrypt's fixed IV below)
_WRAPPED_MARK = bytes([47, 110, 199, 58, 144, 140, 246, 170, 99, 123, 149, 245, 155, 203, 243, 78])
_IV = bytes([107, 69, 49, 40, 105, 72, 49, 35, 102, 68, 50, 64, 98, 66, 50, 43])


def _unwrap(raw, path):
    """The map out of a wrapped file: [map, encrypted][locked parts, n bytes][mark, 16][check block, 16][n, 4 bytes]."""
    locked = int.from_bytes(raw[-4:], "little")
    body = raw[:len(raw) - locked - 36]
    try:
        plain = aes.decrypt_cbc(body, hashlib.sha256(_WRAPPED_MARK).digest(), _IV)
    except ValueError:
        raise ValueError(later(lambda: tr("%s is not a readable map file") % said(path)))
    return gzip.decompress(plain) if plain[:2] == b"\x1f\x8b" else plain


_PAUSE = threading.Lock()
_paused = [0, False]            # how many are inside no_collection, and whether the collector was on before the first


@contextlib.contextmanager
def no_collection():
    """Python's garbage collector paused while a tune is copied or converted, and put back as it was afterwards.
    Copying a tune makes some 460,000 objects, which set off full collections; an XML tree has no cycles for them
    to find. Nested and from several threads at once, the collector is put back when the last one leaves."""
    with _PAUSE:
        if _paused[0] == 0:
            _paused[1] = gc.isenabled()
            gc.disable()
        _paused[0] += 1
    try:
        yield
    finally:
        with _PAUSE:
            _paused[0] -= 1
            if _paused[0] == 0 and _paused[1]:
                gc.enable()


class MapFile:
    # True: the tune is as FT Manager's loader leaves it (tidy.on_load gave it, or it was read out of an ECU and
    # on_load would leave it as it is), so it is not loaded again (sending.loaded)
    as_loaded = False

    def __init__(self, path, text=None, data=None, root=None):
        """The map in the file at ``path``. Given ``data`` (a file's bytes) or ``text`` (its XML), the map in
        those; ``path`` then only names it. Given ``root`` (an XML tree, which the map then is: it is not copied),
        the map that tree is, without writing it out and reading it in again. Why a map cannot be read is kept for
        later (i18n.later): an ECU's tune is read in a thread of the session's own."""
        if root is not None:
            self._root = root
        else:
            self._root = self._parsed(path, text, data)
        if self._root.tag != "Adjust":
            raise ValueError(later(lambda: tr("%s is not a FuelTech map file") % said(path)))
        self.path = path
        self.fields = {child.tag: (child.text or "").strip() for child in self._root if len(child) == 0}
        self._tables = {}               # parameter -> Table, read when first asked for
        self._leaves = None             # place -> a setting's text, made when first asked for (see setting)
        self.stamp = 0                  # goes up whenever a setting of this tune is changed in place (edit.Draft does)

    def copy(self):
        """A map of its own with this one's tree copied (the collector paused: see no_collection), as loaded as this."""
        with no_collection():
            made = MapFile(self.path, root=copy.deepcopy(self._root))
        made.as_loaded = self.as_loaded
        return made

    @staticmethod
    def _parsed(path, text, data):
        if text is None:
            raw = data
            if raw is None:
                with open(path, "rb") as fh:
                    raw = fh.read()
            if raw[:2] == b"\x1f\x8b":
                text = gzip.decompress(raw)
            elif raw[:5] == b"<?xml":
                text = raw
            elif raw[-36:-20] == _WRAPPED_MARK and len(raw) > 36:
                text = _unwrap(raw, path)
            else:
                raise ValueError(later(lambda: tr("%s is not a FuelTech map file") % said(path)))
        try:
            return ET.fromstring(text)
        except ET.ParseError as exc:
            raise ValueError(later(lambda detail=str(exc): tr("%s is not a readable map file (%s)") % (said(path), detail)))

    def _number(self, name, default=0):
        try:
            return int(self.fields.get(name, default))
        except ValueError:
            return default

    @property
    def name(self):
        return self.fields.get("Name", "")

    @property
    def product_id(self):
        return self._number("ProductID")

    @property
    def compat(self):
        return self._number("Versao_COMPAT")

    @property
    def firmware_version(self):
        return self._number("Versao_GERAL")

    def setting(self, path):
        """One stored setting by its place in the file, such as "Config/IdleFlags/IdleEnabled"; None if there is none."""
        if "[" in path or "*" in path or "." in path:       # not a plain place: looked for the slow way
            node = self._root.find(path)
            return (node.text or "").strip() if node is not None and len(node) == 0 else None
        if self._leaves is None:
            self._leaves = self._index()
        return self._leaves.get(path)

    def _index(self):
        """{place: text} of every plain setting: looking one up in the file itself walks thousands of its neighbours.
        Where a place names several things, the first counts, as it does when the file is searched. Tables are
        left out. Whoever changes a setting's text sets ``_leaves`` to None."""
        found, inside = {}, set()               # inside: places that hold other things, which are no settings
        stack = [(child, child.tag) for child in reversed(self._root)]
        while stack:
            node, place = stack.pop()
            if len(node) == 0:
                if place not in found and place not in inside:
                    found[place] = (node.text or "").strip()
                continue
            if place not in found and place not in inside:
                inside.add(place)
            if node.find("Tabela") is not None or node.find("Linhas") is not None:
                continue
            stack.extend((child, place + "/" + child.tag) for child in reversed(node))
        return found

    def settings_under(self, group, wanted):
        """(place, value) of every plain setting inside those children of ``group`` whose name ``wanted`` accepts.

        A place reads "Child/Inner/Name" (without the group). Tables kept among the settings are left out.
        """
        found = []
        container = self._root.find(group)

        def collect(node, place):
            if len(node) == 0:
                found.append((place, (node.text or "").strip()))
            elif len(node) > 1 and all(len(child) == 0 and child.tag == node[0].tag for child in node):
                values = [(child.text or "").strip() for child in node]         # a list of numbers: one setting
                found.append((place, ", ".join(values[:24]) + (" \u2026" if len(values) > 24 else "")))
            elif node.find("Tabela") is None and node.find("Linhas") is None:
                for child in node:
                    collect(child, place + "/" + child.tag)

        for child in (container if container is not None else []):
            if wanted(child.tag):
                collect(child, child.tag)
        return found

    def every_setting(self):
        """(path, value) of every plain setting of the tune, wherever it is kept: a path reads "Config/Inner/Name",
        as setting() takes it. Tables are left out; a short list of numbers is one setting."""
        found = []

        def collect(node, place):
            if len(node) == 0:
                found.append((place, (node.text or "").strip()))
            elif len(node) > 1 and all(len(child) == 0 and child.tag == node[0].tag for child in node):
                values = [(child.text or "").strip() for child in node]
                found.append((place, ", ".join(values[:24]) + (" \u2026" if len(values) > 24 else "")))
            elif node.find("Tabela") is None and node.find("Linhas") is None:
                seen = set()
                for child in node:
                    if child.tag not in seen:       # of things that repeat (the items of a list), the first
                        seen.add(child.tag)
                        collect(child, place + "/" + child.tag)

        for child in self._root:
            if len(child):
                collect(child, child.tag)
        return found

    def tables(self):
        """Every table this map format has, in the order of their parameter numbers (some may be empty)."""
        return [self.table(parameter) for parameter in catalog.tables(self.compat)]

    def table(self, parameter):
        """One table by its parameter number; None if this map format has no such table."""
        if parameter not in self._tables:
            kind = catalog.tables(self.compat).get(parameter)
            if kind is None:
                return None
            node = self._root.find(kind.path)
            self._tables[parameter] = self._table(kind, node) if node is not None else Table(kind, [], [], [])
        return self._tables[parameter]

    @staticmethod
    def _table(kind, node):
        """A table as the converter takes it to send it (tables.from_xml): a cell kept under a row or column cut to two
        decimals is found there, as what would be sent has it."""
        return from_xml(kind, node)
