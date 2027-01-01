"""Cuore del lavoro: copione giapponese + sottotitoli europei ritemporizzati.

L'unione delle due versioni usa le funzioni di kh3d_undub_3ds.py (lo script per
il 3DS, lasciato intatto). Qui c'e' quello che serve in piu' per la PS4:
involucro di 16 byte, italiano e spagnolo, ordine delle righe, filmato segreto.
"""
import struct

import kh3d_undub_3ds as u3ds
from copioni import LINGUE, Copione, metti_involucro, posizioni, togli_involucro

FILMATO_SEGRETO = "di503"

u3ds.LANG_NAMES.update({0x302: "it", 0x502: "es"})
# Lo script 3DS scarta i blocchi con lingue che non conosce: si usa il nostro lettore.
u3ds.EXA.subtitle_blocks = lambda s: [
    {"start": a, "end": b, "variants": v} for a, b, v in Copione(metti_involucro(s.d)).blocchi()]


def unisci(sigla, jp, eu, testi, righe_assenti=True):
    """Innesta le tracce europee nel copione giapponese (passaggio dello script 3DS).

    righe_assenti=False: se una battuta giapponese non ha una riga propria nella
    traduzione, non la si fonde con la riga vicina."""
    originale = u3ds.retime_variant
    if not righe_assenti:
        u3ds.retime_variant = lambda e, sj, w, h, se2=None, ec=(), jc=None: originale(e, sj, w, h, None, ec, jc)
    try:
        m, info = u3ds.merge_event(
            u3ds.EXA(togli_involucro(jp, b"@EXA"), sigla), u3ds.EXA(togli_involucro(eu, b"@EXA"), sigla),
            lambda lingua, i: (testi.get(lingua, {}).get(i) or "").strip() or None)
    finally:
        u3ds.retime_variant = originale
    return m, info


def _battuta(battute, s, e):
    """La battuta che copre di piu' l'intervallo s-e."""
    b, o = None, 0
    for x in battute:
        v = min(e, max(x[1], x[0] + 1)) - max(s, x[0])
        if v > o:
            b, o = x, v
    return b


def invertite(prima, dopo):
    """Righe che prima erano in un ordine e dopo sono in quello opposto."""
    ks = sorted((i for i in prima if i in dopo), key=lambda i: prima[i])
    r = set()
    for p in range(len(ks)):
        for q in ks[p + 1:p + 7]:
            if prima[ks[p]][1] <= prima[q][0] + 2 and dopo[ks[p]][0] >= dopo[q][0]:
                r |= {ks[p], q}
    return r


def riordina(dati, eu):
    """Rimette in ordine le righe dove la frase giapponese segue un ordine diverso.

    In quei casi la riga non segue piu' la riga giapponese con lo stesso numero, ma
    la sua posizione dentro la battuta europea, riportata nella battuta giapponese."""
    x, e = Copione(metti_involucro(dati)), Copione(eu)
    bj, be = x.battute(), e.battute()
    perj, pere = {}, {}
    for c in bj:
        perj.setdefault(c[2], []).append(c)
    for c in be:
        pere.setdefault(c[2], []).append(c)
    coppia = {n: (pere[n][0], perj[n][0]) for n in pere if len(pere[n]) == 1 and len(perj.get(n, ())) == 1}
    d = bytearray(x.d)
    spostate = 0
    for lingua in LINGUE:
        vecchie, nuove, pos, doppie = {}, {}, {}, set()
        for _, _, v in e.blocchi():
            for q, es in v:
                if q == lingua:
                    for s in es:
                        if s[2]:
                            if s[2] in vecchie:
                                doppie.add(s[2])
                            vecchie[s[2]] = s[:2]
        for q, p, es in posizioni(x.d):
            if q == lingua:
                for n, s in enumerate(es):
                    if s[2]:
                        nuove[s[2]] = s[:2]
                        pos[s[2]] = p + 16 * n
        for i in doppie:
            vecchie.pop(i, None)
        if not invertite(vecchie, nuove):
            continue
        sua = {i: _battuta(be, *vecchie[i]) for i in vecchie}
        da_rifare = set()
        for _ in range(8):
            n0 = len(da_rifare)
            for i in invertite(vecchie, nuove):
                for z in (sua[i], _battuta(bj, *nuove[i])):
                    if z and z[2] in coppia:
                        da_rifare.add(z[2])
            for i in vecchie:
                if i in nuove and sua[i]:
                    z = _battuta(bj, *nuove[i])
                    if z and z[2] != sua[i][2] and (z[2] in da_rifare or sua[i][2] in da_rifare):
                        da_rifare |= {y for y in (z[2], sua[i][2]) if y in coppia}
            for i in vecchie:
                if i in nuove and sua[i] and sua[i][2] in da_rifare:
                    c, j = coppia[sua[i][2]]
                    r = (j[1] - j[0]) / max(1, c[1] - c[0])
                    a = round(j[0] + (vecchie[i][0] - c[0]) * r)
                    b = max(a + 1, round(j[0] + (vecchie[i][1] - c[0]) * r))
                    if nuove[i] != (a, b):
                        nuove[i] = (a, b)
                        spostate += 1
            if len(da_rifare) == n0:
                break
        for i, (a, b) in nuove.items():
            struct.pack_into("<II", d, pos[i], max(0, a), max(a, b))
    _ripulisci(d)
    return bytes(d), spostate


