"""Prova l'intera catena su un gioco finto, creato qui."""
import contextlib
import hashlib
import importlib
import io
import os
import struct
import sys
import tempfile
import unittest

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(QUI, "..", "strumenti"))
from copioni import Copione, metti_involucro
from psarc import Psarc

analizza, crea, verifica, ricrea = (importlib.import_module(x) for x in
                                    ("1_analizza", "2_crea_scene", "3_verifica", "5_ricrea_psarc"))
A, B, C = 0xE010000, 0xE010100, 0xE010200


def finto_psarc(p, files):
    dati = ["\n".join(files).encode()] + list(files.values())
    md5 = [bytes(16)] + [hashlib.md5(n.encode()).digest() for n in files]
    z = [len(d[i:i + 65536]) % 65536 for d in dati for i in range(0, len(d), 65536)]
    toc = 32 + 30 * len(dati) + 2 * len(z)
    t, k, o = b"", 0, toc
    for h, d in zip(md5, dati):
        t += h + struct.pack(">I", k) + len(d).to_bytes(5, "big") + o.to_bytes(5, "big")
        k += (len(d) + 65535) // 65536
        o += len(d)
    with open(p, "wb") as f:
        f.write(struct.pack(">4sHH4sIIIII", b"PSAR", 1, 4, b"zlib", toc, 30, len(dati), 65536, 0) + t
                + struct.pack(f">{len(z)}H", *z) + b"".join(dati))


def copione(durata, battute, tracce):
    """battute: [(inizio, fine, nome)], tracce: [(lingua, [(inizio, fine, messaggio)])]"""
    parole, posti = b"\0", {}
    for _, _, n in battute:
        posti[n] = len(parole)
        parole += n.encode() + b"\0"
    corpo = struct.pack("<I", len(battute)) + b"".join(struct.pack("<3I", a, b, posti[n]) for a, b, n in battute)
    corpo += struct.pack("<2I", 0, len(tracce))
    for lingua, righe in tracce:
        corpo += struct.pack("<2I", lingua, len(righe)) + b"".join(struct.pack("<4I", *r, 0) for r in righe)
    corpo += bytes(16)
    testa = b"@EXA" + bytes(4) + b"yt999".ljust(16, b"\0") + struct.pack("<2I", 0x20 + len(corpo), durata)
    return metti_involucro(testa + corpo + parole)


def ctd(testi):
    eo, n = 20, len(testi)
    voci, coda = b"", b""
    for m, t in testi.items():
        voci += struct.pack("<IHH", m, eo + 8 * n + len(coda), 0)
        coda += t.encode("utf-16le") + b"\0\0"
    return metti_involucro(b"@CTD" + bytes(8) + struct.pack("<HHI", n, 0, eo) + voci + coda)


def esegui(modulo, *argomenti):
    vecchio, sys.argv, fuori = sys.argv, ["x", *argomenti], io.StringIO()
    esito = 0
    try:
        with contextlib.redirect_stdout(fuori):
            modulo.main()
    except SystemExit as e:
        esito = e.code
    finally:
        sys.argv = vecchio
    return esito, fuori.getvalue()


class Prove(unittest.TestCase):
    def test_catena_completa(self):
        se = "sound/%s/output/SE/ev_yt999.scd"
        scena, resto = "event/%s/yt/yt999/bin/yt999.exa", "event/%s/yt/yt998/bin/yt998.exa"
        uguale = copione(50, [(1, 20, "vo_z")], [(2, [(1, 20, A)]), (0x302, [(1, 20, A)])])
        battute_jp = [(30, 80, "vo_a"), (120, 220, "vo_b")]
        # in italiano la seconda battuta e' divisa in due righe
        trad = [(10, 50, A), (60, 90, B), (91, 120, C)]
        eu = copione(150, [(10, 50, "vo_a"), (60, 120, "vo_b")],
                     [(2, [(10, 50, A), (60, 120, B)])] + [(l, trad) for l in (0x102, 0x202, 0x302, 0x402, 0x502)])
        jp = copione(260, battute_jp, [(2, [(30, 80, A), (120, 220, B)])])
        with tempfile.TemporaryDirectory() as t:
            e, j, o = (os.path.join(t, x) for x in ("EU", "JP", "OUT"))
            os.mkdir(e)
            os.mkdir(j)
            finto_psarc(os.path.join(e, "kh3d_first.psarc"), {scena % "en": eu, resto % "en": uguale, "altro/x.bin": b"x" * 99})
            finto_psarc(os.path.join(e, "kh3d_second.psarc"), {
                se % "en": b"rumore inglese",
                **{f"message/{l}/event/yt/yt.ctd": ctd({A: "uno", B: "due", C: "tre"}) for l in ("en", "fr", "de", "it", "es")}})
            # nella versione giapponese i file stanno nell'altro archivio
            finto_psarc(os.path.join(j, "kh3d_first.psarc"), {se % "jp": b"rumore giapponese"})
            finto_psarc(os.path.join(j, "kh3d_second.psarc"), {scena % "jp": jp, resto % "jp": uguale})
            self.assertIn("rimontata: 1 scene", esegui(analizza, "--eu", e, "--jp", j)[1])
            self.assertEqual(esegui(crea, "--eu", e, "--jp", j, "--out", o)[0], 0)
            esito, detto = esegui(verifica, "--eu", e, "--jp", j, "--out", o)
            self.assertEqual(esito, 0, detto)
            with open(os.path.join(o, "kh3d_first", *(scena % "en").split("/")), "rb") as f:
                x = f.read()
            c = Copione(x)
            self.assertEqual((c.durata, c.battute()), (260, battute_jp))
            it = c.righe(0x302)
            self.assertEqual([r[2] for r in it], [A, B, C])
            self.assertEqual(it[0][:2], (30, 80))
            self.assertEqual((it[1][0], it[2][1]), (120, 220))
            self.assertLessEqual(it[1][1], it[2][0])
            for parte in ("kh3d_first", "kh3d_second"):
                nuovo = os.path.join(t, parte + ".psarc")
                esito, detto = esegui(ricrea, os.path.join(e, parte + ".psarc"), os.path.join(o, parte), nuovo)
                self.assertEqual(esito, 0, detto)
            p = Psarc(os.path.join(t, "kh3d_first.psarc"))
            self.assertEqual((p.leggi(scena % "en"), p.leggi(resto % "en"), p.leggi("altro/x.bin")), (x, uguale, b"x" * 99))
            p.f.close()
            p = Psarc(os.path.join(t, "kh3d_second.psarc"))
            self.assertEqual(p.leggi(se % "en"), b"rumore giapponese")
            p.f.close()


if __name__ == "__main__":
    unittest.main()
