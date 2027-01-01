#!/usr/bin/env python3
"""Crea le scene corrette e gli effetti sonori giapponesi nella cartella --out.

Gli originali non vengono toccati. Nella cartella --out i percorsi sono quelli
europei: basta copiarla sopra kh3d_first e kh3d_second."""
import os
import sys

from comune import apri, opzioni
from copioni import Copione
from sottotitoli import confronta, crea


def main():
    o = opzioni(__doc__, uscita=True)
    fuori = os.path.abspath(o.out)
    for x in (o.eu, o.jp):
        if fuori == os.path.abspath(x):
            sys.exit("--out deve essere una cartella diversa da quelle del gioco")
    eu, jp = apri(o)

    def scrivi(chiave, dati):
        p = os.path.join(fuori, chiave[0], *chiave[1].split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(dati)

    ce, cj = eu.copioni(), jp.copioni()
    n = 0
    for s in sorted(set(ce) & set(cj)):
        a, b = jp.leggi(cj[s]), eu.leggi(ce[s])
        motivo = confronta(a, b)
        if not motivo:
            continue
        x = crea(s, a, b, eu.testi(s[:2]))
        assert Copione(x).battute() == Copione(a).battute(), s
        scrivi(ce[s], x)
        n += 1
        print("%-8s %s" % (s, motivo))
    # effetti sonori rifatti per l'edizione occidentale: si rimettono i giapponesi
    se_eu = eu.cerca(r"sound/en/output/SE/.*\.scd$")
    se_jp = jp.cerca(r"sound/jp/output/SE/.*\.scd$")
    m = 0
    for nome, chiave in sorted(se_eu.items()):
        if nome in se_jp:
            scrivi(chiave, jp.leggi(se_jp[nome]))
            m += 1
        else:
            print("effetto senza equivalente giapponese, lasciato com'e':", nome)
    print("\n%d scene e %d effetti sonori in %s" % (n, m, fuori))


if __name__ == "__main__":
    main()
