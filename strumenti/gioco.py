"""Accesso ai file del gioco, da cartelle estratte oppure direttamente dai .psarc.

La cartella indicata deve contenere, per ognuna delle due parti, la cartella
estratta (kh3d_first, kh3d_second) oppure l'archivio (kh3d_first.psarc, ...).
Se ci sono tutti e due viene usata la cartella estratta.
"""
import os
import re

from psarc import Psarc

PARTI = ("kh3d_first", "kh3d_second")
RAMI = ("event", "message", "sound")


class Gioco:
    def __init__(self, radice):
        self.file = {}                       # (parte, percorso) -> (dimensione, funzione di lettura)
        for parte in PARTI:
            cart = os.path.join(radice, parte)
            arch = cart + ".psarc"
            if os.path.isdir(cart):
                for ramo in RAMI:
                    for d, _, ff in os.walk(os.path.join(cart, ramo)):
                        for x in ff:
                            p = os.path.join(d, x)
                            n = os.path.relpath(p, cart).replace(os.sep, "/")
                            self.file[parte, n] = (os.path.getsize(p), lambda p=p: open(p, "rb").read())
            elif os.path.isfile(arch):
                a = Psarc(arch)
                for n in a.nomi():
                    if n.split("/")[0] in RAMI:
                        self.file[parte, n] = (a.dimensione(n), lambda a=a, n=n: a.leggi(n))
            else:
                raise SystemExit("In %s non trovo ne' %s ne' %s.psarc" % (radice, parte, parte))
        self._testi = {}

    def cerca(self, schema):
        """{nome del file: (parte, percorso)} per i percorsi che rispettano lo schema."""
        r = re.compile(schema)
        return {k[1].rsplit("/", 1)[1]: k for k in sorted(self.file) if r.match(k[1])}

    def leggi(self, chiave):
        return self.file[chiave][1]()

    def dimensione(self, chiave):
        return self.file[chiave][0]

    def copioni(self):
        """{sigla della scena: (parte, percorso)}"""
        return {n[:-4]: k for n, k in self.cerca(r"event/(en|jp)/.*\.exa$").items()}

    def voci(self):
        return {n.split(".")[0].lower(): k
                for n, k in self.cerca(r"sound/(en|jp)/output/VOICE/EVENT/vo_.*\.scd$").items()}

    def testi(self, mondo):
        """Testi dei sottotitoli di un mondo: {lingua: {numero del messaggio: testo}}"""
        if mondo not in self._testi:
            from copioni import leggi_ctd
            t = {}
            for lingua in ("en", "fr", "de", "it", "es"):
                t[lingua] = {}
                for k in sorted(self.file):
                    if k[1].startswith("message/%s/event/%s/" % (lingua, mondo)) and k[1].endswith(".ctd"):
                        t[lingua].update(leggi_ctd(self.leggi(k)))
            self._testi[mondo] = t
        return self._testi[mondo]
