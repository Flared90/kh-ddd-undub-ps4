#!/usr/bin/env python3
"""Sostituisce dei file in un .psarc e crea un archivio nuovo.

Nella cartella i file devono stare negli stessi percorsi che hanno nell'archivio.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from archivio import Psarc


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("originale")
    p.add_argument("cartella")
    p.add_argument("nuovo")
    a = p.parse_args()
    arch, cambi = Psarc(a.originale), {}
    nomi = {n.lower().lstrip("/"): n for n in arch.indice}
    for d, _, files in os.walk(a.cartella):
        for f in files:
            q = os.path.join(d, f)
            n = os.path.relpath(q, a.cartella).replace(os.sep, "/")
            if n.lower() not in nomi:
                raise SystemExit(f"{n} non esiste in {a.originale}")
            with open(q, "rb") as g:
                cambi[nomi[n.lower()]] = g.read()
    if not cambi:
        raise SystemExit("La cartella e' vuota.")
    arch.riscrivi(a.nuovo, cambi)
    print(f"{len(cambi)} file sostituiti. Creato e verificato {a.nuovo}")


if __name__ == "__main__":
    main()
