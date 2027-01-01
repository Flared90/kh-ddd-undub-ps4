#!/usr/bin/env python3
"""Lettura degli archivi .psarc (kh3d_first.psarc, kh3d_second.psarc).

  python psarc.py elenco  ARCHIVIO.psarc [TESTO]
  python psarc.py estrai  ARCHIVIO.psarc CARTELLA [TESTO]

TESTO e' facoltativo: considera solo i file il cui percorso lo contiene.
Legge soltanto: non ricostruisce gli archivi.
"""
import os
import struct
import sys
import zlib


class Psarc:
    def __init__(self, percorso):
        self.f = open(percorso, "rb")
        magic, ver, comp, toc, dim, n, blocco, flag = struct.unpack(">4sI4sIIIII", self.f.read(32))
        if magic != b"PSAR":
            raise ValueError("%s non e' un archivio psarc" % percorso)
        if comp != b"zlib":
            raise ValueError("compressione non gestita: %r" % comp)
        t = self.f.read(toc - 32)
        self.blocco = blocco
        self.voci = []                      # (primo blocco, dimensione, posizione)
        for i in range(n):
            e = t[i * dim:(i + 1) * dim]
            self.voci.append((struct.unpack(">I", e[16:20])[0],
                              int.from_bytes(e[20:25], "big"), int.from_bytes(e[25:30], "big")))
        largh = {1 << 16: 2, 1 << 24: 3}.get(blocco, 4)
        z = t[n * dim:]
        self.zip = [int.from_bytes(z[i:i + largh], "big") for i in range(0, len(z) // largh * largh, largh)]
        # la voce 0 e' l'elenco dei nomi, uno per riga
        nomi = self._leggi(0).decode("utf-8", "replace").split("\n")
        self.indice = {x.strip().lstrip("/"): i + 1 for i, x in enumerate(nomi) if x.strip()}

    def _leggi(self, i):
        b, dim, pos = self.voci[i]
        self.f.seek(pos)
        out = bytearray()
        while len(out) < dim:
            c = self.zip[b]
            b += 1
            d = self.f.read(c or self.blocco)   # 0 = blocco intero non compresso
            if not d:
                raise ValueError("archivio troncato")
            if c and d[:1] == b"\x78":
                try:
                    d = zlib.decompress(d)
                except zlib.error:
                    pass                        # blocco non compresso che inizia per caso con 0x78
            out += d
        return bytes(out[:dim])

    def nomi(self):
        return list(self.indice)

    def dimensione(self, nome):
        return self.voci[self.indice[nome]][1]

    def leggi(self, nome):
        return self._leggi(self.indice[nome])


def main(a):
    if len(a) < 2 or a[0] not in ("elenco", "estrai") or (a[0] == "estrai" and len(a) < 3):
        sys.exit(__doc__)
    p = Psarc(a[1])
    filtro = (a[2:] if a[0] == "elenco" else a[3:]) or [""]
    nomi = [n for n in p.nomi() if filtro[0] in n]
    for n in nomi:
        if a[0] == "elenco":
            print("%12d  %s" % (p.dimensione(n), n))
            continue
        base = os.path.abspath(a[2])
        dest = os.path.abspath(os.path.join(base, n))
        if os.path.commonpath([base, dest]) != base:
            raise ValueError("percorso non valido nell'archivio: %s" % n)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as f:
            f.write(p.leggi(n))
    print("%d file" % len(nomi))


if __name__ == "__main__":
    main(sys.argv[1:])
