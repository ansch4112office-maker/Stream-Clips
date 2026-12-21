# Stream-Clips
Findet Clips aus Stream-VODs, die möglichst viral gehen
(noch nicht richtig funktionsfähig).

## Rechte und Freigaben
In `streamers.txt` stehen nur Streamer, die Clips grundsätzlich erlaubt haben. Ein Login pro Zeile; Freigabe-Datum und Art der Freigabe können als `#`-Kommentarzeile in der Liste notiert werden (das Listenformat bleibt unverändert).

Die Streamer-Freigabe ist **keine** Freigabe für alle Inhalte im VOD. Weiterhin zu beachten:
- Hintergrundmusik (Songs oder Twitch-/YouTube-Musik im Stream),
- fremde Videoausschnitte (andere Streams, Werbe- oder Spielclips),
- Plattformregeln zu wiederverwendeten Inhalten.

Es gibt keine automatische Rechteprüfung. Im Zweifel Clip nicht veröffentlichen oder vorher klären.

## Layout (Box-Design)
Alle fertigen Clips und das Ranking-Short nutzen dieselbe Gestaltung (Maße zentral in `scripts/layout.py`):

- Canvas: 1080x1920, einfarbig dunkler Hintergrund `#0D0D0D` (`BG_FARBE`).
- Video-Box: 1000x1200 an x=40, y=380, Eckenradius 44. Die unteren 340 px (ab y=1580) bleiben für die YouTube-Oberfläche frei.
- Im Box-Video: oben Facecam (1000x560), darunter Gameplay (1000x640). Ohne Facecam: unscharfer Hintergrund der Box mit scharfem 16:9-Video mittig.
- Überschrift: Montserrat ExtraBold, weiß, linksbündig bei x=52, Oberkante y=170, höchstens zwei Zeilen, höchstens 960 px breit. Schriftgröße startet bei 76 px und schrumpft bei Bedarf bis 52 px; erst dann wird mit „…“ gekürzt. Text: `FINAL_HOOK_TEXT`, sonst `FINAL_TITLE`. Die Überschrift steht von der ersten bis zur letzten Sekunde, auch im Intro und Loop-Intro.
- Untertitel: innerhalb der Box (1000x1200), weiß mit lila Kasten `#B26BFF` hinter dem gesprochenen Wort, Position `SUB_Y=1000`, Schriftgröße 76, maximale Breite 880.
- Intro: 2,5 s Höhepunkt im Box-Layout ohne Untertitel, mit Überschrift oben und Whoosh an der Naht. Der frühere weiße Hook-Kasten ist entfernt. Das Loop-Intro funktioniert wie bisher, nur im neuen Layout.
- Ranking-Short: `Top 5` oben links, darunter fünf Plätze mit Platzhalter-Balken, die beim Clipstart durch den Kurztitel ersetzt werden. Clip-Box 720x864 an x=180, y=700 (Radius 32); alles unter y=1564 bleibt frei. Als Hauptteil-Artefakt zählt nur das Box-Video mit 1000x1200; ältere 1080x1920-Hauptteile werden ausgelassen.
- Renderweg: `to_split.py`/`to_vertical.py` erzeugen das Box-Video, `karte.py` setzt es auf den Canvas und brennt die Überschrift ein, `finalize.py` fügt Intro, Whoosh und Lautheit hinzu.
