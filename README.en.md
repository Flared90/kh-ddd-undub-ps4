# Kingdom Hearts Dream Drop Distance HD – Japanese undub (PS4)

[Italiano](README.md) · **English**

Programs to get **Japanese voices, lip sync and timing** in *Kingdom Hearts Dream Drop Distance HD*, with menus,
text and subtitles **in Italian** (the other European languages stay available too). The game is part of
*Kingdom Hearts HD 2.8 Final Chapter Prologue*.

> ## ⚠️ You need your own original copy
> You need both the **European** version (CUSA05787) and the **Japanese** one, with the 1.05 update.
>
> The files must be extracted from **your own** copy. There are **no game files** here: no text, audio,
> executables or keys. Please do not ask for them.

## How it works

Swapping the voices is not enough. Every scene has a **script** (`.exa`) that says when a line starts, when the
mouth moves and when a subtitle appears. Many scenes were adapted to English, and some were re-cut: there the
Japanese lines overlap and the subtitles go out of sync.

So the programs start from the **Japanese** script, which already has the right timing, and insert the European
subtitles into it, recalculating their timing:

1. a line that also exists in Japanese gets its exact timing;
2. if the translation splits a spoken line into several subtitles, they share its time;
3. if it merges several spoken lines, the subtitle covers them all;
4. if Japanese word order would swap two subtitles, the order of the translation is kept.

125 scenes out of 200 are rebuilt. The others are already fine.

## Which files change

| What | In the Japanese version | In the European version | How |
|---|---|---|---|
| Scene voices (2645) | `sound/jp/output/VOICE/EVENT/` | `sound/en/output/VOICE/EVENT/` | by hand |
| Battle voices (14) | `sound/jp/output/VOICE/BATTLE/` | `sound/en/output/VOICE/BATTLE/` | by hand |
| Scripts (125) | `event/jp/.../*.exa` | `event/en/.../*.exa` | `2_crea_scene.py` |
| Sound effects (9) | `sound/jp/output/SE/` | `sound/en/output/SE/` | `2_crea_scene.py` |
| Secret movie | `SEC.mp4` | `KH3D/KH3D_ReSourcePS4/movie/en/SEC.mp4`, in the update | by hand |
| Animation lip sync | – | `kh3d.elf` | by hand, [see below](#lip-sync) |

**Careful:** the same file can be in `kh3d_first` in one version and in `kh3d_second` in the other. It must go
**where it is in the European one**.

## Usage

You only need Python 3.8 or later. The `.psarc` archives must already be out of the game packages.

`EUROPEAN` and `JAPANESE` are two folders, each containing the **original** `kh3d_first.psarc` and
`kh3d_second.psarc`.

**1. Extract the Japanese voices**

```
python strumenti\psarc.py estrai JAPANESE\kh3d_first.psarc  VOICES\kh3d_first  VOICE/
python strumenti\psarc.py estrai JAPANESE\kh3d_second.psarc VOICES\kh3d_second VOICE/
```

**2. Create the corrected scripts and check them**

```
python strumenti\1_analizza.py   --eu EUROPEAN --jp JAPANESE
python strumenti\2_crea_scene.py --eu EUROPEAN --jp JAPANESE --out FIXED
python strumenti\3_verifica.py   --eu EUROPEAN --jp JAPANESE --out FIXED
```

The first one only lists the scenes to rebuild. The third one must end with `nessun problema` ("no problems").

**3. Add the voices** to `FIXED`, changing `sound/jp` to `sound/en` and using the same part (`kh3d_first` or
`kh3d_second`) as the European version.

**4. Rebuild the archives**

```
python strumenti\5_ricrea_psarc.py EUROPEAN\kh3d_first.psarc  FIXED\kh3d_first  NEW\kh3d_first.psarc
python strumenti\5_ricrea_psarc.py EUROPEAN\kh3d_second.psarc FIXED\kh3d_second NEW\kh3d_second.psarc
```

The `NEW` folder must exist. If a file is in the wrong part, the program stops and tells you.

**5. Secret movie.** Put the Japanese `SEC.mp4` in place of the European one. Its script (`di503`) is already
among the corrected ones.

**6. Rebuild the packages** with the program you normally use.

## Lip sync

The mouth moves in two ways:

- **in the script**: step 2 takes care of it;
- **in the animations (`.pam`)**: the game has two sets, in `chara` and in `motionNE`. In the undub **the
  two paths were swapped inside the executable** `kh3d.elf`: where it said `chara` it now says `motionNE`, and
  vice versa. This way the game loads the right animations without copying
  any file. Without this step, in some scenes the mouth may follow the English voices.

A path in the executable can be changed with a hex editor, working on a copy. The file must keep the same size:
if the new text is shorter, fill the remaining space with `00` bytes; if it is longer, it can only use the free
`00` bytes right after it, leaving at least one at the end.

`4_confronta_animazioni.py` lists the animations that differ between the two folders (it needs the archives
extracted).

## Good to know

- The originals are never modified, and every new archive is read back and compared.
- The programs print their messages in Italian.
- **What has been tested.** The undub was tested in the game. The programs used back then were temporary and have
  been rewritten: the secret movie script comes out identical to the final one, and in `yt151` and `yt352` the
  Italian, English and Spanish timings match. They have **not** been run again on the whole game, and
  `5_ricrea_psarc.py` has been tested only with made-up archives. Always run `3_verifica.py`.
- Where the translation splits a spoken line, the split point is an estimate and may be slightly early or late.
- Automatic test: `python -m unittest discover test`

## Credits

- `strumenti/kh3d_undub_3ds.py` is **kh3d-undub 1.3.0**, another user's tool for the 3DS version, included
  unmodified **with their permission**. It calculates the subtitle timing.

## Legal notes

A free, amateur project, not affiliated with or endorsed by Square Enix or Disney. The game and all its contents
belong to their respective owners.
