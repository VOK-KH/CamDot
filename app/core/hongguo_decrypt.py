"""Decrypt Hongguo app encrypted MP4 (spade_a / AES-CTR samples)."""
from __future__ import annotations

import struct

try:
    from Crypto.Cipher import AES
except ImportError:  # pragma: no cover - optional at runtime
    AES = None


def decrypt_encrypted_mp4(src_path: str, dst_path: str, spade_a: str) -> None:
    if AES is None:
        raise RuntimeError(
            "Hongguo encrypted video needs pycryptodome. "
            "Install with: uv add pycryptodome"
        )
    key = derive_key(spade_a)
    if not key:
        raise ValueError("Could not derive decryption key from spade_a")
    decrypt_mp4_file(src_path, dst_path, key)


def av_base64_decode(s):
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    table = {ord(c): i for i, c in enumerate(chars)}
    dst = bytearray()
    i = 0
    while i + 4 <= len(s):
        vals = []
        ok = True
        for j in range(4):
            c = ord(s[i + j])
            if c in table:
                vals.append(table[c])
            else:
                ok = False
                break
        if not ok:
            v = 0
            for j2 in vals:
                v = (v << 6) | j2
            if len(vals) == 3:
                dst.append((v >> 10) & 0xff)
                dst.append((v >> 2) & 0xff)
            elif len(vals) == 2:
                dst.append((v >> 4) & 0xff)
            break
        v = (vals[0] << 18) | (vals[1] << 12) | (vals[2] << 6) | vals[3]
        dst.append((v >> 16) & 0xff)
        dst.append((v >> 8) & 0xff)
        dst.append(v & 0xff)
        i += 4
    return bytes(dst)


def derive_key(spade_a):
    if not spade_a:
        return None
    buf = av_base64_decode(spade_a)
    L = len(buf)
    if L < 3:
        return None
    key0 = buf[0] ^ buf[1] ^ buf[2]
    x27 = key0 - 0x30
    w22 = L - key0 + 0x2f
    if x27 < 2 or w22 < 2 or w22 > L - 1:
        return None
    x21 = bytearray(buf[1:1 + w22])
    w11, w12, w10 = 0x55, 0xfa, 0xeb
    for i in range(len(x21)):
        w13 = x21[i]
        pc = bin(i).count("1")
        w14 = w12 if (i & 1) == 0 else w11
        if (i & 1) == 1:
            w11 = w13
        else:
            w12 = w13
        w13_xor = w14 ^ x21[i]
        w14_sub = w10 - pc
        x21[i] = (w14_sub + w13_xor) & 0xff
    c0 = x21[0]
    if 0x30 <= c0 <= 0x39:
        hval = c0 - 0x30
    elif 0x61 <= c0 <= 0x7a:
        hval = c0 - 0x57
    else:
        return None
    w9 = w22 - hval
    if w9 < 2:
        return None
    str_a = x21[1:1 + w9 - 1].decode("ascii")
    if len(str_a) != 32:
        return None
    try:
        return bytes.fromhex(str_a)
    except Exception:
        return None


def decrypt_sample(key, nonce, cipher):
    nblocks = (len(cipher) + 15) // 16
    full = bytearray(nblocks * 16)
    for k in range(nblocks):
        full[k * 16:k * 16 + 8] = bytes(nonce[:8])
        struct.pack_into(">Q", full, k * 16 + 8, k)
    cipher_ecb = AES.new(bytes(key), AES.MODE_ECB)
    ks = cipher_ecb.encrypt(bytes(full))
    result = bytearray(len(cipher))
    for i in range(len(cipher)):
        result[i] = cipher[i] ^ ks[i]
    return bytes(result)


def parse_boxes(data, start, end):
    boxes = []
    off = start
    while off + 8 <= end:
        size = struct.unpack(">I", data[off:off+4])[0]
        typ = data[off+4:off+8].decode("latin1")
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", data[off+8:off+16])[0]
            hdr = 16
        elif size == 0:
            size = end - off
        if size < hdr or off + size > end:
            break
        children = None
        if typ in ["moov", "trak", "mdia", "minf", "stbl", "edts", "dinf", "udta", "meta"]:
            children = parse_boxes(data, off + hdr, off + size)
        boxes.append({"typ": typ, "off": off, "size": size, "hdr": hdr, "children": children})
        off += size
    return boxes


