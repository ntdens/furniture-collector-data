"""Reads furniture models' sizes from the RuneScape client's own cache, so the preview can
frame each piece (the plugin API has no model bounds).

The cache is sqlite files in C:\\ProgramData\\Jagex\\RuneScape-BETA (or RuneScape), opened
read-only and immutable, so a running client is never locked or written to:
  * js5-16.jcache: scenery (loc) configs. Group = id >> 8, an archive of 256 files; file = id & 255.
    Opcode 1 lists the models: a count, then per entry a shape type byte, a model count and the
    model ids (big smarts). It's found by trying each 0x01 byte until a parse ends exactly at
    opcode 2 (the name), so the other opcodes needn't be decoded.
  * js5-47.jcache: models, KEY = model id. A compression byte (0 none, 1 bzip2, 2 gzip,
    3 LZMA), the compressed length, the uncompressed length, the data. In the model, the vertex
    count is a little-endian u32 at byte 13, then that many (x, y, z) int16 triples: y is up from
    the floor, 512 units to a tile. Found Dec 2026 on furniture models; anything that doesn't read
    cleanly is skipped (the plugin falls back to framing by footprint).
  * js5-19.jcache: item (obj) configs, grouped like locs. Opcode 2 is the name. Used to check the
    wiki's item ids, which are shifted onto neighbouring items for some newer furniture.

Where there's no game cache (the weekly build on GitHub), a snapshot stands in for it: what a
build on a PC with the cache read from it, saved by write_snapshot (build_data.py's
--write-snapshot) and read back by use_snapshot (--snapshot). It answers the same questions:
every item's and scenery's name, the house's unlock tables, and each rework scenery's config
and model size (and any other scenery the build asked about).
"""

import base64
import bz2
import datetime
import gzip
import json
import lzma
import os
import re
import sqlite3
import struct
import zlib

DEFAULT_ROOTS = ["C:/ProgramData/Jagex/RuneScape-BETA", "C:/ProgramData/Jagex/RuneScape"]
MAX_COORD = 16384  # a vertex further out than this means the bytes weren't vertices


SNAPSHOT_ROOT = "<snapshot>"
FIRST_SNAPSHOT_LOC = 138000  # the house rework's scenery starts about here: its configs and sizes are kept
_snapshot = None
QUERIED_LOCS = set()  # scenery whose config a build read, so a snapshot keeps it too


def find_root(root=None):
    if _snapshot is not None:
        return SNAPSHOT_ROOT
    for r in ([root] if root else DEFAULT_ROOTS):
        if r and os.path.exists(os.path.join(r, "js5-16.jcache")) and os.path.exists(os.path.join(r, "js5-47.jcache")):
            return r
    return None


def _open(root, index):
    path = os.path.join(root, "js5-%d.jcache" % index).replace("\\", "/")
    return sqlite3.connect("file:%s?mode=ro&immutable=1" % path, uri=True)


def _decompress(blob):
    if blob[:3] == b"ZLB":
        return zlib.decompress(blob[8:])
    kind = blob[0]
    clen = struct.unpack(">I", blob[1:5])[0]
    if kind == 0:
        return blob[5:5 + clen]
    ulen = struct.unpack(">I", blob[5:9])[0]
    body = blob[9:9 + clen]
    if kind == 1:
        return bz2.decompress(b"BZh1" + body)
    if kind == 2:
        return zlib.decompress(body[10:], -15)
    if kind == 3:
        props = body[0]
        dict_size = struct.unpack("<I", body[1:5])[0]
        lc, props = props % 9, props // 9
        lp, pb = props % 5, props // 5
        d = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=[
            {"id": lzma.FILTER_LZMA1, "dict_size": dict_size, "lc": lc, "lp": lp, "pb": pb}])
        return d.decompress(body[5:], ulen)
    raise ValueError("unknown compression %d" % kind)


