#!/usr/bin/env python3
"""Ricontrolla i file creati da 2_crea_scene.py. Non scrive nulla."""
import os
import sys

from comune import apri, opzioni
from copioni import ITALIANO, LINGUE, Copione, u32


def main():
    o = opzioni(__doc__, uscita=True)
    eu, jp = apri(o)
    ce, cj = eu.copioni(), jp.copioni()
    problemi, scene, righe = [], 0, 0
    for d, _, ff in os.walk(o.out):
        for x in sorted(ff):
            p = os.path.join(d, x)
            rel = os.path.relpath(p, o.out).replace(os.sep, "/").split("/", 1)
            if tuple(rel) not in eu.file:
                problemi.append("%s: non esiste nella versione europea" % "/".join(rel))
            if not x.endswith(".exa") or x[:-4] not in ce or x[:-4] not in cj:
                continue
            s, scene = x[:-4], scene + 1
            b = open(p, "rb").read()
            n, e, g = Copione(b), Copione(eu.leggi(ce[s])), Copione(jp.leggi(cj[s]))
            if u32(b, 0) != len(b) - 16:
                problemi.append("%s: dimensione sbagliata nell'involucro" % s)
            if n.battute() != g.battute() or n.durata != g.durata:
                problemi.append("%s: i tempi delle voci non sono quelli giapponesi" % s)
            for l in LINGUE:
                if {r[2] for r in e.righe(l)} - {r[2] for r in n.righe(l)}:
                    problemi.append("%s: righe perse (%s)" % (s, LINGUE[l]))
            it = n.righe(ITALIANO)
            righe += len(it)
            for r in it:
                if r[1] <= r[0]:
                    problemi.append("%s: la riga %#x ha durata zero" % (s, r[2]))
    print("%d scene controllate, %d righe italiane" % (scene, righe))
    print("\n".join(problemi) or "nessun problema")
    sys.exit(bool(problemi))


if __name__ == "__main__":
    main()