def decrypt_mp4_file(src_path, dst_path, key):
    with open(src_path, "rb") as f:
        data = bytearray(f.read())
    total = len(data)
    top = parse_boxes(data, 0, total)
    moov = next((b for b in top if b["typ"] == "moov"), None)
    if not moov:
        raise Exception("no moov box")

    stbls = []
    def walk(boxes):
        for b in boxes:
            if b["typ"] == "stbl":
                stbls.append(b)
            if b["children"]:
                walk(b["children"])
    walk(top)

    track_info = []
    for stbl in stbls:
        children = {c["typ"]: c for c in stbl["children"]}
        stsz = children.get("stsz")
        stco = children.get("stco") or children.get("co64")
        stsc = children.get("stsc")
        senc = children.get("senc")
        sbgp = children.get("sbgp")
        if not stsz or not stco or not stsc:
            continue
        ss = struct.unpack(">I", data[stsz["off"]+12:stsz["off"]+16])[0]
        n = struct.unpack(">I", data[stsz["off"]+16:stsz["off"]+20])[0]
        if ss == 0:
            sizes = [struct.unpack(">I", data[stsz["off"]+20+i*4:stsz["off"]+24+i*4])[0] for i in range(n)]
        else:
            sizes = [ss] * n
        # stco 用 4 字节偏移，co64 用 8 字节偏移
        is_co64 = stco["typ"] == "co64"
        nc = struct.unpack(">I", data[stco["off"]+12:stco["off"]+16])[0]
        if is_co64:
            chunk_offs = [struct.unpack(">Q", data[stco["off"]+16+i*8:stco["off"]+24+i*8])[0] for i in range(nc)]
        else:
            chunk_offs = [struct.unpack(">I", data[stco["off"]+16+i*4:stco["off"]+20+i*4])[0] for i in range(nc)]
        ns = struct.unpack(">I", data[stsc["off"]+12:stsc["off"]+16])[0]
        stsc_tab = []
        for i in range(ns):
            fc = struct.unpack(">I", data[stsc["off"]+16+i*12:stsc["off"]+20+i*12])[0]
            spc = struct.unpack(">I", data[stsc["off"]+20+i*12:stsc["off"]+24+i*12])[0]
            stsc_tab.append((fc, spc))
        ivs = []
        if senc:
            sc = struct.unpack(">I", data[senc["off"]+12:senc["off"]+16])[0]
            senc_flags = struct.unpack(">I", data[senc["off"]+8:senc["off"]+12])[0]
            # flags bit 1 = per_sample_iv_size
            iv_size = 8
            if senc_flags & 0x000002:
                # per_sample_iv_size 紧跟在 sample_count 后面
                iv_size = data[senc["off"]+16]
                iv_data_start = senc["off"] + 17
            else:
                iv_data_start = senc["off"] + 16
            for i in range(sc):
                ivs.append(bytes(data[iv_data_start+i*iv_size:iv_data_start+(i+1)*iv_size]))
        chunk_spc = {}
        for i, (fc, spc) in enumerate(stsc_tab):
            nxt = stsc_tab[i+1][0] if i + 1 < len(stsc_tab) else nc + 1
            for ci in range(fc - 1, nxt - 1):
                chunk_spc[ci] = spc
        sample_offs = []
        si = 0
        for ci in range(nc):
            off = chunk_offs[ci]
            spc = chunk_spc.get(ci, 1)
            for _ in range(spc):
                if si >= n:
                    break
                sample_offs.append(off)
                off += sizes[si]
                si += 1
        track_info.append({"sizes": sizes, "offs": sample_offs, "ivs": ivs})

    for ti in track_info:
        for i in range(len(ti["offs"])):
            off = ti["offs"][i]
            sz = ti["sizes"][i]
            if off + sz > total or i >= len(ti["ivs"]):
                continue
            nonce = ti["ivs"][i][:8]
            cipher = bytes(data[off:off+sz])
            plain = decrypt_sample(key, nonce, cipher)
            data[off:off+sz] = plain

    # Build stsd patches first
    patches = {}
    def find_stsd(boxes):
        for b in boxes:
            if b["typ"] == "stsd":
                content = b["off"] + 8
                count = struct.unpack(">I", data[content+4:content+8])[0]
                p = content + 8
                entries = []
                for _ in range(count):
                    esize = struct.unpack(">I", data[p:p+4])[0]
                    etyp = data[p+4:p+8].decode("latin1")
                    if etyp in ("encv", "enca"):
                        hdr_size = 78 if etyp == "encv" else 28
                        if etyp == "encv":
                            is_h265 = False
                            q2 = p + 8 + hdr_size
                            while q2 + 8 <= p + esize:
                                s3 = struct.unpack(">I", data[q2:q2+4])[0]
                                t3 = data[q2+4:q2+8].decode("latin1")
                                if t3 == "hvcC":
                                    is_h265 = True
                                    break
                                if t3 == "avcC":
                                    break
                                q2 += s3
                            new_type = "hvc1" if is_h265 else "avc1"
                        else:
                            new_type = "mp4a"
                        entry = bytearray(8 + hdr_size)
                        entry[4:8] = new_type.encode("latin1")
                        entry[8:8+hdr_size] = data[p+8:p+8+hdr_size]
                        extra = bytearray()
                        q = p + 8 + hdr_size
                        while q + 8 <= p + esize:
                            s2 = struct.unpack(">I", data[q:q+4])[0]
                            t2 = data[q+4:q+8].decode("latin1")
                            if s2 == 1:
                                s2 = struct.unpack(">Q", data[q+8:q+16])[0]
                            elif s2 == 0:
                                s2 = p + esize - q
                            if t2 != "sinf":
                                extra += data[q:q+s2]
                            q += s2
                        full_entry = entry + extra
                        struct.pack_into(">I", full_entry, 0, len(full_entry))
                        entries.append(bytes(full_entry))
                    else:
                        entries.append(bytes(data[p:p+esize]))
                    p += esize
                stsd_hdr = bytearray(data[b["off"]:content+8])
                struct.pack_into(">I", stsd_hdr, 12, len(entries))
                result = bytearray(bytes(stsd_hdr) + b"".join(entries))
                struct.pack_into(">I", result, 0, len(result))
                patches[b["off"]] = bytes(result)
            if b["children"]:
                find_stsd(b["children"])
    find_stsd(top)

    def rebuild_box(box):
        children = box["children"]
        if not children:
            return patches.get(box["off"], bytes(data[box["off"]:box["off"]+box["size"]]))
        new_children = []
        for c in children:
            if c["typ"] in ["senc", "saio", "saiz", "sgpd", "sbgp"]:
                continue
            sub = rebuild_box(c)
            new_children.append(sub)
        body = b"".join(new_children)
        hdr = bytearray(data[box["off"]:box["off"]+box["hdr"]])
        if box["hdr"] == 8:
            struct.pack_into(">I", hdr, 0, box["hdr"] + len(body))
        else:
            struct.pack_into(">I", hdr, 0, 1)
            struct.pack_into(">Q", hdr, 8, 16 + len(body))
        return bytes(hdr) + body

    # First pass: calculate delta
    first_moov = rebuild_box(moov)
    delta = moov["size"] - len(first_moov)

    # Adjust stco/co64 chunk offsets in data
    def find_stco(boxes):
        for b in boxes:
            if b["typ"] in ("stco", "co64"):
                nc = struct.unpack(">I", data[b["off"]+12:b["off"]+16])[0]
                if b["typ"] == "stco":
                    for i in range(nc):
                        v = struct.unpack(">I", data[b["off"]+16+i*4:b["off"]+20+i*4])[0]
                        if v >= delta:
                            struct.pack_into(">I", data, b["off"]+16+i*4, v - delta)
                else:
                    for i in range(nc):
                        v = struct.unpack(">Q", data[b["off"]+16+i*8:b["off"]+24+i*8])[0]
                        if v >= delta:
                            struct.pack_into(">Q", data, b["off"]+16+i*8, v - delta)
            if b["children"]:
                find_stco(b["children"])
    find_stco(top)

    new_moov = rebuild_box(moov)
    with open(dst_path, "wb") as f:
        off = 0
        while off < total:
            size = struct.unpack(">I", data[off:off+4])[0]
            typ = data[off+4:off+8].decode("latin1")
            hdr = 8
            if size == 1:
                size = struct.unpack(">Q", data[off+8:off+16])[0]
                hdr = 16
            elif size == 0:
                size = total - off
            if typ == "moov":
                f.write(new_moov)
            else:
                f.write(data[off:off+size])
            off += size
