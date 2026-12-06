"""Read-only: find the telemetry protobuf schema embedded in StarCitizen.exe and print it as .proto text.
No dependencies. Usage: python dump_sc_schema.py <path to StarCitizen.exe> [out.proto]"""
import mmap, struct, sys

PREFIX = b"sc/game/telemetry/"
# FileDescriptorProto field -> allowed wire types (used only to find where the blob ends)
FDP_WIRE = {1: {2}, 2: {2}, 3: {2}, 4: {2}, 5: {2}, 6: {2}, 7: {2}, 8: {2}, 9: {2}, 10: {0, 2}, 11: {0, 2}, 12: {2}, 14: {0}}
TYPES = {1: "double", 2: "float", 3: "int64", 4: "uint64", 5: "int32", 6: "fixed64", 7: "fixed32", 8: "bool", 9: "string",
         12: "bytes", 13: "uint32", 15: "sfixed32", 16: "sfixed64", 17: "sint32", 18: "sint64"}


def varint(b, i):
    v = s = 0
    while True:
        x = b[i]; i += 1
        v |= (x & 0x7F) << s; s += 7
        if x < 0x80:
            return v, i


def fields(b):
    """Yield (number, wire, value) for a protobuf message given as bytes."""
    i = 0
    while i < len(b):
        tag, i = varint(b, i)
        n, w = tag >> 3, tag & 7
        if w == 0:
            v, i = varint(b, i)
        elif w == 2:
            ln, i = varint(b, i); v = b[i:i + ln]; i += ln
        elif w == 1:
            v = b[i:i + 8]; i += 8
        elif w == 5:
            v = b[i:i + 4]; i += 4
        else:
            raise ValueError("wire type %d" % w)
        yield n, w, v


def blob_end(data, i):
    size = len(data)
    try:
        while i < size:
            tag, j = varint(data, i)
            if tag & 7 not in FDP_WIRE.get(tag >> 3, ()):
                break
            v, j = varint(data, j)
            if tag & 7 == 2:
                j += v
            if j > size:
                break
            i = j
    except IndexError:
        pass
    return i


def get(b, n):
    return [v for k, _, v in fields(b) if k == n]


def s(b, n, default=""):
    x = get(b, n)
    return x[0].decode() if x else default


def short(t, pkg):
    return t.lstrip(".").removeprefix(pkg + ".")


def render_enum(e, ind):
    out = [ind + "enum %s {" % s(e, 1)]
    for v in get(e, 2):
        num = get(v, 2); num = num[0] if num else 0
        if num >= 1 << 31: num -= 1 << 32
        out.append(ind + "  %s = %d;" % (s(v, 1), num))
    return out + [ind + "}"]


def render_msg(m, ind, pkg):
    name = s(m, 1)
    out = [ind + "message %s {" % name]
    nested = get(m, 3)
    maps = {}
    for nt in nested:
        opts = get(nt, 7)
        if opts and any(k == 7 and v == 1 for k, _, v in fields(opts[0])):
            maps[s(nt, 1)] = nt
    for e in get(m, 4):
        out += render_enum(e, ind + "  ")
    for nt in nested:
        if s(nt, 1) not in maps:
            out += render_msg(nt, ind + "  ", pkg)
    oneofs = [s(o, 1) for o in get(m, 8)]
    for f in get(m, 2):
        fname, num = s(f, 1), get(f, 3)[0]
        label = (get(f, 4) or [1])[0]
        ftype = (get(f, 5) or [0])[0]
        tname = s(f, 6)
        opt = bool(get(f, 17) and get(f, 17)[0])
        oi = get(f, 9)
        if ftype in (11, 14):
            t = short(tname, pkg)
            last = tname.rsplit(".", 1)[-1]
            if label == 3 and last in maps:
                kv = get(maps[last], 2)
                def tt(x):
                    xt = get(x, 5)[0]
                    return short(s(x, 6), pkg) if xt in (11, 14) else TYPES.get(xt, "?")
                out.append(ind + "  map<%s, %s> %s = %d;" % (tt(kv[0]), tt(kv[1]), fname, num))
                continue
        else:
            t = TYPES.get(ftype, "type%d" % ftype)
        pre = "repeated " if label == 3 else "optional " if opt else ""
        note = "  // oneof %s" % oneofs[oi[0]] if oi and not opt and oi[0] < len(oneofs) else ""
        out.append(ind + "  %s%s %s = %d;%s" % (pre, t, fname, num, note))
    return out + [ind + "}"]


def render_service(sv, pkg):
    out = ["service %s {" % s(sv, 1)]
    for m in get(sv, 2):
        cs = "stream " if get(m, 5) and get(m, 5)[0] else ""
        ss = "stream " if get(m, 6) and get(m, 6)[0] else ""
        out.append("  rpc %s(%s%s) returns (%s%s);" % (s(m, 1), cs, short(s(m, 2), pkg), ss, short(s(m, 3), pkg)))
    return out + ["}"]


def file_version(data):
    key = data.rfind("VS_VERSION_INFO".encode("utf-16-le"))
    sig = data.find(b"\xbd\x04\xef\xfe", key) if key != -1 else -1
    if sig == -1:
        return "?"
    ms, ls = struct.unpack_from("<II", data, sig + 8)
    return "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)


def main(path, out_path=None):
    found = {}
    with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
        ver = file_version(data)
        hit = data.find(PREFIX)
        while hit != -1:
            start = hit - 2
            if start >= 0 and data[start] == 0x0A:
                name = bytes(data[hit:hit + data[hit - 1]]).decode("ascii", "replace")
                if name.endswith(".proto") and name not in found:
                    blob = bytes(data[start:blob_end(data, start)])
                    try:
                        if get(blob, 4) or get(blob, 5) or get(blob, 6):
                            found[name] = blob
                    except Exception:
                        pass
            hit = data.find(PREFIX, hit + 1)
    lines = ["// StarCitizen.exe file version %s" % ver, "// embedded: " + ", ".join(found)]
    for name, blob in found.items():
        pkg = s(blob, 2)
        lines += ["", "// ===== %s  (package %s, syntax %s)" % (name, pkg, s(blob, 12, "proto2"))]
        for e in get(blob, 5):
            lines += render_enum(e, "")
        for m in get(blob, 4):
            lines += render_msg(m, "", pkg)
        for sv in get(blob, 6):
            lines += render_service(sv, pkg)
    text = "\n".join(lines) + "\n"
    if out_path:
        open(out_path, "w", encoding="utf-8").write(text)
    print("version", ver, "files", list(found), "lines", len(lines))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
