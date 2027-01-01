#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kh3d-undub - build a precise Japanese-voice undub of Kingdom Hearts 3D:
Dream Drop Distance (3DS, Europe En/Fr/De) from two user-supplied ROM dumps.

  kh3d-undub --jp  "KH3D (Japan).cci"  --eur "KH3D (Europe).cci" \
             --out "KH3D (Europe) [JP undub].cci" [--layeredfs DIR] \
             [--no-movies] [--report FILE] [--verify]

Everything is derived from the two input ROMs (decrypted / NoCrypto CCI).
This program contains no game data.  Python 3.8+, standard library only.

What it does (see README.md / FORMAT.md for details):
  * event scripts (@EXA in event.rbin): the Japanese script is used for every
    voiced cutscene (Japanese voice-cue timing, LIP/EYE keyframes, camera and
    motion timing), and the European En/Fr/De subtitle tracks are grafted
    into it, each subtitle retimed onto the Japanese line it belongs to.
  * voice streams sound/en/output/stream/vo_*.bcstm  <- Japanese streams.
  * somnium.bcsar: Japanese battle-voice wave archives and the Japanese
    event-SE data of the re-cut cutscenes are transplanted entry by entry,
    Japanese voice mix volumes are applied; SFX/BGM stay European.
  * movies: Japanese audio is muxed into the European video when both cuts
    are frame-identical; a re-cut movie is replaced by the Japanese movie.
  * rebuilds RomFS level 3, the IVFC hash tree, the NCCH RomFS superblock
    hash and the NCSD/NCCH sizes; optional LayeredFS mod folder for Azahar.
