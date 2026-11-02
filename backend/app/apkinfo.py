"""Read package/versionCode/versionName from an APK's binary AndroidManifest (no Android tools)."""
import struct, zipfile, io

def _strings(x):
    hs, = struct.unpack_from("<H", x, 10); n, _, flags, start = struct.unpack_from("<IIII", x, 16)
    out = []
    for i in range(n):
        q = 8 + start + struct.unpack_from("<I", x, 8 + hs + i * 4)[0]
        if flags & 0x100:
            q += 2 if x[q] & 0x80 else 1
            bl = x[q]; q += 1
            if bl & 0x80: bl = ((bl & 0x7f) << 8) | x[q]; q += 1
            out.append(x[q:q + bl].decode("utf-8", "replace"))
        else:
            l, = struct.unpack_from("<H", x, q); q += 2
            if l & 0x8000: l = ((l & 0x7fff) << 16) | struct.unpack_from("<H", x, q)[0]; q += 2
            out.append(x[q:q + 2 * l].decode("utf-16-le", "replace"))
    return out

def info(data: bytes) -> dict:
    x = zipfile.ZipFile(io.BytesIO(data)).read("AndroidManifest.xml")
    strs = _strings(x); res = []; p = 8; r = {}
    while p < len(x):
        t, hs, sz = struct.unpack_from("<HHI", x, p)
        if t == 0x0180: res = list(struct.unpack_from("<%dI" % ((sz - hs) // 4), x, p + hs))
        if t == 0x0102:
            a0, asz, ac = struct.unpack_from("<HHH", x, p + 24)
            for i in range(ac):
                a = p + 16 + a0 + i * asz
                _, nm, raw = struct.unpack_from("<III", x, a); data_ = struct.unpack_from("<I", x, a + 16)[0]
                rid = res[nm] if nm < len(res) else None; key = strs[nm] if nm < len(strs) else ""
                if rid == 0x0101021b: r["version_code"] = data_
                elif rid == 0x0101021c and raw != 0xffffffff: r["version_name"] = strs[raw]
                elif key == "package" and raw != 0xffffffff: r["package"] = strs[raw]
            return r
        p += sz
    return r
