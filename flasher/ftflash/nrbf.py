"""Read-only decoder for .NET BinaryFormatter streams (MS-NRBF), as far as .ftfw files use it.

This only ever builds plain Python data (dicts, lists, bytes, arrays, numbers, strings).
Nothing named in the stream is looked up, imported or run, so a hostile file can at worst
make it raise NrbfError.
"""
import struct
import sys
from array import array

_PRIMITIVE = {1: "<?", 2: "<B", 6: "<d", 7: "<h", 8: "<i", 9: "<q", 10: "<b", 11: "<f", 12: "<q", 13: "<q",
              14: "<H", 15: "<I", 16: "<Q"}
_ARRAY_CODE = {7: "h", 8: "i", 9: "q", 10: "b", 14: "H", 15: "I", 16: "Q", 6: "d", 11: "f"}

MAX_MEMBERS = 4096


class NrbfError(Exception):
    """The data is not a BinaryFormatter stream this reader understands."""


class Instance(dict):
    """One serialized object: member name -> value, plus the .NET class name."""

    class_name = ""

    def field(self, name, default=None):
        """Value of an auto-property (stored as <Name>k__BackingField) or a plain field."""
        key = "<%s>k__BackingField" % name
        if key in self:
            return self[key]
        return self.get(name, default)


class _Reference:
    __slots__ = ("object_id",)

    def __init__(self, object_id):
        self.object_id = object_id


class _Nulls:
    __slots__ = ("count",)

    def __init__(self, count):
        self.count = count


