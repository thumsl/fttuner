"""Reader for .NET "binary formatter" streams, as far as FT Manager's log files need it.

FT Manager saves a log by handing its log object to .NET's BinaryFormatter. Microsoft documents
the format ([MS-NRBF], ".NET Remoting: Binary Format Data Structure"). This turns such a stream
into plain Python values:

    an object          Obj: its class name and its members by name
    List<T>            a list (or an array of numbers) of the items it holds
    an enum            its number
    an array of bytes  bytes
    an array of numbers  array.array

It only reads data. Nothing named in the stream is looked up, created or run.
"""
import array
import struct
import sys

# record types
_HEADER, _CLASS_WITH_ID, _SYSTEM_CLASS, _CLASS, _SYSTEM_CLASS_TYPED, _CLASS_TYPED = 0, 1, 2, 3, 4, 5
_STRING, _ARRAY, _PRIMITIVE_TYPED, _REFERENCE, _NULL, _END, _LIBRARY = 6, 7, 8, 9, 10, 11, 12
_NULLS_256, _NULLS, _ARRAY_OF_PRIMITIVES, _ARRAY_OF_OBJECTS, _ARRAY_OF_STRINGS = 13, 14, 15, 16, 17

# how a member's type is given (BinaryTypeEnumeration)
_T_PRIMITIVE, _T_STRING, _T_OBJECT, _T_SYSTEM_CLASS, _T_CLASS, _T_OBJECTS, _T_STRINGS, _T_PRIMITIVES = range(8)

# PrimitiveTypeEnumeration -> (struct format, size)
_PRIMITIVES = {1: ("<?", 1), 2: ("<B", 1), 6: ("<d", 8), 7: ("<h", 2), 8: ("<i", 4), 9: ("<q", 8), 10: ("<b", 1),
               11: ("<f", 4), 12: ("<q", 8), 13: ("<q", 8), 14: ("<H", 2), 15: ("<I", 4), 16: ("<Q", 8)}
_ARRAY_CODES = {6: "d", 7: "h", 8: "i", 9: "q", 10: "b", 11: "f", 14: "H", 15: "I", 16: "Q"}
_CHAR, _DECIMAL, _NULL_TYPE, _STRING_TYPE = 3, 5, 17, 18

_LIST = "System.Collections.Generic.List`1[["


class Obj:
    """An object from the stream: the name of its class and its members."""

    __slots__ = ("class_name", "members")

    def __init__(self, class_name):
        self.class_name, self.members = class_name, {}

    def __getitem__(self, name):
        return self.members[name]

    def __contains__(self, name):
        return name in self.members

    def get(self, name, default=None):
        return self.members.get(name, default)

    def __repr__(self):
        return "<%s: %s>" % (self.class_name, ", ".join(self.members))


class _Ref:
    __slots__ = ("id",)

    def __init__(self, object_id):
        self.id = object_id


class _Nulls:
    __slots__ = ("count",)

    def __init__(self, count):
        self.count = count


_STOP = object()


def _member_name(name):
    """'<Channels>k__BackingField' is how the compiler names what the code calls Channels."""
    if name.startswith("<") and name.endswith(">k__BackingField"):
        return name[1:-len(">k__BackingField")]
    return name