def _ripulisci(d):
    """Dentro ogni traccia tradotta: righe in ordine di tempo e senza sovrapposizioni."""
    for lingua, p, es in list(posizioni(bytes(d))):
        if lingua != 2:
            for n, s in enumerate(u3ds.tidy(es)):
                struct.pack_into("<4I", d, p + 16 * n, *s)


def filmato_segreto(jp, eu, testi):
    """di503: le voci sono dentro il video SEC.mp4, quindi non ci sono battute a cui agganciarsi.

    Tre ritocchi decisi leggendo i testi:
      1. le righe 0xE381A00 e 0xE380100 appartengono alla stessa battuta giapponese;
      2. la battuta giapponese 0xE380600 non ha una riga tradotta: la riga prima resta
         a schermo fino alla sua fine;
      3. la riga 0xE381800 resta poco piu' a lungo."""
    m, _ = unisci(FILMATO_SEGRETO, jp, eu, testi, righe_assenti=False)
    d = bytearray(m)
    tj = {e[2]: e for e in Copione(jp).righe(2)}
    ceu = Copione(eu)
    PRIMA, DIVISA, SECONDA, MUTA, BREVE = 0xE380000, 0xE381A00, 0xE380100, 0xE380600, 0xE381800
    for lingua, p, es in list(posizioni(bytes(d))):
        if lingua == 2:
            continue
        old = {e[2]: e for e in ceu.righe(lingua)}
        n = {e[2]: list(e[:2]) for e in es}
        if all(k in n for k in (PRIMA, DIVISA, SECONDA)) and old[PRIMA][0] < old[DIVISA][0] < old[SECONDA][0]:
            n[PRIMA] = list(tj[PRIMA][:2])
            js, je = tj[SECONDA][:2]
            es0, ee0 = old[DIVISA][0], old[SECONDA][1]

            def porta(t):
                return round(js + (t - es0) * (je - js) / (ee0 - es0))
            n[DIVISA] = [porta(old[DIVISA][0]), porta(old[DIVISA][1])]
            n[SECONDA] = [porta(old[SECONDA][0]), je]
        es = u3ds.tidy([(n[e[2]][0], n[e[2]][1], e[2], e[3]) for e in es])
        if MUTA in tj and MUTA not in n:
            fine_prima = max(e[1] for e in tj.values() if e[1] <= tj[MUTA][0])
            for k, e in enumerate(es[:-1]):
                dopo = es[k + 1][0]
                if e[1] == fine_prima:
                    es[k] = (e[0], min(tj[MUTA][1], dopo - 2), e[2], e[3])
                elif e[2] == BREVE and e[1] == tj[BREVE][1]:
                    es[k] = (e[0], min(e[1] + 17, dopo - 2), e[2], e[3])
        for q, e in enumerate(es):
            struct.pack_into("<4I", d, p + 16 * q, *e)
    return bytes(d)


def crea(sigla, jp, eu, testi):
    """Copione finale di una scena, pronto da salvare al posto di quello europeo."""
    if sigla == FILMATO_SEGRETO:
        return metti_involucro(filmato_segreto(jp, eu, testi))
    m, _ = unisci(sigla, jp, eu, testi)
    return metti_involucro(riordina(m, eu)[0])


def confronta(jp, eu):
    """Perche' una scena va rifatta (None se va bene quella europea)."""
    if jp == eu:
        return None
    a, b = Copione(jp), Copione(eu)
    ba, bb = a.battute(), b.battute()
    if not ba and not bb:
        # senza voci: conta solo se cambia la durata (e' il caso del filmato segreto)
        return "filmato" if a.durata != b.durata else None
    if [c[2] for c in ba] != [c[2] for c in bb] or a.durata != b.durata:
        return "rimontata"
    if max(abs(x[0] - y[0]) for x, y in zip(ba, bb)) > 3:
        return "rimontata"
    if max(abs(x[1] - y[1]) for x, y in zip(ba, bb)) > 3:
        return "durata delle battute"
    bocca = [[k[:3] for k in u3ds.EXA(togli_involucro(x, b"@EXA")).face_keys("LIP")] for x in (jp, eu)]
    return "solo bocca" if bocca[0] != bocca[1] else None