def _archive_files(raw):
    count = (struct.unpack(">I", raw[1:5])[0] - 1) // 4
    starts = [struct.unpack(">I", raw[1 + 4 * i:5 + 4 * i])[0] for i in range(count)] + [len(raw)]
    return [raw[starts[i]:starts[i + 1]] for i in range(count)]


def _big_smart(data, pos):
    if data[pos] & 0x80:
        return struct.unpack(">I", data[pos:pos + 4])[0] & 0x7FFFFFFF, pos + 4
    value = struct.unpack(">H", data[pos:pos + 2])[0]
    return (-1 if value == 0x7FFF else value), pos + 2


def _is_name_at(data, pos):
    """Opcode 2 (the name) at pos: 0x02, printable text, then a 0 byte."""
    if pos >= len(data) or data[pos] != 2:
        return False
    end = data.find(b"\x00", pos + 1)
    return end > pos + 1 and all(32 <= b < 127 or b >= 160 for b in data[pos + 1:end])


def _parse_models(data, pos):
    """Opcode 1's body at pos: [(shape, [model ids])], and where it ends."""
    count = data[pos]
    pos += 1
    if not 1 <= count <= 12:
        return None, pos
    entries = []
    for _ in range(count):
        if pos + 2 > len(data):
            return None, pos
        shape, n = data[pos], data[pos + 1]
        pos += 2
        if shape > 22 or not 1 <= n <= 30:
            return None, pos
        ids = []
        for _ in range(n):
            if pos + 2 > len(data):
                return None, pos
            mid, pos = _big_smart(data, pos)
            ids.append(mid)
        entries.append((shape, ids))
    return entries, pos


def loc_models(data, model_exists=None):
    """Opcode 1's entries. First a parse that ends at the name (opcode 2); configs without a
    name right after it (many event and Bogolin pieces) take the first parse whose model ids
    all exist in the model cache (model_exists(id)), when that check is given."""
    candidates = []
    for i, b in enumerate(data):
        if b != 1:
            continue
        try:
            entries, end = _parse_models(data, i + 1)
        except (IndexError, struct.error):
            continue
        if not entries:
            continue
        if _is_name_at(data, end) or (end < len(data) and data[end] == 0 and end == len(data) - 1):
            return entries
        candidates.append(entries)
    if model_exists:
        for entries in candidates:
            ids = [m for _, ms in entries for m in ms]
            if ids and all(m > 0 and model_exists(m) for m in ids):
                return entries
    return None


def loc_recolours(data):
    """A scenery config's recolours (opcode 0x28) and rematerials (0x29): two flat lists
    [from, to, from, to, ...], either empty. Each block is a count (1-16), then that many pairs of
    16-bit values; it sits before the name, followed by the other block, the models (1) or the
    name (2). Found by scanning, so a block is only taken where its end lines up like that."""
    name = re.search(rb"\x02[A-Za-z0-9'][ -~]{1,79}\x00", data or b"")
    end = name.start() if name else len(data or b"")
    out = {0x28: [], 0x29: []}
    i = 0
    while i < end - 1:
        op, n = data[i], data[i + 1]
        j = i + 2 + 4 * n
        if op in out and not out[op] and 1 <= n <= 16 and j <= end and (j == end or data[j] in (0x01, 0x02, 0x28, 0x29)):
            for k in range(2 * n):
                out[op].append(struct.unpack(">H", data[i + 2 + 2 * k:i + 4 + 2 * k])[0])
            i = j
            continue
        i += 1
    return out[0x28], out[0x29]


class _Buf:
    def __init__(self, d):
        self.d, self.p = d, 0

    def u8(self):
        v = self.d[self.p]
        self.p += 1
        return v

    def u16(self):
        v = struct.unpack(">H", self.d[self.p:self.p + 2])[0]
        self.p += 2
        return v

    def s16(self):
        v = struct.unpack(">h", self.d[self.p:self.p + 2])[0]
        self.p += 2
        return v

    def skip(self, n):
        self.p += n

    def string(self):
        self.p = self.d.index(0, self.p) + 1

    def big_smart(self):
        self.p += 4 if self.d[self.p] & 0x80 else 2

    def smart(self):
        self.p += 1 if self.d[self.p] < 128 else 2