"""
import argparse
import bisect
import hashlib
import json
import os
import re
import struct
import sys
import time

VERSION = "1.3.0"
MU = 0x200
FPS = 30.0                      # @EXA timeline unit: 1/30 s
JP_TITLE = 0x000400000004EE00
JP_PRODUCT = "CTR-P-AKHJ"
EUR_TITLE = 0x0004000000095500
EUR_PRODUCT = "CTR-P-AKHP"
LANG_NAMES = {0x002: "ja", 0x102: "en", 0x202: "fr", 0x402: "de"}
BLOCK = 0x1000


def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]
def s32(b, o): return struct.unpack_from("<i", b, o)[0]
def align(x, a): return (x + a - 1) // a * a


class UndubError(Exception):
    pass


# --------------------------------------------------------------------------
# progress
# --------------------------------------------------------------------------
class Progress:
    def __init__(self, quiet=False):
        self.quiet = quiet
        self.t0 = time.time()
        self.last = 0

    def log(self, msg):
        if not self.quiet:
            sys.stderr.write("[%6.1fs] %s\n" % (time.time() - self.t0, msg))
            sys.stderr.flush()

    def bar(self, label, done, total):
        if self.quiet:
            return
        now = time.time()
        if done < total and now - self.last < 0.5:
            return
        self.last = now
        pct = 100.0 * done / total if total else 100.0
        sys.stderr.write("\r  %-28s %6.2f%%  (%d/%d MiB)" % (label, pct, done >> 20, total >> 20))
        if done >= total:
            sys.stderr.write("\n")
        sys.stderr.flush()


# --------------------------------------------------------------------------
# blobs: virtual files made of (file, offset, size) pieces and byte strings
# --------------------------------------------------------------------------
class Blob:
    def __init__(self, parts=None):
        self.parts = []
        self.size = 0
        for p in parts or []:
            self.add(p)

    def add(self, p):
        if isinstance(p, (bytes, bytearray)):
            if len(p):
                self.parts.append(bytes(p))
                self.size += len(p)
        else:
            fh, off, size = p
            if size:
                self.parts.append((fh, off, size))
                self.size += size
        return self

    def chunks(self, chunk=1 << 20):
        for p in self.parts:
            if isinstance(p, bytes):
                yield p
            else:
                fh, off, size = p
                pos = 0
                while pos < size:
                    n = min(chunk, size - pos)
                    fh.seek(off + pos)
                    d = fh.read(n)
                    if len(d) != n:
                        raise UndubError("short read")
                    yield d
                    pos += n

    def read(self):
        return b"".join(self.chunks())


# --------------------------------------------------------------------------
# CCI / NCSD / NCCH / RomFS reader
# --------------------------------------------------------------------------
class RomFile:
    __slots__ = ("path", "meta_pos", "off", "size", "abs")


class CCI:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        self.f.seek(0, 2)
        self.file_size = self.f.tell()
        self.f.seek(0)
        h = self.f.read(0x200)
        if h[0x100:0x104] != b"NCSD":
            raise UndubError("%s: not a CCI/NCSD image" % path)
        self.ncsd_hdr = h
        self.parts = [struct.unpack_from("<II", h, 0x120 + 8 * i) for i in range(8)]
        if not self.parts[0][1]:
            raise UndubError("%s: no partition 0" % path)
        self.ncch_off = self.parts[0][0] * MU
        self.f.seek(self.ncch_off)
        n = self.f.read(0x200)
        if n[0x100:0x104] != b"NCCH":
            raise UndubError("%s: partition 0 is not NCCH" % path)
        self.ncch_hdr = n
        self.product = n[0x150:0x160].split(b"\0")[0].decode("ascii", "replace")
        self.title_id = struct.unpack_from("<Q", n, 0x118)[0]
        self.program_id = struct.unpack_from("<Q", n, 0x118)[0]
        flags = n[0x188:0x190]
        self.nocrypto = bool(flags[7] & 0x04)
        self.romfs_rel = u32(n, 0x1B0) * MU
        self.romfs_size = u32(n, 0x1B4) * MU
        self.romfs_hash_size = u32(n, 0x1B8) * MU
        self.romfs_off = self.ncch_off + self.romfs_rel
        self.f.seek(self.romfs_off)
        iv = self.f.read(0x60)
        if iv[:4] != b"IVFC":
            raise UndubError("%s: RomFS IVFC magic missing (encrypted dump?)" % path)
        self.ivfc = iv
        self.master_size = u32(iv, 8)
        bs3 = 1 << u32(iv, 0x4C)
        self.lv3_off = self.romfs_off + align(0x60 + self.master_size, bs3)
        self.f.seek(self.lv3_off)
        lh = self.f.read(0x28)
        hdr = struct.unpack("<10I", lh)
        self.lv3_hdr = hdr
        self.lv3_data_off = hdr[9]
        self.f.seek(self.lv3_off)
        self.lv3_meta = bytearray(self.f.read(hdr[9]))
        self._parse_tree()

    def _parse_tree(self):
        hdr = self.lv3_hdr
        dmeta = bytes(self.lv3_meta[hdr[3]:hdr[3] + hdr[4]])
        fmeta_off, fmeta_len = hdr[7], hdr[8]
        cache = {0: ""}

        def dname(o):
            if o in cache:
                return cache[o]
            parent, sib, child, fil, hsib, nlen = struct.unpack_from("<6I", dmeta, o)
            nm = dmeta[o + 0x18:o + 0x18 + nlen].decode("utf-16le")
            p = dname(parent)
            r = (p + "/" + nm) if p else nm
            cache[o] = r
            return r

        self.files = []
        self.by_path = {}
        i = 0
        meta = self.lv3_meta
        while i + 0x20 <= fmeta_len:
            parent, sib, doff, dsize, hsib, nlen = struct.unpack_from("<IIQQII", meta, fmeta_off + i)
            name = bytes(meta[fmeta_off + i + 0x20:fmeta_off + i + 0x20 + nlen]).decode("utf-16le")
            d = dname(parent)
            rf = RomFile()
            rf.path = (d + "/" + name) if d else name
            rf.meta_pos = fmeta_off + i
            rf.off = doff
            rf.size = dsize
            rf.abs = self.lv3_off + self.lv3_data_off + doff
            self.files.append(rf)
            self.by_path[rf.path] = rf
            i += 0x20 + align(nlen, 4)

    def has(self, path):
        return path in self.by_path

    def read(self, path):
        rf = self.by_path[path]
        self.f.seek(rf.abs)
        d = self.f.read(rf.size)
        if len(d) != rf.size:
            raise UndubError("short read of %s" % path)
        return d

    def read_part(self, path, off, size):
        rf = self.by_path[path]
        self.f.seek(rf.abs + off)
        return self.f.read(size)

    def piece(self, path):
        rf = self.by_path[path]
        return (self.f, rf.abs, rf.size)


def check_inputs(jp, eur, prog):
    errs = []
    for rom, tid, prod, nm in ((jp, JP_TITLE, JP_PRODUCT, "JP"), (eur, EUR_TITLE, EUR_PRODUCT, "EUR")):
        if rom.program_id != tid:
            errs.append("%s ROM: title ID %016X, expected %016X" % (nm, rom.program_id, tid))
        if rom.product != prod:
            errs.append("%s ROM: product code %s, expected %s" % (nm, rom.product, prod))
        if not rom.nocrypto:
            errs.append("%s ROM: NCCH is encrypted; a decrypted (NoCrypto) dump is required" % nm)
    if errs:
        raise UndubError("\n".join(errs))
    prog.log("inputs OK: JP %s %016X, EUR %s %016X (both NoCrypto)" % (jp.product, jp.program_id, eur.product, eur.program_id))


# --------------------------------------------------------------------------
# CRAR archives (*.rbin)
# --------------------------------------------------------------------------
class CRAR:
    def __init__(self, data):
        if data[:4] != b"CRAR":
            raise UndubError("not a CRAR archive")
        self.data = data
        self.count = u16(data, 6)
        self.dstart = u32(data, 8)
        self.ents = []
        for i in range(self.count):
            h, no, sz, off = struct.unpack_from("<IIII", data, 0x20 + 16 * i)
            p = 0x24 + 16 * i + no          # name offset is self-relative
            nm = data[p:data.index(b"\0", p)].decode("latin1")
            # bit 31 of the size word is a per-entry flag (set on models)
            self.ents.append({"i": i, "hash": h, "name": nm, "size": sz & 0x7FFFFFFF,
                              "flag": sz & 0x80000000, "off": off})

    def get(self, i):
        e = self.ents[i]
        return self.data[e["off"]:e["off"] + e["size"]]

    def rebuild(self, replace):
        """replace: {entry index: bytes}. Keeps entry order, hashes and the
        data order; re-lays data 16-byte aligned like the original."""
        d = self.data
        out = bytearray(d[:self.dstart])
        order = sorted(range(self.count), key=lambda i: self.ents[i]["off"])
        pos = self.dstart
        newpos = {}
        for i in order:
            body = replace.get(i, self.get(i))
            pos = align(pos, 16)
            if len(out) < pos:
                out += b"\0" * (pos - len(out))
            newpos[i] = (pos, len(body))
            out += body
            pos += len(body)
        if len(d) % 16 == 0:
            out += b"\0" * (align(len(out), 16) - len(out))
        for i, (o, s) in newpos.items():
            struct.pack_into("<II", out, 0x20 + 16 * i + 8, s | self.ents[i]["flag"], o)
        return bytes(out)


# --------------------------------------------------------------------------
# @CTD message files
# --------------------------------------------------------------------------
def ctd_parse(d):
    if d[:4] != b"@CTD":
        return {}
    n = u16(d, 0xC)
    eo = u32(d, 0x10)
    out = {}
    for i in range(n):
        mid, to, so = struct.unpack_from("<IHH", d, eo + 8 * i)
        e = to
        while e + 1 < len(d) and d[e:e + 2] != b"\0\0":
            e += 2
        out[mid] = d[to:e].decode("utf-16le", "replace")
    return out


_STOP = {
    "en": (" the ", " you ", " and ", " to ", " is ", "n't", " what "),
    "fr": (" le ", " les ", " est ", " vous ", " je ", " pas ", " une ", " que "),
    "de": (" der ", " die ", " und ", " ich ", " nicht ", " das ", " ist ", " du "),
}


def ctd_language(msgs):
    txt = " " + " ".join(msgs.values()).lower().replace("\n", " ") + " "
    best, bs = None, 0
    for lang, words in _STOP.items():
        sc = sum(txt.count(w) for w in words)
        if sc > bs:
            best, bs = lang, sc
    return best


# --------------------------------------------------------------------------
# BCSTM
# --------------------------------------------------------------------------
def bcstm_info(h):
    if h[:4] != b"CSTM":
        return None
    ns = u16(h, 0x10)
    sec = {}
    for i in range(ns):
        sid, _, so, ss = struct.unpack_from("<HHII", h, 0x14 + 12 * i)
        sec[sid] = (so, ss)
    if 0x4000 not in sec:
        return None
    b = sec[0x4000][0] + 8
    o = s32(h, b + 4)
    si = b + o
    codec, loop, ch, _, rate, ls, le = struct.unpack_from("<BBBBIII", h, si)
    return {"codec": codec, "loop": loop, "ch": ch, "rate": rate, "samples": le}


def _dsp_decode_history(data, coefs, h1, h2, nsamp):
    """Decode nsamp DSP-ADPCM samples; return the final (yn1, yn2)."""
    p = 0
    out = 0
    while out < nsamp:
        hdr = data[p]
        sc = 1 << (hdr & 15)
        c1, c2 = coefs[2 * (hdr >> 4)], coefs[2 * (hdr >> 4) + 1]
        for k in range(14):
            if out >= nsamp:
                break
            b = data[p + 1 + k // 2]
            nib = (b >> 4) if k % 2 == 0 else (b & 15)
            if nib >= 8:
                nib -= 16
            v = (((nib * sc) << 11) + 1024 + c1 * h1 + c2 * h2) >> 11
            v = -32768 if v < -32768 else (32767 if v > 32767 else v)
            h2, h1 = h1, v
            out += 1
        p += 8
    return h1, h2


def bcstm_layout(h):
    """Parse the CSTM header fields used by the stream player."""
    ns = u16(h, 0x10)
    sec = {}
    for i in range(ns):
        sid, _, so, ss = struct.unpack_from("<HHII", h, 0x14 + 12 * i)
        sec[sid] = (so, ss)
    b = sec[0x4000][0] + 8
    si = b + s32(h, b + 4)
    ch = h[si + 2]
    le = u32(h, si + 12)
    nb, bsz, bsamp, lbs, lbsamp, lpad = struct.unpack_from("<6I", h, si + 16)
    return dict(sec=sec, si=si, ch=ch, le=le, nb=nb, bsz=bsz, bsamp=bsamp, lbs=lbs, lbsamp=lbsamp, lpad=lpad, info=b)


def bcstm_declared_samples(L):
    return (L["nb"] - 1) * L["bsamp"] + L["lbsamp"] if L["nb"] else 0


def jp_stream(rom, path, stats=None):
    """A JP .bcstm as a Blob, with the stream-info header normalized for the
    EUR sound library.  The JP encoder describes the last block wrongly:
      * normally it stores last-block samples 127 short of
        loop_end - (blocks-1)*block_samples  -> short lines are dropped and
        long ones lose their tail in the EUR runtime;
      * when the remainder exceeds one block (25 voice files) it declares one
        block too few with a full last block -> playback stops early.
    The header is rewritten the way the EUR encoder writes it (block count,
    last block samples/size/padded size, seek entry of the extra block,
    version 2.1).  The ADPCM data is untouched."""
    f, off, size = rom.piece(path)
    f.seek(off)
    head = f.read(min(0x200, size))
    if head[:4] != b"CSTM":
        return Blob([(f, off, size)])
    L = bcstm_layout(head)
    hlen = L["sec"][0x4002][0] + 0x20          # header up to the sample data
    f.seek(off)
    h = bytearray(f.read(hlen))
    L = bcstm_layout(h)
    si, le, nb, bsamp, bsz, ch = L["si"], L["le"], L["nb"], L["bsamp"], L["bsz"], L["ch"]
    changed = None
    if nb and le:
        rem = le - (nb - 1) * bsamp
        data_len = L["sec"][0x4002][1] - 0x20
        if 0 < rem <= bsamp:
            if L["lbsamp"] != rem:
                struct.pack_into("<I", h, si + 32, rem)
                changed = "last-block-samples"
        elif bsamp < rem <= 2 * bsamp and ch == 1:
            nlb = rem - bsamp
            nlbs = nlb // 14 * 8 + ((1 + (nlb % 14 + 1) // 2) if nlb % 14 else 0)
            npad = align(nlbs, 0x20)
            if nb * bsz + npad <= data_len and L["sec"][0x4001][1] - 8 >= 4 * (nb + 1):
                # history at the start of the new last block: decode block nb-1
                sk = L["sec"][0x4001][0] + 8
                y1, y2 = struct.unpack_from("<2h", h, sk + 4 * (nb - 1))
                ct = L["info"] + s32(h, L["info"] + 20)
                ci = ct + s32(h, ct + 8)
                ai = ci + s32(h, ci + 4)
                coefs = struct.unpack_from("<16h", h, ai)
                f.seek(off + hlen + (nb - 1) * bsz)
                blk = f.read(bsz)
                y1, y2 = _dsp_decode_history(blk, coefs, y1, y2, bsamp)
                struct.pack_into("<2h", h, sk + 4 * nb, y1, y2)
                struct.pack_into("<I", h, si + 16, nb + 1)
                struct.pack_into("<III", h, si + 28, nlbs, nlb, npad)
                changed = "extra-block"
            elif stats is not None:
                stats.setdefault("unfixable", []).append(path)
        elif stats is not None:
            stats.setdefault("unfixable", []).append(path)
    if changed:
        if h[8:12] == b"\x00\x00\x00\x02":
            h[8:12] = b"\x00\x00\x01\x02"
        if stats is not None:
            stats["normalized"] = stats.get("normalized", 0) + 1
            stats[changed] = stats.get(changed, 0) + 1
    if stats is not None:
        L2 = bcstm_layout(h)
        dec = bcstm_declared_samples(L2)
        stats.setdefault("checked", 0)
        stats["checked"] += 1
        if dec < le or (L2["nb"] - 1) * L2["bsz"] + L2["lpad"] > L2["sec"][0x4002][1] - 0x20:
            stats.setdefault("short_after_fix", []).append(path)
    return Blob([bytes(h), (f, off + hlen, size - hlen)])


def stream_durations(rom, lang):
    pre = "sound/%s/output/stream/" % lang
    out = {}
    for rf in rom.files:
        if rf.path.startswith(pre) and rf.path.endswith(".bcstm"):
            rom.f.seek(rf.abs)
            i = bcstm_info(rom.f.read(0x200))
            if i and i["rate"]:
                out[rf.path[len(pre):-6]] = dict(i, seconds=i["samples"] / float(i["rate"]), path=rf.path)
    return out


# --------------------------------------------------------------------------
# @EXA event scripts
# --------------------------------------------------------------------------
class EXA:
    """Read-only view of an @EXA script.  Layout facts used here:
       0x00 '@EXA', 0x04 version, 0x08 name[16], 0x18 string-table offset,
       0x1C length in frames (1/30 s).  The body is a serialized object tree
       of little-endian u32 words; strings are referenced by their offset in
       the string table.  Patterns relied upon:
         voice list  : u32 n, n x (u32 start, u32 end, strref "vo_...")
         face keys   : u32 t0, u32 t1, strref "LIP"/"EYE", strref "LIP_x"/"EYE_x"
         subtitles   : u32 nvar, nvar x (u32 lang, u32 n,
                       n x (u32 start, u32 end, u32 msgid, u32 strref))
                       lang 0x002 ja, 0x102 en, 0x202 fr, 0x402 de."""

    def __init__(self, data, name=""):
        if data[:4] != b"@EXA":
            raise UndubError("not @EXA")
        self.d = data
        self.name = name or data[8:24].split(b"\0")[0].decode("latin1")
        self.so = u32(data, 0x18)
        self.length = u32(data, 0x1C)
        st = data[self.so:]
        self.str_at = {}
        p = 0
        for s in st.split(b"\0"):
            self.str_at.setdefault(p, s.decode("latin1"))
            p += len(s) + 1
        self.nwords = self.so // 4

    def w(self, o):
        return u32(self.d, o)

    def strings(self):
        return set(v for v in self.str_at.values() if v)

    def s(self, v):
        return self.str_at.get(v)

    # -- subtitle blocks
    def subtitle_blocks(self):
        d, so = self.d, self.so
        res = []
        i = 0x20
        while i < so - 12:
            n = u32(d, i)
            if 1 <= n <= 8:
                lang0 = u32(d, i + 4)
                if (lang0 & 0xFF) == 2 and (lang0 >> 8) in (0, 1, 2, 4):
                    p = i + 4
                    ok = True
                    variants = []
                    for _ in range(n):
                        if p + 8 > so:
                            ok = False
                            break
                        lang, c = u32(d, p), u32(d, p + 4)
                        if (lang & 0xFF) != 2 or (lang >> 8) not in (0, 1, 2, 4) or c > 1000 or p + 8 + 16 * c > so:
                            ok = False
                            break
                        ents = []
                        for e in range(c):
                            st, en, m, z = struct.unpack_from("<4I", d, p + 8 + 16 * e)
                            if z > 0x100000 or not (m == 0 or 0x01000000 <= m < 0x20000000) or en < st or en > 200000:
                                ok = False
                                break
                            ents.append((st, en, m, z))
                        if not ok:
                            break
                        variants.append((lang, ents))
                        p += 8 + 16 * c
                    if ok and variants and any(m for _, es in variants for (_, _, m, _) in es):
                        res.append({"start": i, "end": p, "variants": variants})
                        i = p
                        continue
            i += 4
        return res

    # -- voice cues
    def voice_cues(self):
        d, so = self.d, self.so
        sat = self.str_at
        res = []
        i = 0x20
        while i < so - 16:
            c = u32(d, i)
            if 1 <= c <= 300 and i + 4 + 12 * c <= so:
                ok = True
                anyvo = False
                ents = []
                for k in range(c):
                    b = i + 4 + 12 * k
                    st, en, nm = u32(d, b), u32(d, b + 4), u32(d, b + 8)
                    s = sat.get(nm) if nm else None
                    if s is None or not (s.startswith("vo_") or s == "") or st > en or en > 200000:
                        ok = False
                        break
                    if s:
                        anyvo = True
                    ents.append((st, en, s, b))
                if ok and anyvo:
                    res.extend(e for e in ents if e[2])
                    i += 4 + 12 * c
                    continue
            i += 4
        return res

    # -- facial keys
    def face_keys(self, kind="LIP"):
        d, so, sat = self.d, self.so, self.str_at
        out = []
        for i in range(0x20, so - 12, 4):
            a, b = u32(d, i + 8), u32(d, i + 12)
            sa = sat.get(a)
            if sa == kind:
                sb = sat.get(b)
                t0, t1 = u32(d, i), u32(d, i + 4)
                if t0 <= t1 < 200000 and sb and (sb.startswith(kind + "_") or (kind == "LIP" and re.match(r"EX\d", sb))):
                    out.append((t0, t1, sb, i))
        return out


TALK_RE = re.compile(r"TALK|ONEWORD|^LIP_OPEN$|^LIP_HALF$|^LIP_[AEIOU]_(OPEN|HALF|TALK)")


def lip_tracks(exa):
    """Group LIP keys into tracks (consecutive 16-byte records)."""
    keys = exa.face_keys("LIP")
    tracks = []
    cur = []
    for k in keys:
        if cur and k[3] != cur[-1][3] + 16:
            tracks.append(cur)
            cur = []
        cur.append(k)
    if cur:
        tracks.append(cur)
    return tracks


def talk_intervals(exa):
    """Intervals [t0,t1) where some LIP track is in a talking state."""
    out = []
    for tr in lip_tracks(exa):
        for j, (t0, t1, st, _) in enumerate(tr):
            nxt = tr[j + 1][0] if j + 1 < len(tr) else exa.length
            if TALK_RE.search(st):
                out.append((t0, max(nxt, t1)))
    return out


def union_len(iv, a, b):
    segs = sorted((max(s, a), min(e, b)) for s, e in iv if e > a and s < b)
    tot = 0
    cs = ce = None
    for s, e in segs:
        if cs is None or s > ce:
            if cs is not None:
                tot += ce - cs
            cs, ce = s, e
        else:
            ce = max(ce, e)
    if cs is not None:
        tot += ce - cs
    return tot


# --------------------------------------------------------------------------
# subtitle retiming
# --------------------------------------------------------------------------
class Warp:
    """Monotone piecewise-linear map from the EUR timeline to the JP timeline."""

    def __init__(self, anchors, len_e, len_j):
        pts = {}
        for te, tj in anchors:
            pts.setdefault(te, []).append(tj)
        pts.setdefault(0, [0])
        pts.setdefault(len_e, [len_j])
        xs = sorted(pts)
        ys = [sum(pts[x]) / float(len(pts[x])) for x in xs]
        # longest non-decreasing chain (drop contradicting anchors)
        n = len(xs)
        best = [1] * n
        prev = [-1] * n
        for i in range(n):
            for j in range(max(0, i - 200), i):
                if ys[j] <= ys[i] and best[j] + 1 > best[i]:
                    best[i] = best[j] + 1
                    prev[i] = j
        k = max(range(n), key=lambda i: (best[i], -i))
        chain = []
        while k >= 0:
            chain.append(k)
            k = prev[k]
        chain.reverse()
        self.xs = [xs[i] for i in chain]
        self.ys = [ys[i] for i in chain]

    def __call__(self, t):
        xs, ys = self.xs, self.ys
        if t <= xs[0]:
            return ys[0] + (t - xs[0])
        if t >= xs[-1]:
            return ys[-1] + (t - xs[-1])
        k = bisect.bisect_right(xs, t) - 1
        x0, x1, y0, y1 = xs[k], xs[k + 1], ys[k], ys[k + 1]
        if x1 == x0:
            return y0
        return y0 + (t - x0) * (y1 - y0) / float(x1 - x0)


GAP = 20  # frames: max gap for a continuation piece to stay with its line


def _best_cue(cues, s, e):
    best, bo = None, 0
    for c in cues:
        ov = min(e, max(c[1], c[0] + 1)) - max(s, c[0])
        if ov > bo:
            best, bo = c, ov
    return best


def retime_variant(ents, sj, warp, has_text, se2map=None, ecues=(), jcue=None):
    """ents: EUR entries (s,e,id,z) of one language (any block, sorted by
    start); sj: JP lang-2 entries (s,e,id,z) on the JP timeline;
    has_text(id) -> bool for this language's CTD.
    Returns (entries aligned with ents, methods, added JP-timed entries as
    (index in sj, entry))."""
    jpos = {}
    for k, (s, e, m, z) in enumerate(sj):
        if m:
            jpos.setdefault(m, []).append(k)
    used = {}
    n = len(ents)
    anchor = [None] * n
    for k, (s, e, m, z) in enumerate(ents):
        if m in jpos:
            u = used.get(m, 0)
            if u < len(jpos[m]):
                anchor[k] = jpos[m][u]
                used[m] = u + 1
    unit_of = [None] * n
    for k in range(n):
        if anchor[k] is not None:
            unit_of[k] = k
    jcue = jcue or {}
    cue_of = [_best_cue(ecues, x[0], x[1]) for x in ents]
    vmap = {}
    for k in range(n):
        if unit_of[k] is not None or not ents[k][2]:
            continue
        s, e = ents[k][0], ents[k][1]
        c = cue_of[k]
        prev_ok = k > 0 and unit_of[k - 1] is not None
        next_ok = k + 1 < n and anchor[k + 1] is not None
        gp = s - ents[k - 1][1] if prev_ok else None
        gn = ents[k + 1][0] - e if next_ok else None
        same_prev = prev_ok and c is not None and cue_of[unit_of[k - 1]] is c
        same_next = next_ok and c is not None and cue_of[k + 1] is c
        if same_prev and (gp is None or gp <= 3 * GAP):
            unit_of[k] = unit_of[k - 1]
        elif same_next and (gn is None or gn <= 3 * GAP):
            unit_of[k] = k + 1
        elif c is not None and c[2] in jcue:
            vmap[k] = c                     # own voice line: follow its JP cue
        elif c is None and gp is not None and gp <= GAP and (gn is None or gp <= gn):
            unit_of[k] = unit_of[k - 1]
        elif c is None and gn is not None and gn <= GAP:
            unit_of[k] = k + 1
    present = set(a for a in anchor if a is not None)
    target = {}
    for k in range(n):
        if anchor[k] is not None:
            target[k] = [sj[anchor[k]][0], sj[anchor[k]][1]]
    added = []
    for jk, (s, e, m, z) in enumerate(sj):
        if jk in present or not m:
            continue
        # the language merged this line into a neighbour: find the unit that
        # covers the line's EUR time and stretch its JP span over it
        best, bo = None, 0
        if se2map and m in se2map:
            es_, ee_ = se2map[m]
            for k in target:
                ks = [q for q in range(n) if unit_of[q] == k]
                us = min(ents[q][0] for q in ks)
                ue = max(ents[q][1] for q in ks)
                ov = min(ue, ee_) - max(us, es_)
                if ov > bo:
                    best, bo = k, ov
        if best is not None:
            target[best][0] = min(target[best][0], s)
            target[best][1] = max(target[best][1], e)
        elif has_text(m):
            # line absent from this language's track but its text exists:
            # show it on the Japanese line's own window
            added.append((jk, (s, e, m, z)))
    groups = {}
    for k in range(n):
        if unit_of[k] is not None:
            groups.setdefault(unit_of[k], []).append(k)
    out = list(ents)
    how = ["warp"] * n
    for ak, ks in groups.items():
        ts, te = target[ak]
        if len(ks) == 1:
            s, e, m, z = ents[ks[0]]
            out[ks[0]] = (int(ts), int(te), m, z)
            how[ks[0]] = "jp-line"
            continue
        us = ents[ks[0]][0]
        ue = ents[ks[-1]][1]
        span = float(max(1, ue - us))
        for k in ks:
            s, e, m, z = ents[k]
            ns = ts + (s - us) * (te - ts) / span
            ne = ts + (e - us) * (te - ts) / span
            out[k] = (int(round(ns)), int(round(ne)), m, z)
            how[k] = "jp-line-split"
        s, e, m, z = out[ks[0]]
        out[ks[0]] = (int(ts), e, m, z)
        s, e, m, z = out[ks[-1]]
        out[ks[-1]] = (s, int(te), m, z)
    for k in range(n):
        if unit_of[k] is None and k in vmap:
            s, e, m, z = ents[k]
            c = vmap[k]
            js, je = jcue[c[2]]
            sc = (je - js) / float(max(1, c[1] - c[0]))
            ns = js + (s - c[0]) * sc
            ne = js + (e - c[0]) * sc
            out[k] = (max(0, int(round(ns))), max(0, int(round(max(ne, ns + 1)))), m, z)
            how[k] = "jp-voice-cue"
        elif unit_of[k] is None:
            s, e, m, z = ents[k]
            ns = int(round(warp(s)))
            ne = int(round(warp(e)))
            if ne - ns < min(e - s, 30):
                ne = ns + min(e - s, 30)
            out[k] = (max(0, ns), max(0, ne), m, z)
    return out, how, added


def tidy(ents):
    ents = sorted(ents, key=lambda x: (x[0], x[1]))
    out = []
    for k, (s, e, m, z) in enumerate(ents):
        if e < s:
            e = s
        if k + 1 < len(ents) and e > ents[k + 1][0] >= s:
            e = ents[k + 1][0]
        out.append((s, e, m, z))
    return out


def pack_block(variants):
    b = bytearray(struct.pack("<I", len(variants)))
    for lang, ents in variants:
        b += struct.pack("<II", lang, len(ents))
        for s, e, m, z in ents:
            b += struct.pack("<4I", s, e, m, z)
    return bytes(b)


def match_blocks(jb, eb):
    """Pair JP subtitle blocks with EUR blocks by message-id overlap."""
    def ids(blk, prefer2):
        for lang, es in blk["variants"]:
            if lang == 2 and prefer2:
                return set(m for _, _, m, _ in es if m)
        return set(m for _, es in blk["variants"] for _, _, m, _ in es if m)
    pairs = []
    used = set()
    for a, J in enumerate(jb):
        ja = ids(J, True)
        best, bs = None, 0.0
        for b, E in enumerate(eb):
            if b in used:
                continue
            ea = ids(E, True)
            sc = len(ja & ea) / float(len(ja | ea) or 1)
            if sc > bs:
                best, bs = b, sc
        if best is not None and bs > 0:
            used.add(best)
            pairs.append((a, best))
    return pairs, [b for b in range(len(eb)) if b not in used]


def merge_event(jx, ex, ctd_text, jp_dur=None):
    """Return (merged bytes, info dict)."""
    jb = jx.subtitle_blocks()
    eb = ex.subtitle_blocks()
    pairs, eonly = match_blocks(jb, eb)
    anchors = []
    jv = {}
    for s, e, nm, _ in jx.voice_cues():
        jv.setdefault(nm, []).append(s)
    ev = {}
    for s, e, nm, _ in ex.voice_cues():
        ev.setdefault(nm, []).append(s)
    for nm in jv:
        if nm in ev and len(jv[nm]) == 1 and len(ev[nm]) == 1:
            anchors.append((ev[nm][0], jv[nm][0]))
    # JP lang-2 lines (JP timeline) and EUR lang-2 lines (EUR timeline).
    # A block may hold several tracks per language (parallel lines).
    sj, sj_tag, se2 = [], [], []
    for a, b in pairs:
        jslots = [es for l, es in jb[a]["variants"] if l == 2]
        if not jslots:
            jslots = [es for l, es in eb[b]["variants"] if l == 2]
        for v, es in enumerate(jslots):
            sj.extend(es)
            sj_tag.extend([(a, v)] * len(es))
        for l, es in eb[b]["variants"]:
            if l == 2:
                se2.extend(es)
    jm = {}
    for s, e, m, z in sj:
        jm.setdefault(m, []).append((s, e))
    em = {}
    for s, e, m, z in se2:
        em.setdefault(m, []).append((s, e))
    for m in jm:
        if m and m in em and len(jm[m]) == 1 and len(em[m]) == 1:
            anchors.append((em[m][0][0], jm[m][0][0]))
            anchors.append((em[m][0][1], jm[m][0][1]))
    warp = Warp(anchors, ex.length, jx.length)
    se2map = dict((m, v[0]) for m, v in em.items() if m and len(v) == 1)
    ecues = [(c[0], c[1], c[2]) for c in ex.voice_cues()]
    jcl = {}
    for c in jx.voice_cues():
        jcl.setdefault(c[2], []).append((c[0], c[1]))
    ecl = {}
    for c in ecues:
        ecl.setdefault(c[2], []).append(c)
    jcue = dict((k, v[0]) for k, v in jcl.items() if len(v) == 1 and len(ecl.get(k, ())) == 1)
    ecues = [c for c in ecues if c[2] in jcue] + [c for c in ecues if c[2] not in jcue]
    info = {"blocks": len(jb), "eur_blocks": len(eb), "eur_only_blocks": len(eonly), "methods": {}}
    langs = []
    for a, b in pairs:
        for lang, _ in eb[b]["variants"]:
            if lang != 2 and lang not in langs:
                langs.append(lang)
    pair_of = dict(pairs)
    newv = {}          # (jp block a, eur slot index) -> entries
    for lang in langs:
        ln = LANG_NAMES.get(lang, hex(lang))
        tagged = []
        for a, b in pairs:
            for i, (l, es) in enumerate(eb[b]["variants"]):
                if l == lang:
                    newv.setdefault((a, i), [])
                    for x in es:
                        tagged.append((x, (a, i)))
        tagged.sort(key=lambda t: (t[0][0], t[0][1]))
        ents = [t[0] for t in tagged]
        r, how, added = retime_variant(ents, sj, warp, (lambda m, ln=ln: bool(ctd_text(ln, m))), se2map,
                                       ecues, jcue)
        for (x, tag), y in zip(tagged, r):
            newv[tag].append(y)
        for jk, y in added:
            a, v = sj_tag[jk]
            b = pair_of[a]
            jids = set(m for (aa, vv), (s, e, m, z) in zip(sj_tag, sj) if (aa, vv) == (a, v))
            best, bs = None, -1
            for i, (l, es) in enumerate(eb[b]["variants"]):
                if l == lang:
                    sc = len(jids & set(m for _, _, m, _ in es))
                    if sc > bs:
                        best, bs = i, sc
            if best is not None:
                newv[(a, best)].append(y)
                how.append("jp-line-added")
        for h in how:
            info["methods"][h] = info["methods"].get(h, 0) + 1
    new = bytearray(jx.d)
    edits = []
    for a, b in pairs:
        J = jb[a]
        jslots = [es for l, es in J["variants"] if l == 2]
        variants = []
        k2 = 0
        for i, (lang, ents) in enumerate(eb[b]["variants"]):
            if lang == 2:
                variants.append((2, jslots[k2] if k2 < len(jslots) else ents))
                k2 += 1
            else:
                variants.append((lang, tidy(newv.get((a, i), []))))
        edits.append((J["start"], J["end"], pack_block(variants)))
    for st, en, blob in sorted(edits, reverse=True):
        new[st:en] = blob
    struct.pack_into("<I", new, 0x18, jx.so + len(new) - len(jx.d))
    return bytes(new), info


# --------------------------------------------------------------------------
# BCSAR (somnium.bcsar)
# --------------------------------------------------------------------------
class SAR:
    def __init__(self, head, fh=None, base=0, size=0):
        """head: bytes covering header + STRG + INFO; data lives in fh."""
        d = head
        if d[:4] != b"CSAR":
            raise UndubError("not CSAR")
        self.d = d
        self.fh, self.base, self.total = fh, base, size
        ns = u16(d, 0x10)
        self.sec = {}
        for i in range(ns):
            sid, _, so, ss = struct.unpack_from("<HHII", d, 0x14 + 12 * i)
            self.sec[sid] = (so, ss)
        so, _ = self.sec[0x2000]
        b = so + 8
        st = b + s32(d, b + 4)
        n = u32(d, st)
        self.strings = []
        for i in range(n):
            off = s32(d, st + 4 + 12 * i + 4)
            sz = u32(d, st + 4 + 12 * i + 8)
            self.strings.append(d[st + off:st + off + sz - 1].decode("ascii", "replace"))
        io, _ = self.sec[0x2001]
        ib = io + 8
        refs = {}
        for i in range(8):
            t = u16(d, ib + 8 * i)
            refs[t] = ib + s32(d, ib + 8 * i + 4)

        def tbl(t):
            base_ = refs[t]
            cnt = u32(d, base_)
            return [base_ + s32(d, base_ + 4 + 8 * k + 4) for k in range(cnt)]
        self.sound_offs = tbl(0x2100)
        self.bank_offs = tbl(0x2101)
        self.warc_offs = tbl(0x2103)
        self.file_offs = tbl(0x2106)
        self.fo = self.sec[0x2002][0]
        self.fb = self.fo + 8
        self.files = []
        for fo in self.file_offs:
            ty = u16(d, fo)
            o = s32(d, fo + 4)
            p = fo + o
            if ty == 0x220C:
                self.files.append(("int", p, u32(d, p + 4), u32(d, p + 8)))
            elif ty == 0x220D:
                self.files.append(("ext", p, d[p:d.index(b"\0", p)].decode("ascii", "replace")))
            else:
                self.files.append(("?", p))
        self.names = {}
        for i in range(len(self.sound_offs)):
            nm = self.sound_name(i)
            if nm:
                self.names[nm] = i

    def sound_name(self, i):
        o = self.sound_offs[i]
        flags = u32(self.d, o + 0x14)
        if flags & 1:
            sid = u32(self.d, o + 0x18)
            if sid < len(self.strings):
                return self.strings[sid]
        return None

    def sound(self, i):
        o = self.sound_offs[i]
        d = self.d
        return {"fid": u32(d, o), "vol_off": o + 8, "vol": d[o + 8],
                "dtype": u16(d, o + 0xC), "detail": o + s32(d, o + 0x10)}

    def file_bytes(self, fid):
        f = self.files[fid]
        if f[0] != "int" or f[2] == 0xFFFFFFFF:
            return None
        self.fh.seek(self.base + self.fb + f[2])
        return self.fh.read(f[3])

    def seq_banks(self, i):
        s = self.sound(i)
        if s["dtype"] != 0x2203:
            return []
        d = self.d
        det = s["detail"]
        bt = det + s32(d, det + 4)
        nb = u32(d, bt)
        return [u32(d, bt + 4 + 4 * k) & 0xFFFFFF for k in range(nb) if u32(d, bt + 4 + 4 * k) >> 24 == 3]


def load_sar(rom, path):
    rf = rom.by_path[path]
    rom.f.seek(rf.abs)
    h = rom.f.read(0x40)
    ns = u16(h, 0x10)
    fo = None
    for i in range(ns):
        sid, _, so, ss = struct.unpack_from("<HHII", h, 0x14 + 12 * i)
        if sid == 0x2002:
            fo = so
    rom.f.seek(rf.abs)
    head = rom.f.read(fo + 8)
    return SAR(head, rom.f, rf.abs, rf.size)


def bank_warc_refs(cbnk):
    ws = set()
    for k in range(0, len(cbnk) - 8, 4):
        v = u32(cbnk, k)
        if v >> 24 == 5:
            ws.add(v & 0xFFFFFF)
    return ws


def cwar_count(cwar):
    if cwar[:4] != b"CWAR":
        return None
    ns = u16(cwar, 0x10)
    for i in range(ns):
        sid, _, so, ss = struct.unpack_from("<HHII", cwar, 0x14 + 12 * i)
        if sid == 0x6800:
            return u32(cwar, so + 8)
    return None


def plan_bcsar(jp, eur, jsar, esar, jp_events, prog):
    """Decide which internal files and volumes to take from JP."""
    nj = sum(1 for f in jsar.files if f[0] == "int")
    ne = sum(1 for f in esar.files if f[0] == "int")
    ij = [i for i, f in enumerate(jsar.files) if f[0] == "int"]
    ie = [i for i, f in enumerate(esar.files) if f[0] == "int"]
    out = {"replace": {}, "volumes": {}, "notes": []}
    if nj != ne:
        out["notes"].append("internal file counts differ (%d/%d): no internal transplant" % (nj, ne))
        return out
    # users of files (EUR structure)
    warc_file = {u32(esar.d, o): wi for wi, o in enumerate(esar.warc_offs)}
    bank_file = {u32(esar.d, o): bi for bi, o in enumerate(esar.bank_offs)}
    file_users = {}
    bank_users = {}
    for i in range(len(esar.sound_offs)):
        nm = esar.sound_name(i) or ""
        s = esar.sound(i)
        file_users.setdefault(s["fid"], set()).add(nm)
        for b in esar.seq_banks(i):
            bank_users.setdefault(b, set()).add(nm)
    for fid, bi in bank_file.items():
        file_users.setdefault(fid, set()).update(bank_users.get(bi, ()))
    warc_users = {}
    bank_bytes_cache = {}
    for fid, bi in bank_file.items():
        bb = esar.file_bytes(fid)
        if not bb:
            continue
        bank_bytes_cache[fid] = bb
        for w in bank_warc_refs(bb):
            warc_users.setdefault(w, set()).update(bank_users.get(bi, ()))
    for fid, wi in warc_file.items():
        file_users.setdefault(fid, set()).update(warc_users.get(wi, ()))

    def ev_of(nm):
        m = re.match(r"se_ev_([a-z]{2}\d{3})_", nm)
        return m.group(1) if m else None
    n_done = 0
    for k, (a, b) in enumerate(zip(ij, ie)):
        da = jsar.file_bytes(a)
        db = esar.file_bytes(b)
        if da is None or db is None or da == db or da[:4] != db[:4]:
            continue
        kind = da[:4].decode("latin1")
        if kind not in ("CWAR", "CSEQ", "CBNK"):
            continue
        users = set(u for u in file_users.get(b, ()) if u)
        reason = None
        if users and all(u.startswith("vo_") for u in users):
            reason = "voice"
        elif users and all(ev_of(u) and ev_of(u) in jp_events for u in users):
            reason = "event-se:" + ",".join(sorted(set(ev_of(u) for u in users)))
        if reason:
            out["replace"][b] = {"jp_fid": a, "kind": kind, "reason": reason,
                                 "size_jp": len(da), "size_eur": len(db), "users": sorted(users)[:4] + (["..."] if len(users) > 4 else [])}
            n_done += 1
        else:
            out["notes"].append("kept EUR %s file %d (users: %s)" % (kind, b, ",".join(sorted(users)[:5])))
    # consistency: a replaced bank must only reference waves that exist
    for b, r in out["replace"].items():
        if r["kind"] != "CBNK":
            continue
        bb = jsar.file_bytes(r["jp_fid"])
        for w in bank_warc_refs(bb):
            fidw = u32(esar.d, esar.warc_offs[w]) if w < len(esar.warc_offs) else None
            if fidw is not None and fidw not in out["replace"]:
                out["notes"].append("bank %d uses warc %d which stays EUR" % (b, w))
    # mix volumes of Japanese voice lines (and of transplanted event SE)
    repl_users = set(u for r in out["replace"].values() for u in r["users"])
    for nm, i in esar.names.items():
        if nm in jsar.names and (nm.startswith("vo_") or nm in repl_users or (ev_of(nm) in jp_events and esar.files[esar.sound(i)["fid"]][0] == "ext")):
            vj = jsar.sound(jsar.names[nm])["vol"]
            ve = esar.sound(i)["vol"]
            if vj != ve:
                out["volumes"][nm] = (i, ve, vj)
    kinds = {}
    for r in out["replace"].values():
        k = r["reason"].split(":")[0] + "/" + r["kind"]
        kinds[k] = kinds.get(k, 0) + 1
    prog.log("bcsar: %d internal files from JP (%s), %d volume bytes" % (
        n_done, ", ".join("%s x%d" % kv for kv in sorted(kinds.items())), len(out["volumes"])))
    return out


def build_bcsar(eur, path, esar, jsar, plan, extra_volumes):
    """Return a Blob for the patched EUR bcsar."""
    head = bytearray(esar.d)
    for nm, (i, ve, vj) in list(plan["volumes"].items()) + list(extra_volumes.items()):
        head[esar.sound(i)["vol_off"]] = vj
    rf = eur.by_path[path]
    ints = [(f[2], f[3], fid, f[1]) for fid, f in enumerate(esar.files) if f[0] == "int" and f[2] != 0xFFFFFFFF]
    ints.sort()
    fo = esar.fo
    fb = esar.fb
    blob = Blob()
    newoff = {}
    pos = fb + (ints[0][0] if ints else 0)       # absolute offset in new file
    body = []                                    # (abs pos, part)
    seen = {}
    for off, size, fid, refpos in ints:
        key = (off, size)
        if key in seen and fid not in plan["replace"]:
            newoff[fid] = seen[key]
            continue
        pos = align(pos, 0x20)
        if fid in plan["replace"]:
            jf = plan["replace"][fid]["jp_fid"]
            f = jsar.files[jf]
            part = (jsar.fh, jsar.base + jsar.fb + f[2], f[3])
            nsize = f[3]
        else:
            part = (eur.f, rf.abs + fb + off, size)
            nsize = size
        newoff[fid] = (pos - fb, nsize)
        seen[key] = newoff[fid]
        body.append((pos, part))
        pos += nsize
    end = align(pos, 0x20)
    for fid, (o, s) in newoff.items():
        refpos = esar.files[fid][1]
        struct.pack_into("<II", head, refpos + 4, o, s)
    # section sizes
    ns = u16(head, 0x10)
    for i in range(ns):
        sid = u16(head, 0x14 + 12 * i)
        if sid == 0x2002:
            struct.pack_into("<I", head, 0x14 + 12 * i + 8, end - fo)
    struct.pack_into("<I", head, fo + 4, end - fo)
    struct.pack_into("<I", head, 0xC, end)
    blob.add(bytes(head))
    cur = len(head)
    for p, part in body:
        if p > cur:
            blob.add(b"\0" * (p - cur))
            cur = p
        blob.add(part)
        cur += part[2]
    if end > cur:
        blob.add(b"\0" * (end - cur))
    return blob


# --------------------------------------------------------------------------
# MOFLEX (MobiClip) movies
# --------------------------------------------------------------------------
class _Bits:
    def __init__(self, d, p):
        self.d, self.p, self.last, self.n = d, p, 0, 0

    def bit(self):
        if self.n % 8 == 0:
            self.last = self.d[self.p]
            self.p += 1
        b = (self.last >> (7 - self.n % 8)) & 1
        self.n += 1
        return b

    def bits(self, k):
        v = 0
        for _ in range(k):
            v = 2 * v + self.bit()
        return v

    def length(self):
        n = 1
        while self.bit() == 0:
            n += 1
        return n


def moflex_packets(fh, base, size):
    """List of (stream index, abs data offset, length, endframe) and the
    stream table {index: type}.  Blocks of the size announced by the last
    sync header (0x4C32); a block may start with a sync header carrying the
    stream records, then a flags byte, then bit-packed sub-packet headers."""
    pkts = []
    streams = {}
    pos = 0
    bsize = None
    while pos + 1 < size:
        fh.seek(base + pos)
        q = 0
        head = fh.read(16)
        if head[:2] == b"\x4c\x32":
            bsize = struct.unpack_from(">H", head, 12)[0] + 1
            q = 14
        elif bsize is None:
            raise UndubError("moflex: no sync at start")
        fh.seek(base + pos)
        blk = fh.read(min(bsize + 0x40, size - pos))
        if q:
            while True:
                def vb():
                    nonlocal q
                    x = blk[q]
                    q += 1
                    if not x & 0x80:
                        return x
                    v = (x & 0x7F) << 7
                    x = blk[q]
                    q += 1
                    if not x & 0x80:
                        return v | x
                    v = ((x & 0x7F) | v) << 7
                    x = blk[q]
                    q += 1
                    if not x & 0x80:
                        return v | x
                    v = (((x & 0x7F) | v) << 7) | blk[q]
                    q += 1
                    return v
                typ = vb()
                ssz = vb()
                if typ == 0:
                    q += ssz
                    break
                if typ in (1, 2, 3, 4):
                    streams.setdefault(blk[q], {1: "video", 3: "video", 2: "audio", 4: "data"}[typ])
                q += ssz
        if q >= len(blk):
            break
        flags = blk[q]
        q += 1
        if flags & 2:
            q += 2
        while q < bsize and q < len(blk) and blk[q]:
            br = _Bits(blk, q)
            bits = br.length()
            si = br.bits(bits)
            endf = br.bit()
            if endf:
                bits = br.length()
                br.bits(bits)
                br.bit()
                bits = br.length()
                br.bits(bits * 2 + 26)
            psz = br.bits(13) + 1
            q = br.p
            if si not in streams:
                raise UndubError("moflex: bad stream index %d at %d" % (si, pos + q))
            pkts.append((si, base + pos + q, psz, endf))
            q += psz
        if flags % 2 == 0:
            pos += bsize
        else:
            pos += q + (1 if q < bsize and q < len(blk) and blk[q] == 0 else 0)
    return pkts, streams


def _frames(pk, st, kind):
    out = []
    cur = 0
    for si, off, ln, endf in pk:
        if st.get(si) != kind:
            continue
        cur += ln
        if endf:
            out.append(cur)
            cur = 0
    return out


def plan_movie(jp, eur, jpath, epath):
    jf, jo, js = jp.piece(jpath)
    ef, eo, es = eur.piece(epath)
    jpk, jst = moflex_packets(jf, jo, js)
    epk, est = moflex_packets(ef, eo, es)
    ja = [p for p in jpk if jst.get(p[0]) == "audio"]
    ea = [p for p in epk if est.get(p[0]) == "audio"]
    jvid = len(_frames(jpk, jst, "video"))
    evid = len(_frames(epk, est, "video"))
    jaf = _frames(jpk, jst, "audio")
    eaf = _frames(epk, est, "audio")
    res = {"video_frames": [jvid, evid], "audio_frames": [len(jaf), len(eaf)]}
    if jaf == eaf:
        h1 = hashlib.sha1()
        h2 = hashlib.sha1()
        for p in ja:
            jf.seek(p[1])
            h1.update(jf.read(p[2]))
        for p in ea:
            ef.seek(p[1])
            h2.update(ef.read(p[2]))
        if h1.digest() == h2.digest():
            res.update(action="keep", why="audio identical in both versions (no dialogue)")
            return res
        if jvid == evid:
            # same cut and same audio frame layout: copy the JP audio byte
            # stream into the EUR audio packet payloads
            parts = []
            cur = eo
            jq = [(p[1], p[2]) for p in ja]
            ji, jpos = 0, 0
            for si, off, ln, _ in ea:
                if off > cur:
                    parts.append((ef, cur, off - cur))
                need = ln
                while need:
                    jo_, jl_ = jq[ji]
                    take = min(need, jl_ - jpos)
                    parts.append((jf, jo_ + jpos, take))
                    jpos += take
                    need -= take
                    if jpos == jl_:
                        ji += 1
                        jpos = 0
                cur = off + ln
            if cur < eo + es:
                parts.append((ef, cur, eo + es - cur))
            res.update(action="mux", why="same cut (%d frames): JP audio muxed into EUR video" % evid, parts=parts)
            return res
    res.update(action="jp", why="different cut or audio layout (JP %d / EUR %d video frames): JP movie used" % (jvid, evid))
    return res


# --------------------------------------------------------------------------
# character archives
# --------------------------------------------------------------------------
EVENT_ANIM_EXT = ("pam", "ead")
SKIP_ARCHIVES = ("event.rbin", "message.rbin")


def pam_timing(d):
    """(animation count, [(bones, frames) per animation]) of a PAM motion set."""
    if d[:4] != b"PAM\0" or len(d) < 0x20:
        return None
    n = u32(d, 4)
    out = []
    for i in range(n):
        o = u32(d, 0x10 + 16 * i)
        if not o:
            out.append(None)
            continue
        if o + 10 > len(d):
            return None
        out.append((u16(d, o + 6), u16(d, o + 8)))
    return n, out


def plan_archives(jp, eur, jev, jp_events, plan, prog):
    """Diff every CRAR archive JP vs EUR entry by entry (matched by name).
    Class (a): skeletal event motions (.pam) and their attach data (.ead)
    named in the script of an event that now runs on the JP timeline.  EUR
    re-animated 714 of them for the English lines -- the mouths of models
    without LIP texture states (Ursula and other high-detail/boss models)
    and the body timing of re-cut scenes live there -- so they are taken from
    JP.  Everything else that differs (models, maps, effects, AI state
    machines, Lua, fonts, menus, motions of EUR-only/EUR-voiced scenes) is
    localisation or a EUR change and stays EUR; it is listed in the report."""
    refs = {}
    for i, e in enumerate(jev.ents):
        if e["name"].endswith(".exa") and e["name"][:-4] in jp_events:
            for s_ in EXA(jev.get(i)).strings():
                refs.setdefault(s_, set()).add(e["name"][:-4])
    rep = {}
    for rf in eur.files:
        if not rf.path.endswith(".rbin") or rf.path in SKIP_ARCHIVES or not jp.has(rf.path):
            continue
        a = CRAR(jp.read(rf.path))
        b = CRAR(eur.read(rf.path))
        an = {}
        for e in a.ents:
            an.setdefault(e["name"], []).append(e["i"])
        bn = {}
        for e in b.ents:
            bn.setdefault(e["name"], []).append(e["i"])
        # pair entries: by CRAR hash when both releases use the same hash for
        # the same name (true for all character archives; it disambiguates
        # names that exist in several folders), else by a unique name
        bh = {}
        for e in b.ents:
            bh.setdefault(e["hash"], []).append(e)
        pairs = []
        used = set()
        for e in a.ents:
            c = [f for f in bh.get(e["hash"], ()) if f["name"] == e["name"]]
            if len(c) == 1:
                pairs.append((e["name"], e["i"], c[0]["i"]))
                used.add(c[0]["i"])
        paired_a = set(p_[1] for p_ in pairs)
        for nm in sorted(set(an) & set(bn)):
            if len(an[nm]) == 1 and len(bn[nm]) == 1 and an[nm][0] not in paired_a and bn[nm][0] not in used:
                pairs.append((nm, an[nm][0], bn[nm][0]))
        pairs.sort(key=lambda t: (t[0], t[2]))
        repl = {}
        stats = {}
        pending = []
        for nm, ia, ib in pairs:
            da = a.get(ia)
            db = b.get(ib)
            if da == db:
                continue
            base, _, ext = nm.rpartition(".")
            evs = refs.get(base)
            if ext in EVENT_ANIM_EXT and evs:
                repl[ib] = da
                cls = "a:event-anim->JP"
            elif ext == "pmo" and base.startswith("h_") and evs:
                # high-detail cutscene model used by a JP-timed event: keep it
                # paired with its JP event motions and LIP states
                repl[ib] = da
                cls = "a:event-model->JP"
            elif ext == "pam":
                pending.append((nm, base, da, db, ib))
                continue
            elif ext in EVENT_ANIM_EXT:
                cls = "c:anim-not-in-JP-timed-event(kept EUR)"
            else:
                cls = "b/c:%s(kept EUR)" % ext
            stats.setdefault(cls, []).append(nm)
        # battle/field motion sets of a character whose event motions were
        # re-keyed for English: when every animation keeps its JP length the
        # EUR change is a face re-key for the English battle voices -> JP
        rekeyed = set(n.rpartition(".")[0] for n in stats.get("a:event-anim->JP", []))
        for nm, base, da, db, ib in pending:
            model = base.rsplit("_", 1)[0]
            ta, tb = pam_timing(da), pam_timing(db)
            if (model and any(r.startswith(model) and r != base for r in rekeyed)
                    and ta and ta == tb and not re.search(r"_\d{5}[a-z]$", base)):
                repl[ib] = da
                cls = "a:voiced-motion-set->JP"
                ead = base + ".ead"
                if ead in an and ead in bn and len(an[ead]) == 1 and len(bn[ead]) == 1:
                    ea, eb = a.get(an[ead][0]), b.get(bn[ead][0])
                    if ea != eb:
                        repl[bn[ead][0]] = ea
                        stats.setdefault(cls, []).append(ead)
                        lst = stats.get("c:anim-not-in-JP-timed-event(kept EUR)", [])
                        if ead in lst:
                            lst.remove(ead)
            else:
                cls = "c:anim-not-in-JP-timed-event(kept EUR)"
            stats.setdefault(cls, []).append(nm)
        if repl:
            plan["replace"][rf.path] = b.rebuild(repl)
        rep[rf.path] = dict((k, {"count": len(v), "entries": v}) for k, v in sorted(stats.items()))
        del a, b
    plan["report"]["archives"] = rep
    n = sum(v["count"] for r in rep.values() for k, v in r.items() if k.startswith("a:"))
    prog.log("archives: %d event motions/attach files from JP in %s" % (
        n, ", ".join(sorted(p for p in rep if any(k.startswith("a:") for k in rep[p])))))


# --------------------------------------------------------------------------
# planning
# --------------------------------------------------------------------------
def build_plan(jp, eur, args, prog):
    plan = {"replace": {}, "report": {}, "notes": []}
    R = plan["report"]
    jl, el = "jp", "en"
    jdur = stream_durations(jp, jl)
    edur = stream_durations(eur, el)
    prog.log("streams: JP %d, EUR %d" % (len(jdur), len(edur)))

    # ---- message files: language of each EUR CTD copy
    msg = CRAR(eur.read("message.rbin"))
    ctd_by = {}
    for i, e in enumerate(msg.ents):
        if e["name"].endswith(".ctd"):
            m = ctd_parse(msg.get(i))
            lang = ctd_language(m)
            ctd_by.setdefault(e["name"][:-4], {})[lang] = m
    jmsg = CRAR(jp.read("message.rbin"))
    jctd = {}
    for i, e in enumerate(jmsg.ents):
        if e["name"].endswith(".ctd"):
            jctd[e["name"][:-4]] = ctd_parse(jmsg.get(i))

    # ---- events
    jev = CRAR(jp.read("event.rbin"))
    eev = CRAR(eur.read("event.rbin"))
    jidx = {e["name"]: e["i"] for e in jev.ents}
    esar_tmp = load_sar(eur, "sound/en/output/somnium.bcsar")
    jsar_tmp = load_sar(jp, "sound/jp/output/somnium.bcsar")
    jp_has = set(jsar_tmp.names)
    eu_has = set(esar_tmp.names)
    replace_ev = {}
    events = []
    jp_events = set()
    for e in eev.ents:
        nm = e["name"]
        row = {"event": nm[:-4] if nm.endswith(".exa") else nm}
        if not nm.endswith(".exa"):
            continue
        ed = eev.get(e["i"])
        if nm not in jidx:
            row.update(mode="eur", reason="EUR-only event")
            events.append(row)
            continue
        jd = jev.get(jidx[nm])
        try:
            jx = EXA(jd, nm[:-4])
            ex = EXA(ed, nm[:-4])
        except UndubError:
            row.update(mode="eur", reason="not @EXA")
            events.append(row)
            continue
        jcues = jx.voice_cues()
        ecues = ex.voice_cues()
        jnames = set(c[2] for c in jcues)
        with_jp = [n for n in jnames if n in jp_has]
        if not jcues and not ecues:
            row.update(mode="eur", reason="no voice")
            events.append(row)
            continue
        if not with_jp:
            row.update(mode="eur", reason="no Japanese recording for any line (EUR-only voices kept)"
                       if any(n in eu_has for n in jnames | set(c[2] for c in ecues)) else "voices absent in both")
            events.append(row)
            continue
        jb = jx.subtitle_blocks()
        eb = ex.subtitle_blocks()
        if eb and not jb:
            row.update(mode="eur", reason="JP script has no subtitle object")
            events.append(row)
            continue
        refs = sorted(s for s in jx.strings() if s.startswith("ct") and s[2:].isalnum() and len(s) == 7 and s in ctd_by)
        ref = refs[0] if refs else None

        def ctd_text(lang, mid, ref=ref):
            if not ref or ref not in ctd_by or lang not in ctd_by[ref]:
                return None
            t = ctd_by[ref][lang].get(mid)
            return t if t and t.strip() else None
        merged, info = merge_event(jx, ex, ctd_text, jdur)
        replace_ev[e["i"]] = merged
        jp_events.add(nm[:-4])
        row.update(mode="jp+subs", reason="JP script, EUR subtitles retimed", info=info,
                   jx=jx, ex=ex, merged=merged, ref=ref)
        events.append(row)
    plan["events"] = events
    plan["jp_events"] = jp_events
    prog.log("events: %d JP-timed with grafted subtitles, %d kept EUR" % (
        len(jp_events), sum(1 for r in events if r["mode"] == "eur")))

    # ---- voice streams
    stream_dir = "sound/en/output/stream/"
    jstream_dir = "sound/jp/output/stream/"
    vo_swapped = []
    sst = {}
    for nm, info in sorted(jdur.items()):
        if not nm.startswith("vo_"):
            continue
        if nm in edur:
            plan["replace"][stream_dir + nm + ".bcstm"] = jp_stream(jp, jstream_dir + nm + ".bcstm", sst)
            vo_swapped.append(nm)
    se_swapped = []
    for nm in sorted(jdur):
        m = re.match(r"se_ev_([a-z]{2}\d{3})_", nm)
        if m and m.group(1) in jp_events and nm in edur:
            a = jp.read(jstream_dir + nm + ".bcstm")
            b = eur.read(stream_dir + nm + ".bcstm")
            if a[12:] != b[12:]:
                plan["replace"][stream_dir + nm + ".bcstm"] = jp_stream(jp, jstream_dir + nm + ".bcstm", sst)
                se_swapped.append(nm)
    R["voice_streams_swapped"] = len(vo_swapped)
    R["event_se_streams_swapped"] = se_swapped

    # ---- JP-only voices referenced by JP-timed events: borrow unused EUR slots
    referenced = set()
    for arcn in ("event.rbin", "mission.rbin", "cam.rbin"):
        a = CRAR(eur.read(arcn))
        for i, e in enumerate(a.ents):
            d = a.get(i)
            if d[:4] == b"@EXA":
                referenced |= set(s for s in EXA(d).strings() if s.startswith("vo_"))
    other_blobs = []
    for rf in eur.files:
        if rf.path.endswith(".rbin") and rf.path not in ("event.rbin", "mission.rbin", "cam.rbin") and rf.size < 200 << 20:
            other_blobs.append(rf.path)
    need = []
    for r in events:
        if r["mode"] != "jp+subs":
            continue
        for s, e_, n, _ in r["jx"].voice_cues():
            if n in jp_has and n not in eu_has and n in jdur and (r["event"], n) not in need:
                need.append((r["event"], n))
    donors = [n for n in sorted(edur) if n.startswith("vo_") and n not in referenced and n in esar_tmp.names
              and esar_tmp.files[esar_tmp.sound(esar_tmp.names[n])["fid"]][0] == "ext"]
    if need and donors:
        for p in other_blobs:
            b = eur.read(p)
            donors = [n for n in donors if n.encode() not in b]
            del b
    borrow = {}
    extra_vol = {}
    for ev_name, n in need:
        if n in borrow:
            continue
        cand = [d_ for d_ in donors if len(d_) == len(n) and d_ not in borrow.values()]
        if not cand:
            plan["notes"].append("no free slot for JP-only voice %s (%s): stays silent" % (n, ev_name))
            continue
        d_ = cand[0]
        borrow[n] = d_
        plan["replace"][stream_dir + d_ + ".bcstm"] = jp_stream(jp, jstream_dir + n + ".bcstm", sst)
        i = esar_tmp.names[d_]
        extra_vol[d_] = (i, esar_tmp.sound(i)["vol"], jsar_tmp.sound(jsar_tmp.names[n])["vol"])
    if borrow:
        for r in events:
            if r["mode"] != "jp+subs":
                continue
            d = bytearray(r["merged"])
            so = u32(d, 0x18)
            changed = False
            for n, d_ in borrow.items():
                p = d.find(b"\0" + n.encode() + b"\0", so - 1)
                while p >= 0:
                    d[p + 1:p + 1 + len(n)] = d_.encode()
                    changed = True
                    p = d.find(b"\0" + n.encode() + b"\0", p + 1)
            if changed:
                r["merged"] = bytes(d)
                replace_ev[[e["i"] for e in eev.ents if e["name"] == r["event"] + ".exa"][0]] = bytes(d)
    R["jp_only_voices_borrowed_slots"] = borrow
    R["jp_stream_headers"] = {"inserted": sst.get("checked", 0), "normalized": sst.get("normalized", 0),
                              "last_block_samples_fixed": sst.get("last-block-samples", 0),
                              "extra_block_restored": sst.get("extra-block", 0),
                              "declared_shorter_than_jp_after_fix": sst.get("short_after_fix", []),
                              "unfixable": sst.get("unfixable", [])}
    prog.log("JP stream headers: %d inserted, %d normalized (%d last-block, %d extra-block), %d still short"
             % (sst.get("checked", 0), sst.get("normalized", 0), sst.get("last-block-samples", 0),
                sst.get("extra-block", 0), len(sst.get("short_after_fix", []))))
    plan["replace"]["event.rbin"] = eev.rebuild(replace_ev)

    # ---- character/effect/map archives: event motions of JP-timed events
    plan_archives(jp, eur, jev, jp_events, plan, prog)

    # ---- bcsar
    bplan = plan_bcsar(jp, eur, jsar_tmp, esar_tmp, jp_events, prog)
    plan["replace"]["sound/en/output/somnium.bcsar"] = build_bcsar(
        eur, "sound/en/output/somnium.bcsar", esar_tmp, jsar_tmp, bplan, extra_vol)
    R["bcsar"] = {"internal_files_from_jp": {str(k): {kk: vv for kk, vv in v.items() if kk != "jp_fid"}
                                               for k, v in sorted(bplan["replace"].items())},
                  "volume_bytes_from_jp": len(bplan["volumes"]) + len(extra_vol),
                  "notes": bplan["notes"]}

    # ---- movies
    R["movies"] = {}
    if not args.no_movies:
        for rf in eur.files:
            if rf.path.startswith("movie/en/") and rf.path.endswith(".moflex"):
                jpth = "movie/jp/" + rf.path[len("movie/en/"):]
                if not jp.has(jpth):
                    continue
                mp = plan_movie(jp, eur, jpth, rf.path)
                if mp["action"] == "mux" and args.movie_video == "jp":
                    mp = {"action": "jp", "why": "--movie-video jp", "video_frames": mp["video_frames"]}
                if mp["action"] == "mux":
                    plan["replace"][rf.path] = Blob(mp.pop("parts"))
                elif mp["action"] == "jp":
                    plan["replace"][rf.path] = jp.piece(jpth)
                R["movies"][rf.path] = {k: v for k, v in mp.items() if k != "parts"}
                prog.log("movie %s: %s" % (rf.path, mp["why"]))
    plan["dur"] = (jdur, edur)
    plan["ctd"] = (ctd_by, jctd)
    plan["borrow"] = borrow
    return plan


# --------------------------------------------------------------------------
# RomFS / IVFC / NCCH / NCSD rebuild
# --------------------------------------------------------------------------
def as_blob(x):
    if isinstance(x, Blob):
        return x
    if isinstance(x, (bytes, bytearray)):
        return Blob([bytes(x)])
    return Blob([x])


def layout_lv3(eur, repl):
    meta = bytearray(eur.lv3_meta)
    pos = 0
    lay = []
    for rf in eur.files:
        src = as_blob(repl[rf.path]) if rf.path in repl else Blob([(eur.f, rf.abs, rf.size)])
        pos = align(pos, 16)
        struct.pack_into("<QQ", meta, rf.meta_pos + 8, pos, src.size)
        lay.append((pos, src))
        pos += src.size
    return bytes(meta), lay, eur.lv3_data_off + pos


def write_cci(eur, repl, out_path, prog, pad=False):
    meta, lay, lv3_size = layout_lv3(eur, repl)
    bs = BLOCK
    l2_size = (align(lv3_size, bs) // bs) * 32
    l1_size = (align(l2_size, bs) // bs) * 32
    master_size = (align(l1_size, bs) // bs) * 32
    lv3_phys = align(0x60 + master_size, bs)
    l1_phys = align(lv3_phys + lv3_size, bs)
    l2_phys = align(l1_phys + l1_size, bs)
    romfs_size = align(l2_phys + l2_size, bs)
    romfs_size = align(romfs_size, MU)
    l1_log = 0
    l2_log = align(l1_size, bs)
    l3_log = align(l2_log + l2_size, bs)
    ivfc = struct.pack("<4sII", b"IVFC", 0x10000, master_size)
    for off, size in ((l1_log, l1_size), (l2_log, l2_size), (l3_log, lv3_size)):
        ivfc += struct.pack("<QQII", off, size, 12, 0)
    ivfc += struct.pack("<III", 0x5C, 0, 0)
    assert len(ivfc) == 0x60
    ncch_off = eur.ncch_off
    romfs_rel = eur.romfs_rel
    ncch_size = romfs_rel + romfs_size
    tmp = out_path + ".part"
    out = open(tmp, "wb")
    eur.f.seek(0)
    out.write(eur.f.read(ncch_off))
    eur.f.seek(ncch_off)
    ncch_head = bytearray(eur.f.read(romfs_rel))
    out.write(ncch_head)
    out.write(b"\0" * lv3_phys)
    # stream level 3, hashing 4 KiB blocks
    l2 = bytearray()
    buf = bytearray()
    written = 0
    total = lv3_size

    def emit(data):
        nonlocal buf, written
        buf += data
        if len(buf) >= bs:
            n = len(buf) // bs * bs
            mv = memoryview(buf)[:n]
            out.write(mv)
            for k in range(0, n, bs):
                l2.extend(hashlib.sha256(mv[k:k + bs]).digest())
            mv.release()
            del buf[:n]
        written += len(data)
        prog.bar("writing RomFS", written, total)
    emit(meta)
    cur = 0
    for pos, src in lay:
        if pos > cur:
            emit(b"\0" * (pos - cur))
            cur = pos
        for ch in src.chunks():
            emit(ch)
        cur += src.size
    if buf:
        tail = bytes(buf) + b"\0" * (bs - len(buf))
        out.write(buf)
        l2.extend(hashlib.sha256(tail).digest())
        buf = bytearray()
    prog.bar("writing RomFS", total, total)
    assert len(l2) == l2_size
    pad_to = lv3_phys + lv3_size
    out.write(b"\0" * (l1_phys - pad_to))

    def hash_level(data):
        h = bytearray()
        for k in range(0, len(data), bs):
            blk = bytes(data[k:k + bs])
            if len(blk) < bs:
                blk += b"\0" * (bs - len(blk))
            h.extend(hashlib.sha256(blk).digest())
        return h
    l1 = hash_level(l2)
    assert len(l1) == l1_size
    master = hash_level(l1)
    out.write(l1)
    out.write(b"\0" * (l2_phys - l1_phys - l1_size))
    out.write(l2)
    out.write(b"\0" * (romfs_size - l2_phys - l2_size))
    sb = ivfc + bytes(master)
    hreg = eur.romfs_hash_size or MU * 2
    sbh = hashlib.sha256((sb + b"\0" * hreg)[:hreg]).digest()
    # other partitions after partition 0
    part0_end = ncch_off + ncch_size
    newparts = list(eur.parts)
    newparts[0] = (ncch_off // MU, ncch_size // MU)
    cur = part0_end
    for idx in sorted(range(1, 8), key=lambda i: eur.parts[i][0]):
        o, s = eur.parts[idx]
        if not s:
            continue
        cur = align(cur, MU)
        out.seek(cur)
        eur.f.seek(o * MU)
        left = s * MU
        while left:
            n = min(left, 8 << 20)
            out.write(eur.f.read(n))
            left -= n
        newparts[idx] = (cur // MU, s)
        cur += s * MU
    data_end = cur
    img_mu = u32(eur.ncsd_hdr, 0x104)
    while img_mu * MU < data_end:
        img_mu *= 2
    if pad and data_end < img_mu * MU:
        out.seek(data_end)
        left = img_mu * MU - data_end
        ff = b"\xff" * (8 << 20)
        while left:
            n = min(left, len(ff))
            out.write(ff[:n])
            left -= n
    # headers
    out.seek(ncch_off + romfs_rel)
    out.write(sb)
    nh = bytearray(ncch_head[:0x200])
    struct.pack_into("<I", nh, 0x104, ncch_size // MU)
    struct.pack_into("<I", nh, 0x1B4, romfs_size // MU)
    nh[0x1E0:0x200] = sbh
    out.seek(ncch_off)
    out.write(nh)
    out.seek(0)
    eur.f.seek(0)
    h = bytearray(eur.f.read(0x200))
    for i, (o, s) in enumerate(newparts):
        struct.pack_into("<II", h, 0x120 + 8 * i, o, s)
    struct.pack_into("<I", h, 0x104, img_mu)
    out.write(h)
    out.close()
    os.replace(tmp, out_path)
    return {"romfs_size": romfs_size, "ncch_size": ncch_size, "image_end": data_end,
            "image_size_field": img_mu * MU, "superblock_hash": sbh.hex()}


def write_layeredfs(eur, repl, outdir, prog):
    base = os.path.join(outdir, "%016X" % EUR_TITLE, "romfs")
    n = 0
    for path in sorted(repl):
        src = as_blob(repl[path])
        dst = os.path.join(base, *path.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as f:
            for ch in src.chunks():
                f.write(ch)
        n += 1
    prog.log("LayeredFS: %d files under %s" % (n, base))
    return base


# --------------------------------------------------------------------------
# verification of the rebuilt image
# --------------------------------------------------------------------------
def verify_output(out_path, eur, repl, prog):
    res = {"ok": True, "errors": []}
    o = CCI(out_path)
    iv = o.ivfc
    master_size = u32(iv, 8)
    lv = [struct.unpack_from("<QQI", iv, 0xC + 0x18 * k) for k in range(3)]
    bs = 1 << lv[2][2]
    lv3_phys = align(0x60 + master_size, bs)
    l1_phys = align(lv3_phys + lv[2][1], bs)
    l2_phys = align(l1_phys + lv[0][1], bs)
    f = o.f
    f.seek(o.romfs_off + 0x60)
    master = f.read(master_size)
    f.seek(o.romfs_off + l1_phys)
    l1 = f.read(lv[0][1])
    f.seek(o.romfs_off + l2_phys)
    l2 = f.read(lv[1][1])
    f.seek(o.romfs_off)
    sbh = hashlib.sha256(f.read(o.romfs_hash_size)).digest()
    if sbh != o.ncch_hdr[0x1E0:0x200]:
        res["errors"].append("RomFS superblock hash mismatch")

    def chk(data, hashes, name):
        nb = (len(data) + bs - 1) // bs
        for k in range(nb):
            blk = data[k * bs:(k + 1) * bs]
            blk += b"\0" * (bs - len(blk))
            if hashlib.sha256(blk).digest() != hashes[32 * k:32 * k + 32]:
                res["errors"].append("%s block %d hash mismatch" % (name, k))
                return False
        return True
    chk(l1, master, "L1")
    chk(l2, l1, "L2")
    f.seek(o.romfs_off + lv3_phys)
    left = lv[2][1]
    k = 0
    bad = 0
    done = 0
    while left > 0:
        n = min(left, 4 << 20)
        data = f.read(n)
        for j in range(0, len(data), bs):
            blk = data[j:j + bs]
            if len(blk) < bs:
                blk += b"\0" * (bs - len(blk))
            if hashlib.sha256(blk).digest() != l2[32 * k:32 * k + 32]:
                bad += 1
            k += 1
        left -= n
        done += n
        prog.bar("verifying L3 hashes", done, lv[2][1])
    if bad:
        res["errors"].append("L3: %d blocks fail" % bad)
    # file comparison
    same = changed = 0
    for rf in eur.files:
        if rf.path not in o.by_path:
            res["errors"].append("missing " + rf.path)
            continue
        q = o.by_path[rf.path]
        if rf.path in repl:
            src = as_blob(repl[rf.path])
            if q.size != src.size:
                res["errors"].append("size mismatch " + rf.path)
            changed += 1
            continue
        if q.size != rf.size:
            res["errors"].append("unchanged file differs in size: " + rf.path)
            continue
        h1 = hashlib.sha1()
        h2 = hashlib.sha1()
        pos = 0
        while pos < rf.size:
            n = min(8 << 20, rf.size - pos)
            eur.f.seek(rf.abs + pos)
            h1.update(eur.f.read(n))
            o.f.seek(q.abs + pos)
            h2.update(o.f.read(n))
            pos += n
        if h1.digest() != h2.digest():
            res["errors"].append("unchanged file differs: " + rf.path)
        else:
            same += 1
    res["files_identical_to_eur"] = same
    res["files_replaced"] = changed
    res["file_count"] = len(o.files)
    res["ok"] = not res["errors"]
    prog.log("verify: %s (%d identical to EUR, %d replaced)" % ("OK" if res["ok"] else "FAILED", same, changed))
    return res


# --------------------------------------------------------------------------
# static report
# --------------------------------------------------------------------------
def static_report(plan):
    """Per JP voice line of every JP-timed event: voice start/length, the
    LIP keys and talking states inside the line, and for each language the
    subtitle window after the merge.  A subtitle flag means: the Japanese
    subtitle track covers the line (>= 70 %) but the merged track for that
    language does not.  A block without a variant for a language falls
    back to its lang-2 track (as the game does)."""
    jdur, edur = plan["dur"]
    rows = []
    summ = {"events_jp_timed": 0, "voice_lines": 0, "lines_with_jp_subtitle": 0,
            "subtitle_regressions": {}, "subtitle_onset_delta_frames": {},
            "lines_with_keyed_mouth": 0, "lines_without_keyed_mouth_in_jp_original": 0,
            "events_where_eur_had_reanimated_lips": 0, "lip_keys_identical_to_jp": True}
    deltas = {}
    for r in plan["events"]:
        if r["mode"] != "jp+subs":
            continue
        summ["events_jp_timed"] += 1
        mx = EXA(r["merged"], r["event"])
        jl = [(t0, st) for t0, t1, st, _ in r["jx"].face_keys("LIP")]
        ml = [(t0, st) for t0, t1, st, _ in mx.face_keys("LIP")]
        el = [(t0, st) for t0, t1, st, _ in r["ex"].face_keys("LIP")]
        if jl != ml:
            summ["lip_keys_identical_to_jp"] = False
        if el != jl:
            summ["events_where_eur_had_reanimated_lips"] += 1
        talk = talk_intervals(mx)
        lipkeys = [k[0] for k in mx.face_keys("LIP")]
        subs = {}
        for blk in mx.subtitle_blocks():
            langs_here = set(l for l, _ in blk["variants"])
            for lang, es in blk["variants"]:
                subs.setdefault(LANG_NAMES.get(lang, hex(lang)), []).extend(es)
                if lang == 2:
                    for L in (0x102, 0x202, 0x402):
                        if L not in langs_here:
                            subs.setdefault(LANG_NAMES[L], []).extend(es)
        for s, e, nm, _ in sorted(mx.voice_cues()):
            name = plan["borrow_rev"].get(nm, nm)
            d = jdur.get(name)
            if not d:
                continue
            dur = int(round(d["seconds"] * FPS))
            speech_end = max(e, s + 1)
            tl = union_len(talk, s, speech_end)
            nk = sum(1 for t in lipkeys if s <= t < speech_end)
            keyed = tl > 0 or nk >= 2
            row = {"event": r["event"], "voice": name, "start": s, "dur_frames": dur, "cue_end": e,
                   "talk_cover": round(tl / float(speech_end - s), 2), "lip_keys": nk,
                   "mouth": "keyed" if keyed else "none-in-jp-original", "subs": {}}
            summ["lines_with_keyed_mouth" if keyed else "lines_without_keyed_mouth_in_jp_original"] += 1
            cov = {}
            for lang in ("ja", "en", "fr", "de"):
                iv = [(a, b_) for a, b_, m, z in subs.get(lang, []) if m]
                c = union_len(iv, s, speech_end) / float(speech_end - s)
                ov = [(a, b_) for a, b_ in iv if b_ > s and a < speech_end]
                cov[lang] = c
                row["subs"][lang] = {"cover": round(c, 2), "show": min(a for a, b_ in ov) if ov else None,
                                     "hide": max(b_ for a, b_ in ov) if ov else None, "flag": False}
            if cov["ja"] >= 0.7:
                summ["lines_with_jp_subtitle"] += 1
                for lang in ("en", "fr", "de"):
                    if cov[lang] < 0.7:
                        row["subs"][lang]["flag"] = True
                        summ["subtitle_regressions"][lang] = summ["subtitle_regressions"].get(lang, 0) + 1
                    elif row["subs"][lang]["show"] is not None:
                        deltas.setdefault(lang, []).append(abs(row["subs"][lang]["show"] - row["subs"]["ja"]["show"]))
            rows.append(row)
            summ["voice_lines"] += 1
    for lang, ds in deltas.items():
        ds.sort()
        summ["subtitle_onset_delta_frames"][lang] = {
            "n": len(ds), "exact": sum(1 for x in ds if x == 0), "le2": sum(1 for x in ds if x <= 2),
            "median": ds[len(ds) // 2], "p95": ds[int(len(ds) * 0.95)], "max": ds[-1]}
    return rows, summ


def _event_row(r):
    row = dict((k, v) for k, v in r.items() if k in ("event", "mode", "reason", "ref"))
    if "info" in r:
        row["subtitle_methods"] = r["info"]["methods"]
        row["blocks"] = r["info"]["blocks"]
        row["eur_only_blocks"] = r["info"]["eur_only_blocks"]
    return row


def write_report(path, plan, rows, summ, wres, vres, args):
    rep = {"tool": "kh3d-undub " + VERSION, "summary": summ, "plan": plan["report"],
           "events": [_event_row(r) for r in plan["events"]],
           "notes": plan["notes"], "write": wres, "verify": vres}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, sort_keys=True, ensure_ascii=False)
    tsv = os.path.splitext(path)[0] + "-lines.tsv"
    with open(tsv, "w", encoding="utf-8") as f:
        langs = ["ja", "en", "fr", "de"]
        f.write("event\tvoice\tstart_f\tdur_f\tcue_end_f\tlip_talk_cover\tlip_keys\tmouth\t" +
                "\t".join("%s_show\t%s_hide\t%s_cover\t%s_flag" % (l, l, l, l) for l in langs) + "\n")
        for r in rows:
            cols = [r["event"], r["voice"], r["start"], r["dur_frames"], r["cue_end"], r["talk_cover"],
                    r["lip_keys"], r["mouth"]]
            for l in langs:
                s = r["subs"].get(l)
                cols += [s["show"], s["hide"], s["cover"], int(s["flag"])] if s else ["", "", "", ""]
            f.write("\t".join("" if c is None else str(c) for c in cols) + "\n")
    return tsv


# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(prog="kh3d-undub", description=__doc__.split("\n\n")[0])
    ap.add_argument("--jp", required=True, help="Japanese ROM (CTR-P-AKHJ, decrypted .cci)")
    ap.add_argument("--eur", required=True, help="European ROM (CTR-P-AKHP, decrypted .cci)")
    ap.add_argument("--out", help="patched European .cci to write")
    ap.add_argument("--layeredfs", help="also write an Azahar LayeredFS mod folder here")
    ap.add_argument("--no-movies", action="store_true", help="leave the FMV movies untouched")
    ap.add_argument("--movie-video", choices=("eur", "jp"), default="eur",
                    help="for movies with the same cut: keep EUR video with JP audio (default) or use the JP movie")
    ap.add_argument("--report", help="write a JSON report (+ per-line TSV next to it)")
    ap.add_argument("--verify", action="store_true", help="re-read the output and check hashes and files")
    ap.add_argument("--pad", action="store_true", help="pad the image with 0xFF to the cartridge size")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--version", action="version", version="kh3d-undub " + VERSION)
    args = ap.parse_args(argv)
    if not args.out and not args.layeredfs and not args.report:
        ap.error("nothing to do: give --out and/or --layeredfs and/or --report")
    prog = Progress(args.quiet)
    try:
        jp = CCI(args.jp)
        eur = CCI(args.eur)
        check_inputs(jp, eur, prog)
        plan = build_plan(jp, eur, args, prog)
        plan["borrow_rev"] = {v: k for k, v in plan["borrow"].items()}
        repl = plan["replace"]
        prog.log("%d RomFS files to replace" % len(repl))
        wres = vres = None
        if args.out:
            wres = write_cci(eur, repl, args.out, prog, args.pad)
            prog.log("wrote %s (%d bytes)" % (args.out, os.path.getsize(args.out)))
            if args.verify:
                vres = verify_output(args.out, eur, repl, prog)
        if args.layeredfs:
            write_layeredfs(eur, repl, args.layeredfs, prog)
        if args.report:
            rows, summ = static_report(plan)
            tsv = write_report(args.report, plan, rows, summ, wres, vres, args)
            prog.log("report: %s, %s" % (args.report, tsv))
            prog.log("static check: %d JP-timed events, %d voice lines, %d with a JP subtitle; "
                     "subtitle regressions %s; onset %s" % (
                         summ["events_jp_timed"], summ["voice_lines"], summ["lines_with_jp_subtitle"],
                         summ["subtitle_regressions"] or "none",
                         dict((k, (v["exact"], v["n"])) for k, v in summ["subtitle_onset_delta_frames"].items())))
        if vres is not None and not vres["ok"]:
            for e in vres["errors"][:20]:
                sys.stderr.write("verify error: %s\n" % e)
            return 2
        return 0
    except UndubError as e:
        sys.stderr.write("error: %s\n" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
