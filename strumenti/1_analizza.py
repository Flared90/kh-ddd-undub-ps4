#!/usr/bin/env python3
"""Confronta le due versioni ed elenca le scene da rifare. Non scrive nulla."""
from collections import defaultdict

from comune import apri, opzioni
from copioni import Copione, durata_voce
from sottotitoli import confronta

# ogni voce ha in coda 16 o 32 trentesimi di secondo in piu' rispetto al copione
CODE = (16, 32)


def main():
    eu, jp = apri(opzioni(__doc__))
    ce, cj, ve, vj = eu.copioni(), jp.copioni(), eu.voci(), jp.voci()
    print("copioni: europei %d, giapponesi %d, in comune %d" % (len(ce), len(cj), len(set(ce) & set(cj))))
    comuni = set(ve) & set(vj)
    uguali = sum(eu.dimensione(ve[k]) == jp.dimensione(vj[k]) for k in comuni)
    print("voci di scena: %d in comune, %d con la stessa dimensione di quelle giapponesi" % (len(comuni), uguali))
    if uguali < len(comuni):
        print("  ATTENZIONE: nella versione europea non ci sono ancora tutte le voci giapponesi")
    gruppi = defaultdict(list)
    for s in sorted(set(ce) & set(cj)):
        gruppi[confronta(jp.leggi(cj[s]), eu.leggi(ce[s])) or "a posto"].append(s)
    for g, ss in sorted(gruppi.items(), key=lambda x: x[0] == "a posto"):
        print("\n%s: %d scene\n  %s" % (g, len(ss), " ".join(ss)))
    durate = {}
    print("\nbattute che non entrano nello spazio del copione (oltre mezzo secondo):")
    tot = [0, 0]
    for s in sorted(set(ce) & set(cj)):
        conta = []
        for k, gioco, dove in ((0, eu, ce), (1, jp, cj)):
            n = 0
            for a, e, t in Copione(gioco.leggi(dove[s])).battute():
                t = t.lower()
                if t not in vj:
                    continue
                if t not in durate:
                    durate[t] = durata_voce(jp.leggi(vj[t]))
                spazio = e - a
                n += abs(durate[t] - min(CODE, key=lambda c: abs(durate[t] - spazio - c)) - spazio) > 15
            conta.append(n)
            tot[k] += n
        if conta[0]:
            print("  %-8s copione europeo %2d, copione giapponese %2d" % (s, *conta))
    print("  totale   copione europeo %d, copione giapponese %d" % tuple(tot))


if __name__ == "__main__":
    main()