# Loc config opcodes by the size of their body (those not listed take some other reading below).
_LOC_FLAGS = {17, 18, 21, 22, 23, 27, 62, 64, 73, 74, 82, 88, 89, 90, 91, 94, 96, 97, 98, 103, 105, 108,
              109, 110, 111, 168, 169, 177, 188, 189, 198, 199, 200, 203}
_LOC_U8 = {14, 15, 19, 28, 29, 39, 69, 75, 81, 101, 104, 178, 186, 196, 197}
_LOC_U16 = {44, 45, 60, 61, 65, 66, 67, 68, 70, 71, 72, 93, 95, 102, 107, 164, 165, 166, 167,
            190, 191, 192, 193, 194, 195}


def loc_transform(data):
    """A scenery config's model scale (opcodes 65-67: x, y, z, 128 = full size) and offset (70-72:
    x, y, z) as ([sx, sy, sz], [ox, oy, oz]), each None when the config leaves it at the default.
    The config is read opcode by opcode; one it can't read (a few dozen, of rarely used opcodes)
    gives (None, None) rather than a guess."""
    if not data:
        return None, None
    b = _Buf(data)
    found = {}
    try:
        while True:
            op = b.u8()
            if op == 0:
                break
            if op == 1:
                for _ in range(b.u8()):
                    b.u8()
                    for _ in range(b.u8()):
                        b.big_smart()
            elif op == 2 or 30 <= op <= 34 or 150 <= op <= 154:
                b.string()
            elif op in _LOC_FLAGS:
                pass
            elif op in _LOC_U8:
                b.u8()
            elif op in (65, 66, 67):
                found[op] = b.u16()
            elif op in (70, 71, 72):
                found[op] = b.s16()
            elif op in _LOC_U16:
                b.u16()
            elif op == 24:
                b.big_smart()
            elif op in (40, 41):
                b.skip(4 * b.u8())
            elif op == 42:
                b.skip(b.u8())
            elif op == 201:
                for _ in range(6):
                    b.smart()
            elif op == 204:
                b.skip(28)
            elif op == 206:
                b.skip(40)
            elif op in (77, 92, 207, 208):
                b.skip(5 if op in (207, 208) else 4)
                if op in (92, 208):
                    b.big_smart()
                for _ in range(b.u8() + 1):
                    b.big_smart()
            elif op == 78:
                b.skip(3)
            elif op == 79:
                b.skip(5)
                b.skip(2 * b.u8())
            elif op in (99, 100):
                b.skip(3)
            elif op == 106:
                for _ in range(b.u8()):
                    b.big_smart()
                    b.u8()
            elif op == 160:
                b.skip(2 * b.u8())
            elif op in (162, 163, 173):
                b.skip(4)
            elif op in (170, 171, 202):
                b.smart()
            elif op == 249:
                for _ in range(b.u8()):
                    is_string = b.u8()
                    b.skip(3)
                    if is_string:
                        b.string()
                    else:
                        b.skip(4)
            else:
                return None, None
    except (IndexError, ValueError, struct.error):
        return None, None
    if b.p != len(data):
        return None, None
    scale = [found.get(65, 128), found.get(66, 128), found.get(67, 128)]
    offset = [found.get(70, 0), found.get(71, 0), found.get(72, 0)]
    return (scale if scale != [128, 128, 128] else None), (offset if offset != [0, 0, 0] else None)


def _words(text):
    return set(re.findall(r"[a-z0-9']+", text.lower().replace("(furniture)", "")))


