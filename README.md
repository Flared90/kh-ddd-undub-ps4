# Kingdom Hearts Dream Drop Distance HD – Undub giapponese (PS4)

**Italiano** · [English](README.en.md)

Programmi per avere **voci, labiale e tempi giapponesi** in *Kingdom Hearts Dream Drop Distance HD*, con menu,
testi e sottotitoli **in italiano** (restano anche le altre lingue europee). Il gioco fa parte di *Kingdom
Hearts HD 2.8 Final Chapter Prologue*.

> ## ⚠️ Serve la tua copia originale
> Servono la versione **europea** (CUSA05787) e quella **giapponese**, con l'aggiornamento 1.05.
>
> I file vanno estratti dalla **tua** copia. Qui **non c'è nessun file del gioco**: né testi, né audio,
> né eseguibili, né chiavi. Per favore non chiederli.

## Come funziona

Scambiare solo le voci non basta. Ogni scena ha un **copione** (`.exa`) che dice quando parte una battuta,
quando si muove la bocca e quando appare un sottotitolo. Molte scene sono state riadattate all'inglese, e
alcune rimontate: lì le battute giapponesi si accavallano e i sottotitoli vanno fuori tempo.

I programmi partono quindi dal copione **giapponese**, che ha già i tempi giusti, e ci inseriscono i
sottotitoli europei ricalcolandone i tempi:

1. una riga che esiste anche in giapponese ne prende i tempi esatti;
2. se la traduzione divide una battuta in più righe, queste si dividono il suo spazio;
3. se invece unisce più battute, la riga le copre tutte;
4. se l'ordine delle parole giapponese scambierebbe due righe, resta l'ordine della traduzione.

Su 200 scene ne vengono rifatte 125. Le altre vanno già bene.

## Quali file cambiano

| Cosa | Nella versione giapponese | Nella versione europea | Come |
|---|---|---|---|
| Voci delle scene (2645) | `sound/jp/output/VOICE/EVENT/` | `sound/en/output/VOICE/EVENT/` | a mano |
| Voci di battaglia (14) | `sound/jp/output/VOICE/BATTLE/` | `sound/en/output/VOICE/BATTLE/` | a mano |
| Copioni (125) | `event/jp/.../*.exa` | `event/en/.../*.exa` | `2_crea_scene.py` |
| Effetti sonori (9) | `sound/jp/output/SE/` | `sound/en/output/SE/` | `2_crea_scene.py` |
| Filmato segreto | `SEC.mp4` | `KH3D/KH3D_ReSourcePS4/movie/en/SEC.mp4`, nell'aggiornamento | a mano |
| Labiale delle animazioni | – | `kh3d.elf` | a mano, [vedi sotto](#labiale) |

**Attenzione:** uno stesso file può stare in `kh3d_first` in una versione e in `kh3d_second` nell'altra. Va
messo **dove si trova in quella europea**.

## Come si usa

Serve solo Python 3.8 o più recente. Gli archivi `.psarc` devono essere già fuori dai pacchetti del gioco.

`EUROPEA` e `GIAPPONESE` sono due cartelle, ognuna con dentro `kh3d_first.psarc` e `kh3d_second.psarc`
**originali**.

**1. Estrai le voci giapponesi**

```
python strumenti\psarc.py estrai GIAPPONESE\kh3d_first.psarc  VOCI\kh3d_first  VOICE/
python strumenti\psarc.py estrai GIAPPONESE\kh3d_second.psarc VOCI\kh3d_second VOICE/
```

**2. Crea i copioni corretti e controllali**

```
python strumenti\1_analizza.py   --eu EUROPEA --jp GIAPPONESE
python strumenti\2_crea_scene.py --eu EUROPEA --jp GIAPPONESE --out CORRETTI
python strumenti\3_verifica.py   --eu EUROPEA --jp GIAPPONESE --out CORRETTI
```

Il primo elenca soltanto le scene da rifare. Il terzo deve finire con `nessun problema`.

**3. Aggiungi le voci** in `CORRETTI`, cambiando `sound/jp` in `sound/en` e rispettando la parte
(`kh3d_first` o `kh3d_second`) della versione europea.

**4. Ricrea gli archivi**

```
python strumenti\5_ricrea_psarc.py EUROPEA\kh3d_first.psarc  CORRETTI\kh3d_first  NUOVI\kh3d_first.psarc
python strumenti\5_ricrea_psarc.py EUROPEA\kh3d_second.psarc CORRETTI\kh3d_second NUOVI\kh3d_second.psarc
```

La cartella `NUOVI` deve esistere. Se un file è nella parte sbagliata, il programma si ferma e lo dice.

**5. Filmato segreto.** Metti il `SEC.mp4` giapponese al posto di quello europeo. Il suo copione (`di503`) è
già fra quelli corretti.

**6. Ricrea i pacchetti** con il programma che usi di solito.

## Labiale

La bocca si muove in due modi:

- **nel copione**: si sistema da sola al punto 2;
- **nelle animazioni (`.pam`)**: il gioco ne ha due serie, in `chara` e in `motionNE`. Nell'undub sono
  stati **invertiti i due percorsi dentro l'eseguibile** `kh3d.elf`: dove c'era `chara` ora c'è `motionNE`, e
  viceversa. Così il gioco carica le animazioni giuste
  senza dover copiare nessun file. Senza questo passaggio, in alcune scene la bocca può seguire le voci inglesi.

Un percorso nell'eseguibile si cambia con un editor esadecimale, lavorando su una copia. Il file deve
restare della stessa dimensione: se il testo nuovo è più corto, lo spazio che avanza va riempito con byte `00`; se
è più lungo, può occupare solo i byte `00` liberi subito dopo, lasciandone almeno uno alla fine.

`4_confronta_animazioni.py` elenca le animazioni diverse fra le due cartelle (vuole gli archivi estratti).

## Da sapere

- Gli originali non vengono mai modificati, e ogni archivio creato viene riletto e confrontato.
- **Cosa è stato provato.** L'undub è stato provato nel gioco. I programmi usati allora erano temporanei e sono
  stati riscritti: il filmato segreto esce identico a quello definitivo, e in `yt151` e `yt352` i tempi italiani,
  inglesi e spagnoli coincidono. **Non** sono stati ripetuti su tutto il gioco, e `5_ricrea_psarc.py` è stato
  provato solo con archivi finti. Esegui sempre `3_verifica.py`.
- Dove la traduzione divide una battuta, il punto di stacco è stimato e può essere un po' in anticipo o in ritardo.
- Prova automatica: `python -m unittest discover test`

## Crediti

- `strumenti/kh3d_undub_3ds.py` è **kh3d-undub 1.3.0**, lo strumento per la versione 3DS di un altro utente, incluso
  senza modifiche **con il suo permesso**. Calcola i tempi dei sottotitoli.

## Note legali

Progetto amatoriale e gratuito, non affiliato né approvato da Square Enix né da Disney. Il gioco e tutti i suoi
contenuti appartengono ai rispettivi proprietari.
