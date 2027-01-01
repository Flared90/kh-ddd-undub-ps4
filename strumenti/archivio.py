"""Riscrive gli archivi .psarc sostituendo alcuni file (per leggerli ed estrarli c'e' psarc.py)."""
import hashlib
import os
import struct
import zlib


class Psarc:
    def __init__(self, percorso):
        self.percorso, self.f = percorso, open(percorso, "rb")
        self.testata = self.f.read(32)
        magico, _, _, _, toc, passo, self.n, self.blocco, _ = struct.unpack(">4sHH4sIIIII", self.testata)
        if magico != b"PSAR" or passo != 30 or self.blocco != 65536:
            raise SystemExit(f"{percorso}: non e' un .psarc nel formato previsto.")
        t = self.f.read(toc - 32)
        self.voci = []  # impronta, primo blocco, dimensione, posizione
        for i in range(self.n):
            r = t[i * 30:(i + 1) * 30]
            self.voci.append((r[:16], struct.unpack(">I", r[16:20])[0], int.from_bytes(r[20:25], "big"), int.from_bytes(r[25:30], "big")))
        z = t[self.n * 30:]
        self.blocchi = [b for b, in struct.iter_unpack(">H", z[:len(z) // 2 * 2])]
        elenco = self.leggi(0).decode("utf-8")
        self.nomi = [x for x in elenco.split("\n" if "\n" in elenco else "\0") if x]
        md5 = {v[0]: i for i, v in enumerate(self.voci)}
        h = lambda s: md5.get(hashlib.md5(s.encode()).digest())
        self.indice = {}
        for x in self.nomi:
            i = h(x) or h(x.upper())
            if i is None:
                raise SystemExit(f"{percorso}: voce non trovata: {x}")
            self.indice[x] = i

    def _pezzi(self, i):
        """(dimensione nel file, dimensione vera, compresso?) di ogni blocco"""
        _, z, dim, _ = self.voci[i]
        while dim > 0:
            vero = min(self.blocco, dim)
            yield self.blocchi[z] or vero, vero
            z, dim = z + 1, dim - vero

    def leggi(self, i):
        self.f.seek(self.voci[i][3])
        r = []
        for nel_file, vero in self._pezzi(i):
            d = self.f.read(nel_file)
            if nel_file != vero or d[:1] == b"\x78":
                try:
                    d = zlib.decompress(d)
                except zlib.error:
                    if nel_file != vero:
                        raise
            r.append(d)
        return b"".join(r)

    def riscrivi(self, dest, cambi):
        """Nuovo archivio con alcuni file sostituiti. cambi = {nome: contenuto}"""
        if os.path.abspath(dest) == os.path.abspath(self.percorso):
            raise SystemExit("Il nuovo archivio deve avere un percorso diverso dall'originale.")
        nuovi = {self.indice[n]: d for n, d in cambi.items()}
        compressi = {}
        for i, d in nuovi.items():
            l = []
            for p in range(0, len(d), self.blocco):
                c = d[p:p + self.blocco]
                q = zlib.compress(c, 9)
                l.append(q if len(q) < len(c) else c)
            compressi[i] = l
        tabella, primo = [], {}
        for i in sorted(range(self.n), key=lambda i: (self.voci[i][1], i)):
            primo[i] = len(tabella)
            if i in nuovi:
                tabella += [len(q) % 65536 for q in compressi[i]]
            else:
                z = self.voci[i][1]
                tabella += self.blocchi[z:z + sum(1 for _ in self._pezzi(i))]
        toc = 32 + self.n * 30 + 2 * len(tabella)
        pos = {}
        with open(dest + ".parziale", "wb") as g:
            g.seek(toc)
            for i in sorted(range(self.n), key=lambda i: self.voci[i][3]):
                pos[i] = g.tell()
                if i in nuovi:
                    g.writelines(compressi[i])
                    continue
                self.f.seek(self.voci[i][3])
                resta = sum(a for a, _ in self._pezzi(i))
                while resta:
                    d = self.f.read(min(resta, 1 << 22))
                    if not d:
                        raise SystemExit(f"{self.percorso}: archivio troncato.")
                    g.write(d)
                    resta -= len(d)
            testa = bytearray(self.testata)
            struct.pack_into(">I", testa, 12, toc)
            g.seek(0)
            g.write(testa)
            for i, v in enumerate(self.voci):
                dim = len(nuovi[i]) if i in nuovi else v[2]
                g.write(v[0] + struct.pack(">I", primo[i]) + dim.to_bytes(5, "big") + pos[i].to_bytes(5, "big"))
            g.write(struct.pack(f">{len(tabella)}H", *tabella))
        nuovo = Psarc(dest + ".parziale")
        for i in range(self.n):
            if nuovo.leggi(i) != (nuovi[i] if i in nuovi else self.leggi(i)):
                raise SystemExit(f"Verifica fallita sulla voce {i}.")
        nuovo.f.close()
        os.replace(dest + ".parziale", dest)