def names_agree(a, b):
    """Two names for the same piece: one's words all in the other's ("Oak side table" and
    "Christmas oak side table", "Eternal throne" and "Eternal gilded throne")."""
    if not a or not b:
        return False
    wa, wb = _words(a), _words(b)
    return bool(wa) and bool(wb) and (wa <= wb or wb <= wa)


def model_bounds(raw):
    if raw is None or len(raw) < 17:
        return None
    n = struct.unpack("<I", raw[13:17])[0]
    if not 1 <= n <= 200000 or 17 + n * 6 > len(raw):
        return None
    vs = struct.unpack("<%dh" % (n * 3), raw[17:17 + n * 6])
    xs, ys, zs = vs[0::3], vs[1::3], vs[2::3]
    box = [min(xs), max(xs), min(ys), max(ys), min(zs), max(zs)]
    if any(abs(v) > MAX_COORD for v in box):
        return None
    return box


def _loc_name(data):
    m = re.search(rb"\x02([ -~]{2,80})\x00", data or b"")
    return m.group(1).decode("latin-1") if m else None


def _obj_name(data):
    # Opcode 2 (the name, a null-terminated string) comes after a few early opcodes; noted items
    # and placeholders are ~9-byte stubs pointing at a template, with no name of their own.
    if not data or len(data) < 16:
        return None
    # A name starts with a letter, digit or quote: earlier opcodes can hold strings like "&Empty".
    m = re.search(rb"\x02([A-Za-z0-9'][ -~]{1,79})\x00", data)
    return m.group(1).decode("latin-1") if m else None


def _ref_smart(data, pos, big):
    if not big:
        return struct.unpack(">H", data[pos:pos + 2])[0], pos + 2
    if data[pos] & 0x80:
        return struct.unpack(">I", data[pos:pos + 4])[0] & 0x7FFFFFFF, pos + 4
    return struct.unpack(">H", data[pos:pos + 2])[0], pos + 2


def _reference_files(conn):
    """{ group: [file ids] } from a jcache's reference table (cache_index KEY 1). An archive
    holds only the files that exist, in id order, so a group missing a file id (item group 4
    has no file 17) would be read one place off without this."""
    row = conn.execute("SELECT DATA FROM cache_index WHERE KEY = 1").fetchone()
    raw = _decompress(row[0])
    pos, proto = 1, raw[0]
    if proto >= 6:
        pos += 4  # revision
    flags = raw[pos]
    pos += 1
    big = proto >= 7
    count, pos = _ref_smart(raw, pos, big)
    groups, last = [], 0
    for _ in range(count):
        delta, pos = _ref_smart(raw, pos, big)
        last += delta
        groups.append(last)
    pos += 4 * count * (1 + (flags & 1) + (1 if flags & 8 else 0))  # name hashes, crcs, hashes
    if flags & 2:
        pos += 64 * count  # whirlpool digests
    if flags & 4:
        pos += 8 * count  # sizes
    pos += 4 * count  # versions
    sizes = []
    for _ in range(count):
        n, pos = _ref_smart(raw, pos, big)
        sizes.append(n)
    files = {}
    for group, n in zip(groups, sizes):
        ids, last = [], 0
        for _ in range(n):
            delta, pos = _ref_smart(raw, pos, big)
            last += delta
            ids.append(last)
        files[group] = ids
    return files


class _Configs:
    """Config files of one jcache (locs, items), by id: group = id >> 8, file = id & 255."""

    def __init__(self, conn):
        self.conn = conn
        self.ref = _reference_files(conn)
        self.groups = {}

    def group(self, group):
        """{ file id: bytes } for a group, or None."""
        if group not in self.groups:
            row = self.conn.execute("SELECT DATA FROM cache WHERE KEY = ?", (group,)).fetchone()
            ids = self.ref.get(group)
            if not row or not ids:
                self.groups[group] = None
            else:
                files = _archive_files(_decompress(row[0])) if len(ids) > 1 else [_decompress(row[0])]
                self.groups[group] = dict(zip(ids, files))
        return self.groups[group]

    def get(self, config_id):
        files = self.group(config_id >> 8)
        return files.get(config_id & 255) if files else None


