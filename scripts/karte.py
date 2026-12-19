"""Setzt das 1000x1200-Box-Video auf den 1080x1920-Canvas.

Pillow zeichnet einmal rahmen.png: dunkler Hintergrund (BG_FARBE) mit einem transparenten,
abgerundeten Fenster an BOX_X/BOX_Y/BOX_W/BOX_H. Die Kanten werden 4-fach ueberabgetastet.
ffmpeg legt das Box-Video per pad auf den Canvas, overlayt den Rahmen darueber und brennt
die Ueberschrift als ASS-Overlay ein.

Aufruf: python scripts/karte.py box.mp4 ausgabe.mp4 "Ueberschrift"
Fehler -> Exit-Code ungleich 0.
"""
import os
import subprocess
import sys
import tempfile

import layout


def _rgb(hexfarbe):
    h = str(hexfarbe or layout.BG_FARBE).strip().lstrip("#")
    if len(h) != 6:
        h = layout.BG_FARBE.lstrip("#")
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        h = layout.BG_FARBE.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rahmen_png(pfad, x=None, y=None, w=None, h=None, radius=None, bg=None,
               ueberabtastung=4):
    """Schreibt einen 1080x1920-Rahmen (PNG): BG_FARBE, rundes Fenster transparent."""
    from PIL import Image, ImageDraw

    x = layout.BOX_X if x is None else int(x)
    y = layout.BOX_Y if y is None else int(y)
    w = layout.BOX_W if w is None else int(w)
    h = layout.BOX_H if h is None else int(h)
    radius = layout.BOX_RADIUS if radius is None else int(radius)
    bg = layout.BG_FARBE if bg is None else bg
    s = max(1, int(ueberabtastung))

    farbe = _rgb(bg)
    # Deckende Flaeche in Canvas-Groesse; nur das Fenster wird mit 4-facher Aufloesung
    # gezeichnet und danach geglaettet als Alphakanal eingesetzt.
    bild = Image.new("RGB", (layout.W, layout.H), farbe)

    # fenster: 255 = undurchsichtig (Rahmen bleibt), 0 = transparent (Fenster)
    fenster = Image.new("L", (w * s, h * s), 255)
    d = ImageDraw.Draw(fenster)
    d.rounded_rectangle([0, 0, w * s - 1, h * s - 1], radius=radius * s, fill=0)
    fenster = fenster.resize((w, h), Image.Resampling.LANCZOS)

    alpha = Image.new("L", (layout.W, layout.H), 255)
    alpha.paste(fenster, (x, y))
    bild.putalpha(alpha)
    os.makedirs(os.path.dirname(os.path.abspath(pfad)) or ".", exist_ok=True)
    bild.save(pfad)
    return pfad


def _filter_pfad(pfad):
    """Pfad fuer eine ffmpeg-Filteroption maskieren (':', '\\', ',', ''')."""
    text = str(pfad).replace("\\", "/")
    return (text.replace(":", "\\:").replace("'", "\\'")
            .replace(",", "\\,").replace("[", "\\[").replace("]", "\\]"))


def karte_bauen(box_pfad, ausgabe, text="", rahmen_pfad=None):
    """Legt box_pfad auf den Canvas, overlayt den Rahmen und brennt die Ueberschrift ein."""
    if not os.path.exists(box_pfad):
        raise FileNotFoundError(f"Box-Video fehlt: {box_pfad}")
    tmp = tempfile.mkdtemp(prefix="karte_")
    try:
        if not rahmen_pfad:
            rahmen_pfad = os.path.join(tmp, "rahmen.png")
            rahmen_png(rahmen_pfad)
        ass_text = str(text or "").strip()
        ass_pfad = None
        if ass_text:
            ass_inhalt = layout.kopfzeile_ass(ass_text)
            if ass_inhalt:
                ass_pfad = os.path.join(tmp, "kopf.ass")
                with open(ass_pfad, "w", encoding="utf-8") as f:
                    f.write(ass_inhalt)

        farbe = layout.hex_ffmpeg(layout.BG_FARBE)
        filter_complex = (
            f"[0:v]scale={layout.BOX_W}:{layout.BOX_H},setsar=1,"
            f"pad={layout.W}:{layout.H}:{layout.BOX_X}:{layout.BOX_Y}:color={farbe}[bg];"
            "[bg][1:v]overlay=0:0:format=auto"
        )
        if ass_pfad:
            filter_complex += f",ass={_filter_pfad(ass_pfad)}:fontsdir={_filter_pfad(layout.FONTS_DIR)}"
        filter_complex += ",format=yuv420p[v]"

        os.makedirs(os.path.dirname(os.path.abspath(ausgabe)) or ".", exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", box_pfad, "-i", rahmen_pfad,
             "-filter_complex", filter_complex,
             "-map", "[v]", "-map", "0:a?",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", ausgabe],
            check=True,
        )
    finally:
        import shutil

        shutil.rmtree(tmp, ignore_errors=True)
    return ausgabe


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if len(argv) < 2:
        print(__doc__)
        return 2
    box_pfad, ausgabe = argv[0], argv[1]
    text = argv[2] if len(argv) > 2 else ""
    try:
        karte_bauen(box_pfad, ausgabe, text)
    except (Exception, SystemExit, subprocess.SubprocessError) as e:  # noqa: BLE001
        print("Karte fehlgeschlagen:", str(e)[:300])
        return 1
    print("fertig:", ausgabe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
