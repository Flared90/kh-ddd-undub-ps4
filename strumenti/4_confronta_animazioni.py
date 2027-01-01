#!/usr/bin/env python3
"""Confronta le animazioni (.pam) di chara e motionNE con lo stesso percorso. Non scrive nulla.

Richiede kh3d_first e kh3d_second estratti in cartelle."""
import os

from comune import opzioni
from gioco import PARTI


def elenco(radice, ramo):
    r = {}
    for parte in PARTI:
        base = os.path.join(radice, parte, ramo)
        for d, _, ff in os.walk(base):
            for x in ff:
                if x.endswith(".pam"):
                    p = os.path.join(d, x)
                    r[os.path.relpath(p, base).replace(os.sep, "/")] = p
    return r


def main():
    o = opzioni(__doc__, jp=False)
    c, m = elenco(o.eu, "chara"), elenco(o.eu, "motionNE")
    coppie = sorted(set(c) & set(m))
    diversi = []
    for k in coppie:
        if os.path.getsize(c[k]) != os.path.getsize(m[k]) or open(c[k], "rb").read() != open(m[k], "rb").read():
            diversi.append(k)
    print("motionNE: %d animazioni, %d con un gemello in chara, %d diverse" % (len(m), len(coppie), len(diversi)))
    print("\n".join(diversi))


if __name__ == "__main__":
    main()