def GameCache(root):
    """The game's cache at root (from find_root), or the snapshot in use."""
    if root == SNAPSHOT_ROOT and _snapshot is not None:
        return _snapshot
    return _Cache(root)


class _Cache:
    def __init__(self, root):
        self.root = root
        self.locs = _Configs(_open(root, 16))
        self.models = _open(root, 47)
        self.objs = _Configs(_open(root, 19))

    def loc_config(self, loc_id):
        QUERIED_LOCS.add(loc_id)
        return self.locs.get(loc_id)

    def model_exists(self, model_id):
        return self.models.execute("SELECT 1 FROM cache WHERE KEY = ?", (model_id,)).fetchone() is not None

    def model(self, model_id):
        row = self.models.execute("SELECT DATA FROM cache WHERE KEY = ?", (model_id,)).fetchone()
        return _decompress(row[0]) if row else None

    def loc_name(self, loc_id):
        return _loc_name(self.loc_config(loc_id))

    def obj_name(self, obj_id):
        """An item's name, or None (noted items and placeholders are short stubs with no name)."""
        return _obj_name(self.objs.get(obj_id))

    def loc_ids_by_name(self, first_id=0):
        """{ lower-case name: [scenery ids] } for named scenery from first_id up."""
        index = {}
        for group in sorted(g for g in self.locs.ref if (g + 1) * 256 > first_id):
            try:
                files = self.locs.group(group)
            except Exception:
                continue
            for file_id, data in sorted((files or {}).items()):
                loc_id = group * 256 + file_id
                name = _obj_name(data) if loc_id >= first_id else None
                if name:
                    index.setdefault(name.lower(), []).append(loc_id)
        return index

    def obj_ids_by_name(self):
        """{ lower-case name: [item ids] } for every named item in the cache."""
        index = {}
        for group in sorted(self.objs.ref):
            try:
                files = self.objs.group(group)
            except Exception:
                continue
            for file_id, data in sorted((files or {}).items()):
                name = _obj_name(data)
                if name:
                    index.setdefault(name.lower(), []).append(group * 256 + file_id)
        return index

    def furniture_unlocks(self, root=None):
        """{ item id or lower-case name: (var id, requirement text) } from the house's furniture rows (database rows,
        archive 2 group 41): the variable the Furniture Construction menu checks for "Unlocked the
        associated furniture plans...". The var id is the cache's; the plugin API reads it as ~id
        (a negative id, as for every varbit)."""
        conn = _open(root or self.root, 2)
        ref = _reference_files(conn)
        row = conn.execute("SELECT DATA FROM cache WHERE KEY = 41").fetchone()
        if not row or 41 not in ref:
            return {}
        out = {}
        for data in _archive_files(_decompress(row[0])):
            text = re.search(rb"\x13\x01\x24\x01([ -~]+)\x00", data)
            item = re.search(rb"\x04\x01\x21\x01\x00\x00(..)", data, re.S)
            var = re.search(rb"\x11\x01\x80\xd1\x01\x01(...)", data, re.S)
            name = re.search(rb"\x01\x24\x01([ -~]+)\x00", data)
            if text and item and var and text.group(1).startswith(b"Unlock"):
                hit = (int.from_bytes(var.group(1), "big"), text.group(1).decode("latin-1"))
                out[int.from_bytes(item.group(1), "big")] = hit
                if name and name.start() < text.start():
                    out[name.group(1).decode("latin-1").lower()] = hit
        return out

    def override_unlocks(self, root=None):
        """{ scenery id: (var id, how to get it) } from the house's furniture override rows (database rows starting
        04 83 03 03 in archive 2 group 41): the variable saying an override is yours. As for
        furniture_unlocks, the plugin API reads it as ~id."""
        conn = _open(root or self.root, 2)
        ref = _reference_files(conn)
        row = conn.execute("SELECT DATA FROM cache WHERE KEY = 41").fetchone()
        if not row or 41 not in ref:
            return {}
        out = {}
        for data in _archive_files(_decompress(row[0])):
            if not data.startswith(b"\x04\x83\x03\x03"):
                continue
            loc = re.search(rb"\x01\x01\x1e\x01\x00(...)", data, re.S)
            var = re.search(rb"\x03\x01\x80\xd1\x01\x01(...)", data, re.S)
            text = re.search(rb"\x05\x01\x24\x01([ -~]+)\x00", data)
            if loc and var:
                out[int.from_bytes(loc.group(1), "big")] = (int.from_bytes(var.group(1), "big"),
                                                            text.group(1).decode("latin-1") if text else "")
        return out

    def loc_unread_parts(self, loc_id):
        """How many of a loc's models model_bounds can't read (the newer float-vertex models, version
        23 with flag 1, used by the skill capes on the stand and the Equilibrium trophies)."""
        data = self.loc_config(loc_id)
        entries = loc_models(data, self.model_exists) if data else None
        n = 0
        for _, ids in entries or []:
            for mid in ids:
                if mid >= 0:
                    try:
                        b = model_bounds(self.model(mid))
                    except Exception:
                        b = None
                    n += b is None
        return n

    def loc_box(self, loc_id, name=None, shape_order=(10, 11, 22, 4, 5, 0, 1, 2, 3, 9)):
        """The bounding box [minX, maxX, minY, maxY, minZ, maxZ] of a loc's models (the shape
        the plugin draws: the first of shape_order it has), or None. With `name`, only when the
        config is named like it: the wiki's scenery id is wrong for some pieces (a portal nexus
        pointing at "Marigolds"), and those are better framed by footprint than by a wrong box."""
        data = self.loc_config(loc_id)
        if name is not None and not names_agree(name, self.loc_name(loc_id)):
            return None
        entries = loc_models(data, self.model_exists) if data else None
        if not entries:
            return None
        rank = {s: i for i, s in enumerate(shape_order)}
        shape, ids = min(entries, key=lambda e: rank.get(e[0], 99))
        box = None
        for mid in ids:
            if mid < 0:
                continue
            try:
                b = model_bounds(self.model(mid))
            except Exception:
                b = None
            if b is None:
                continue
            box = b if box is None else [min(box[0], b[0]), max(box[1], b[1]), min(box[2], b[2]),
                                         max(box[3], b[3]), min(box[4], b[4]), max(box[5], b[5])]
        return box