_END = object()


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0
        self.objects = {}
        self.classes = {}

    def take(self, n):
        if n < 0 or self.pos + n > len(self.data):
            raise NrbfError("stream ends in the middle of a record (offset %d)" % self.pos)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk

    def u8(self):
        return self.take(1)[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def count(self):
        n = self.i32()
        if n < 0:
            raise NrbfError("negative length at offset %d" % self.pos)
        return n

    def string(self):
        length = shift = 0
        while True:
            byte = self.u8()
            length |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
            if shift > 35:
                raise NrbfError("bad string length at offset %d" % self.pos)
        try:
            return self.take(length).decode("utf-8")
        except UnicodeDecodeError:
            raise NrbfError("string is not valid UTF-8 at offset %d" % self.pos)

    def primitive(self, kind):
        fmt = _PRIMITIVE.get(kind)
        if fmt:
            return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]
        if kind in (5, 18):                 # Decimal, String
            return self.string()
        if kind == 3:                       # Char: one UTF-8 encoded character
            first = self.u8()
            extra = 0 if first < 0x80 else 1 if first < 0xE0 else 2 if first < 0xF0 else 3
            return (bytes([first]) + self.take(extra)).decode("utf-8", "replace")
        raise NrbfError("unsupported primitive type %d" % kind)

    def member_types(self, n):
        kinds = [self.u8() for _ in range(n)]
        types = []
        for kind in kinds:
            if kind in (0, 7):              # Primitive, PrimitiveArray
                types.append((kind, self.u8()))
            elif kind == 3:                 # SystemClass
                types.append((kind, self.string()))
            elif kind == 4:                 # Class
                types.append((kind, (self.string(), self.i32())))
            elif kind in (1, 2, 5, 6):
                types.append((kind, None))
            else:
                raise NrbfError("unsupported member type %d" % kind)
        return types

    def instance(self, object_id, class_name, names, types):
        obj = Instance()
        obj.class_name = class_name
        self.objects[object_id] = obj
        for name, (kind, extra) in zip(names, types):
            obj[name] = self.primitive(extra) if kind == 0 else self.record()
        return obj

    def elements(self, n, read):
        if n > len(self.data):
            raise NrbfError("array of %d elements cannot fit in the stream" % n)
        out = []
        while len(out) < n:
            value = read()
            if isinstance(value, _Nulls):
                out.extend([None] * value.count)
            elif value is _END:
                raise NrbfError("stream ended inside an array")
            else:
                out.append(value)
        if len(out) != n:
            raise NrbfError("array has more elements than declared")
        return out

    def record(self):
        kind = self.u8()
        if kind == 12:                      # BinaryLibrary: precedes the record that needs it
            self.i32()
            self.string()
            return self.record()
        if kind in (4, 5):                  # (System)ClassWithMembersAndTypes
            object_id = self.i32()
            class_name = self.string()
            n = self.count()
            if n > MAX_MEMBERS:
                raise NrbfError("class with %d members" % n)
            names = [self.string() for _ in range(n)]
            types = self.member_types(n)
            if kind == 5:
                self.i32()
            self.classes[object_id] = (class_name, names, types)
            return self.instance(object_id, class_name, names, types)
        if kind == 1:                       # ClassWithId: same class as an earlier object
            object_id = self.i32()
            metadata_id = self.i32()
            if metadata_id not in self.classes:
                raise NrbfError("object refers to an unknown class record")
            self.classes[object_id] = self.classes[metadata_id]
            return self.instance(object_id, *self.classes[metadata_id])
        if kind == 6:                       # BinaryObjectString
            object_id = self.i32()
            value = self.string()
            self.objects[object_id] = value
            return value
        if kind == 9:
            return _Reference(self.i32())
        if kind == 10:
            return None
        if kind == 11:
            return _END
        if kind == 13:
            return _Nulls(self.u8())
        if kind == 14:
            return _Nulls(self.count())
        if kind == 15:                      # ArraySinglePrimitive
            object_id = self.i32()
            n = self.count()
            element = self.u8()
            if element == 2:
                value = bytes(self.take(n))
            elif element in _ARRAY_CODE:
                value = array(_ARRAY_CODE[element])
                value.frombytes(self.take(n * value.itemsize))
                if sys.byteorder == "big":
                    value.byteswap()
            else:
                value = self.elements(n, lambda: self.primitive(element))
            self.objects[object_id] = value
            return value
        if kind in (16, 17):                # ArraySingleObject / ArraySingleString
            object_id = self.i32()
            n = self.count()
            value = self.objects[object_id] = []
            value.extend(self.elements(n, self.record))
            return value
        if kind == 7:                       # BinaryArray
            object_id = self.i32()
            layout = self.u8()
            rank = self.count()
            if rank != 1:
                raise NrbfError("multi-dimensional arrays are not supported")
            n = self.count()
            if layout in (3, 4, 5):
                self.i32()
            element_kind, extra = self.member_types(1)[0]
            value = self.objects[object_id] = []
            value.extend(self.elements(n, (lambda: self.primitive(extra)) if element_kind == 0 else self.record))
            return value
        if kind == 8:                       # MemberPrimitiveTyped
            return self.primitive(self.u8())
        raise NrbfError("unsupported record type %d at offset %d" % (kind, self.pos - 1))

    def resolve(self, value, seen):
        if isinstance(value, _Reference):
            if value.object_id not in self.objects:
                raise NrbfError("reference to a missing object")
            return self.resolve(self.objects[value.object_id], seen)
        if isinstance(value, (Instance, list)) and id(value) not in seen:
            seen.add(id(value))
            items = value.items() if isinstance(value, Instance) else enumerate(value)
            for key, item in list(items):
                value[key] = self.resolve(item, seen)
        return value

    def parse(self):
        if self.u8() != 0:
            raise NrbfError("not a BinaryFormatter stream")
        root_id, _header_id, major, minor = self.i32(), self.i32(), self.i32(), self.i32()
        if (major, minor) != (1, 0):
            raise NrbfError("unknown BinaryFormatter version %d.%d" % (major, minor))
        while self.record() is not _END:
            pass
        if root_id not in self.objects:
            raise NrbfError("stream has no root object")
        try:
            return self.resolve(self.objects[root_id], set())
        except RecursionError:
            raise NrbfError("object graph is nested too deeply")


def parse(data):
    """Decode a whole stream and return its root object."""
    try:
        return _Reader(bytes(data)).parse()
    except (struct.error, IndexError, RecursionError) as exc:
        raise NrbfError("malformed stream: %s" % exc)
