"""Opzioni da riga di comando usate da tutti gli script numerati."""
import argparse

from gioco import Gioco


def opzioni(descrizione, uscita=False, jp=True):
    a = argparse.ArgumentParser(description=descrizione)
    a.add_argument("--eu", required=True, help="cartella della versione europea (kh3d_first e kh3d_second)")
    if jp:
        a.add_argument("--jp", required=True, help="cartella della versione giapponese (cartelle o .psarc)")
    if uscita:
        a.add_argument("--out", required=True, help="cartella dei file corretti")
    return a.parse_args()


def apri(o):
    return Gioco(o.eu), Gioco(o.jp)