class _Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.at = 0
        self.objects = {}
        self.classes = {}               # id of the first object of a class -> (name, members, kinds, details)

    # ---- the small pieces --------------------------------------------------------------------------

    def take(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise ValueError("the stream ends in the middle of a value (at byte %d of %d)" % (self.at, len(self.data)))
        piece = self.data[self.at:self.at + count]
        self.at += count
        return piece

    def byte(self):
        return self.take(1)[0]

    def int32(self):
        return struct.unpack("<i", self.take(4))[0]

    def text(self):
        length, shift = 0, 0
        while True:                     # the length comes seven bits at a time, lowest first
            part = self.byte()
            length |= (part & 0x7F) << shift
            if not part & 0x80:
                break
            shift += 7
            if shift > 35:
                raise ValueError("a text length in the stream is not a valid one")
        return bytes(self.take(length)).decode("utf-8", "replace")

    def primitive(self, kind):
        if kind in _PRIMITIVES:
            form, size = _PRIMITIVES[kind]
            return struct.unpack(form, self.take(size))[0]
        if kind in (_DECIMAL, _STRING_TYPE):
            return self.text()
        if kind == _CHAR:
            first = self.byte()
            more = 0 if first < 0x80 else 1 if first < 0xE0 else 2 if first < 0xF0 else 3
            return (bytes([first]) + bytes(self.take(more))).decode("utf-8", "replace")
        if kind == _NULL_TYPE:
            return None
        raise ValueError("the stream uses a kind of value this reader does not know (%d)" % kind)

    def primitives(self, kind, count):
        if kind == 2:
            return bytes(self.take(count))
        if kind in _ARRAY_CODES:
            values = array.array(_ARRAY_CODES[kind])
            if values.itemsize != _PRIMITIVES[kind][1]:
                return [self.primitive(kind) for _ in range(count)]
            values.frombytes(self.take(count * values.itemsize))
            if sys.byteorder != "little":
                values.byteswap()
            return values
        return [self.primitive(kind) for _ in range(count)]

    # ---- classes -----------------------------------------------------------------------------------

    def type_details(self, kinds):
        details = []
        for kind in kinds:
            if kind in (_T_PRIMITIVE, _T_PRIMITIVES):
                details.append(self.byte())
            elif kind == _T_SYSTEM_CLASS:
                details.append(self.text())
            elif kind == _T_CLASS:
                details.append((self.text(), self.int32()))
            elif kind in (_T_STRING, _T_OBJECT, _T_OBJECTS, _T_STRINGS):
                details.append(None)
            else:
                raise ValueError("the stream describes a member in a way this reader does not know (%d)" % kind)
        return details

    def described_class(self, with_library):
        object_id, name = self.int32(), self.text()
        members = [self.text() for _ in range(self.int32())]
        kinds = list(self.take(len(members)))
        details = self.type_details(kinds)
        if with_library:
            self.int32()
        self.classes[object_id] = (name, [_member_name(m) for m in members], kinds, details)
        return self.instance(object_id, object_id)

    def instance(self, object_id, class_id):
        if class_id not in self.classes:
            raise ValueError("the stream refers to a class it never described (%d)" % class_id)
        name, members, kinds, details = self.classes[class_id]
        made = Obj(name)
        self.objects[object_id] = made
        for member, kind, detail in zip(members, kinds, details):
            made.members[member] = self.primitive(detail) if kind == _T_PRIMITIVE else self.value()
        return made

    # ---- records -----------------------------------------------------------------------------------

    def items(self, count, kind=_T_OBJECT, detail=None):
        if kind == _T_PRIMITIVE:
            return self.primitives(detail, count)
        found = []
        while len(found) < count:
            item = self.record()
            if item is _STOP:
                raise ValueError("the stream ends in the middle of an array")
            if isinstance(item, _Nulls):
                found.extend([None] * item.count)
            else:
                found.append(item)
        if len(found) != count:
            raise ValueError("an array in the stream holds more than it says")
        return found

    def value(self):
        """One member or array item: whatever the next record stands for."""
        found = self.record()
        if found is _STOP:
            raise ValueError("the stream ends in the middle of an object")
        return None if isinstance(found, _Nulls) else found

    def record(self):
        while True:
            kind = self.byte()
            if kind == _LIBRARY:        # says which program library the classes after it are from; not needed
                self.int32()
                self.text()
                continue
            break
        if kind == _CLASS_TYPED:
            return self.described_class(with_library=True)
        if kind == _SYSTEM_CLASS_TYPED:
            return self.described_class(with_library=False)
        if kind == _CLASS_WITH_ID:
            object_id, class_id = self.int32(), self.int32()
            return self.instance(object_id, class_id)
        if kind == _STRING:
            object_id = self.int32()
            self.objects[object_id] = self.text()
            return self.objects[object_id]
        if kind == _REFERENCE:
            return _Ref(self.int32())
        if kind == _NULL:
            return _Nulls(1)
        if kind == _NULLS_256:
            return _Nulls(self.byte())
        if kind == _NULLS:
            return _Nulls(self.int32())
        if kind == _PRIMITIVE_TYPED:
            return self.primitive(self.byte())
        if kind == _ARRAY_OF_PRIMITIVES:
            object_id, count = self.int32(), self.int32()
            self.objects[object_id] = self.primitives(self.byte(), count)
            return self.objects[object_id]
        if kind in (_ARRAY_OF_OBJECTS, _ARRAY_OF_STRINGS):
            object_id, count = self.int32(), self.int32()
            self.objects[object_id] = made = []
            made.extend(self.items(count))
            return made
        if kind == _ARRAY:
            object_id, shape, rank = self.int32(), self.byte(), self.int32()
            total = 1
            for _ in range(rank):
                total *= self.int32()
            if shape in (3, 4, 5):      # arrays that do not start at index 0 say where they start
                self.take(4 * rank)
            item_kind = self.byte()
            detail = self.type_details([item_kind])[0]
            self.objects[object_id] = made = []
            items = self.items(total, _T_PRIMITIVE if item_kind == _T_PRIMITIVE else _T_OBJECT, detail)
            if isinstance(items, list):
                made.extend(items)
            else:
                self.objects[object_id] = made = items
            return made
        if kind == _END:
            return _STOP
        if kind in (_SYSTEM_CLASS, _CLASS):
            raise ValueError("the stream holds an object without saying what its members are; that cannot be read safely")
        raise ValueError("the stream holds a record this reader does not know (%d, at byte %d)" % (kind, self.at - 1))


def _plain(value, objects, done):
    """Follow references, and turn the wrappers .NET adds (lists, enums) into the plain thing."""
    while isinstance(value, _Ref):
        if value.id not in objects:
            raise ValueError("the stream refers to an object it does not contain (%d)" % value.id)
        value = objects[value.id]
    if isinstance(value, (Obj, list)):
        key = id(value)
        if key in done:
            return done[key]
        if isinstance(value, list):
            done[key] = value
            for index, item in enumerate(value):
                value[index] = _plain(item, objects, done)
            return value
        if list(value.members) == ["value__"]:
            done[key] = value.members["value__"]
            return done[key]
        if value.class_name.startswith(_LIST) and "_items" in value.members and "_size" in value.members:
            items = _plain(value.members["_items"], objects, done)
            done[key] = result = items[:value.members["_size"]] if items is not None else []
            return result
        done[key] = value
        for name, member in value.members.items():
            value.members[name] = _plain(member, objects, done)
    return value


def load(data):
    """The object a binary-formatter stream holds, as plain Python values."""
    reader = _Reader(data)
    if len(reader.data) < 17 or reader.byte() != _HEADER:
        raise ValueError("this is not a .NET binary-formatter stream")
    root_id = reader.int32()
    reader.take(12)                     # header id and the format's version, 1.0
    while reader.record() is not _STOP:
        pass
    if root_id not in reader.objects:
        raise ValueError("the stream does not contain the object it says it is about")
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(limit, 20000))        # objects inside objects inside objects
    try:
        return _plain(reader.objects[root_id], reader.objects, {})
    finally:
        sys.setrecursionlimit(limit)