# ---------------------------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------------------------

SNAPSHOT_FORMAT = 1


def _unlock_rows(table):
    return [[k, v[0], v[1]] for k, v in sorted(table.items(), key=lambda kv: (isinstance(kv[0], str), str(kv[0])))]


def write_snapshot(root, path, first_loc=FIRST_SNAPSHOT_LOC):
    """Saves what builds ask the cache at root to path (gzipped JSON). Keeps every item's and
    scenery's name, the unlock tables, and the config, size and unreadable model count of each
    scenery from first_loc up and of every scenery a build has read (QUERIED_LOCS)."""
    cache = _Cache(root)
    objs = {}
    for group in sorted(cache.objs.ref):
        try:
            files = cache.objs.group(group)
        except Exception:
            continue
        for file_id, data in (files or {}).items():
            name = _obj_name(data)
            if name:
                objs[group * 256 + file_id] = name
    loc_names, index_names, configs = {}, {}, {}
    keep = set(QUERIED_LOCS)
    for group in sorted(cache.locs.ref):
        try:
            files = cache.locs.group(group)
        except Exception:
            continue
        for file_id, data in (files or {}).items():
            loc_id = group * 256 + file_id
            name, index_name = _loc_name(data), _obj_name(data)
            if name:
                loc_names[loc_id] = name
            if index_name != name:
                index_names[loc_id] = index_name  # loc_ids_by_name reads names as items do
            if loc_id >= first_loc:
                keep.add(loc_id)
    for loc_id in sorted(keep):
        data = cache.locs.get(loc_id)
        if data is None:
            continue
        configs[loc_id] = {"config": base64.b64encode(data).decode("ascii"), "box": cache.loc_box(loc_id),
                           "unread": cache.loc_unread_parts(loc_id)}
    snap = {"format": SNAPSHOT_FORMAT, "made": datetime.date.today().isoformat(),
            "objs": objs, "locNames": loc_names, "locIndexNames": index_names, "locs": configs,
            "furnitureUnlocks": _unlock_rows(cache.furniture_unlocks()),
            "overrideUnlocks": _unlock_rows(cache.override_unlocks())}
    text = json.dumps(snap, sort_keys=True, separators=(",", ":"))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    # mtime 0: the same snapshot gives the same file, so an unchanged cache makes no commit.
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as f:
        f.write(text.encode("utf-8"))
    print("wrote snapshot %s: %d items, %d scenery names, %d scenery configs, %d KB" % (
        path, len(objs), len(loc_names), len(configs), os.path.getsize(path) // 1024))


class _Snapshot:
    """A saved cache (write_snapshot) answering as _Cache does."""

    def __init__(self, path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            snap = json.load(f)
        if snap.get("format") != SNAPSHOT_FORMAT:
            raise ValueError("snapshot %s has format %s, not %d" % (path, snap.get("format"), SNAPSHOT_FORMAT))
        self.root, self.made = path, snap.get("made")
        self.objs = {int(k): v for k, v in snap["objs"].items()}
        self.loc_names = {int(k): v for k, v in snap["locNames"].items()}
        self.index_names = {int(k): v for k, v in snap["locIndexNames"].items()}
        self.locs = {int(k): v for k, v in snap["locs"].items()}
        self._furniture = {(k if isinstance(k, str) else int(k)): (v, text) for k, v, text in snap["furnitureUnlocks"]}
        self._override = {int(k): (v, text) for k, v, text in snap["overrideUnlocks"]}

    def loc_config(self, loc_id):
        entry = self.locs.get(loc_id)
        return base64.b64decode(entry["config"]) if entry else None

    def loc_name(self, loc_id):
        return self.loc_names.get(loc_id)

    def obj_name(self, obj_id):
        return self.objs.get(obj_id)

    def loc_ids_by_name(self, first_id=0):
        index = {}
        for loc_id in sorted(set(self.loc_names) | set(self.index_names)):
            if loc_id < first_id:
                continue
            name = self.index_names[loc_id] if loc_id in self.index_names else self.loc_names.get(loc_id)
            if name:
                index.setdefault(name.lower(), []).append(loc_id)
        return index

    def obj_ids_by_name(self):
        index = {}
        for obj_id in sorted(self.objs):
            index.setdefault(self.objs[obj_id].lower(), []).append(obj_id)
        return index

    def furniture_unlocks(self, root=None):
        return dict(self._furniture)

    def override_unlocks(self, root=None):
        return dict(self._override)

    def loc_unread_parts(self, loc_id):
        entry = self.locs.get(loc_id)
        return entry["unread"] if entry else 0

    def loc_box(self, loc_id, name=None):
        if name is not None and not names_agree(name, self.loc_name(loc_id)):
            return None
        entry = self.locs.get(loc_id)
        return entry["box"] if entry else None


def use_snapshot(path):
    """From now on, find_root and GameCache give this snapshot instead of the game's cache."""
    global _snapshot
    _snapshot = _Snapshot(path)
    print("game cache: the snapshot %s (made %s)" % (path, _snapshot.made))
