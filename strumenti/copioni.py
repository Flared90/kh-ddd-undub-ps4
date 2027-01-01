"""Lettura dei formati: copioni .exa, testi .ctd e durata delle voci .scd.

Nella versione PS4 ogni file ha 16 byte in piu' davanti al formato del 3DS:
i primi 4 sono la dimensione del resto, gli altri 12 sono zero.
I tempi nei copioni sono in trentesimi di secondo.
"""
import struct

GIAPPONESE = 0x002
# 0x302 e 0x502 sono italiano e spagnolo. Le due tracce hanno gli stessi tempi in
# tutte le scene, quindi lo scambio tra i due non cambierebbe il risultato.
LINGUE = {0x102: "en", 0x202: "fr", 0x402: "de", 0x302: "it", 0x502: "es"}
ITALIANO = 0x302


def u32(d, o):
    return struct.unpack_from("<I", d, o)[0]


def togli_involucro(grezzo, sigla):
    i = grezzo.find(sigla, 0, 64)
    if i < 0:
        raise ValueError("file non riconosciuto: manca %r" % sigla)
    return grezzo[i:]


def metti_involucro(dati):
    return struct.pack("<I", len(dati)) + b"\0" * 12 + bytes(dati)


class Copione:
    """Copione di una scena (@EXA)."""

    def __init__(self, grezzo):
        self.d = d = togli_involucro(grezzo, b"@EXA")
        self.fine_dati = u32(d, 0x18)
        self.durata = u32(d, 0x1C)
        self.parole = {}
        p = 0
        for x in d[self.fine_dati:].split(b"\0"):
            self.parole.setdefault(p, x.decode("latin1"))
            p += len(x) + 1

    def battute(self):
        """Attacchi delle voci: [(inizio, fine, nome della voce)]"""
        d, so, r, i = self.d, self.fine_dati, [], 0x20
        while i < so - 16:
            c = u32(d, i)
            ok = 1 <= c <= 300 and i + 4 + 12 * c <= so
            es = []
            if ok:
                for k in range(c):
                    a, e, n = struct.unpack_from("<3I", d, i + 4 + 12 * k)
                    t = self.parole.get(n) if n else None
                    if t is None or not (t == "" or t.startswith("vo_")) or a > e or e > 200000:
                        ok = False
                        break
                    es.append((a, e, t))
            if ok and any(x[2] for x in es):
                r += [x for x in es if x[2]]
                i += 4 + 12 * c
            else:
                i += 4
        return sorted(r)

    def blocchi(self):
        """Blocchi di sottotitoli: [(inizio, fine, [(lingua, [(inizio, fine, messaggio, z)])])]"""
        d, so, r, i = self.d, self.fine_dati, [], 0x20
        while i < so - 12:
            n = u32(d, i)
            if 1 <= n <= 12 and u32(d, i + 4) & 0xFF == 2 and u32(d, i + 4) < 0x10000:
                p, v, ok = i + 4, [], True
                for _ in range(n):
                    if p + 8 > so:
                        ok = False
                        break
                    lingua, c = u32(d, p), u32(d, p + 4)
                    if lingua & 0xFF != 2 or lingua >= 0x10000 or c > 1000 or p + 8 + 16 * c > so:
                        ok = False
                        break
                    es = [struct.unpack_from("<4I", d, p + 8 + 16 * e) for e in range(c)]
                    if any(e[1] < e[0] or e[1] > 200000 or
                           not (e[2] == 0 or 0x1000000 <= e[2] < 0x20000000) for e in es):
                        ok = False
                        break
                    v.append((lingua, es))
                    p += 8 + 16 * c
                if ok and any(e[2] for _, es in v for e in es):
                    r.append((i, p, v))
                    i = p
                    continue
            i += 4
        return r

    def righe(self, lingua):
        return [e for _, _, v in self.blocchi() for q, es in v if q == lingua for e in es if e[2]]


def posizioni(dati):
    """Per ogni traccia di un @EXA senza involucro: (lingua, posizione della prima riga, righe)."""
    for a, _, v in Copione(metti_involucro(dati)).blocchi():
        p = a + 4
        for lingua, es in v:
            yield lingua, p + 8, es
            p += 8 + 16 * len(es)


def leggi_ctd(grezzo):
    """Testi @CTD: {numero del messaggio: testo}"""
    d = togli_involucro(grezzo, b"@CTD")
    n = struct.unpack_from("<H", d, 12)[0]
    eo = u32(d, 16)
    o = {}
    for i in range(n):
        m, t, _ = struct.unpack_from("<IHH", d, eo + 8 * i)
        e = t
        while e + 1 < len(d) and d[e:e + 2] != b"\0\0":
            e += 2
        o[m] = d[t:e].decode("utf-16le", "replace")
    return o


def durata_voce(grezzo):
    """Durata di una voce .scd (ATRAC9, 48000 Hz) in trentesimi di secondo."""
    b = togli_involucro(grezzo, b"SEDBSSCF")
    testa = struct.unpack_from("<H", b, 14)[0]
    o = u32(b, struct.unpack_from("<4H4I", b, testa)[5])
    return u32(b, o + 48) / 48000 * 30
