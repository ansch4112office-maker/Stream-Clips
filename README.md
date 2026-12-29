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

## Mehrere Kanäle (YouTube und TikTok)
`kanaele.json` legt fest, welche Streamer auf welchen Kanal gehen (`streamer`: Login klein geschrieben → Kanalschlüssel). Standard ist der Kanal `haupt` (deutsche Streamer). Ein zweiter Kanal ist vorbereitet (`astreamer`, A-Streamer); Streamer, die nicht in `streamer` stehen, gehen an `haupt`.

- YouTube: Jeder Kanal hat eigene Zugangsdaten. `haupt` nutzt wie bisher `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. `astreamer` erwartet `YT2_CLIENT_ID`, `YT2_CLIENT_SECRET`, `YT2_REFRESH_TOKEN` (GitHub-Secrets).
- TikTok (über Zernio): Jeder Kanal nutzt seine eigene Account-ID. `haupt` nutzt `ZERNIO_TIKTOK_ACCOUNT_ID`, `astreamer` nutzt `ZERNIO_TIKTOK_ACCOUNT_ID_2` (GitHub-Variable).
- Beide Kanäle haben dieselben Regeln: höchstens 10 Uploads pro Tag, dieselben Upload-Slots (14 Uhr 4, 16 Uhr 3, 18 Uhr 3 = 10 Plätze pro Tag), dasselbe Limit pro Streamer (`MAX_PER_STREAMER`) und dasselbe Ranking und Longform am selben Tag zur selben Zeit (20 Uhr bzw. Montag 14 Uhr), jeweils aus den eigenen Clips des Kanals.
- Das Ranking-Short geht nach dem YouTube-Upload zusätzlich auf TikTok: gleiches Video, gleicher 20-Uhr-Slot, TikTok-Konto des Kanals. Scheitert TikTok, bleibt der YouTube-Upload gültig; ein Stand auf `laeuft` wird nie erneut gepostet.
- Die Upload-Grenze ist für alle Kanäle gemeinsam (`data/upload_limit.json`): Sperrt YouTube einen Kanal oder wird die Grenze gesetzt, sind automatisch alle Kanäle gleich betroffen. Auch die Tagesgrenze `MAX_UPLOADS` gilt gleich für alle Kanäle und wird zentral über die GitHub-Variable `MAX_UPLOADS` gesetzt (Standard 10). Jeder Kanal hat nur sein eigenes Tageskontingent.
- Der Views-Bericht erscheint täglich in drei Auswertungen: `data/viewsberichte_de.md` für den Hauptkanal `haupt` (Deutsche Streamer), `data/viewsberichte_na.md` für `astreamer` (A-Streamer) und `data/viewsberichte_alle.md` als Gesamtbericht über alle in `kanaele.json` verbundenen Kanäle. Jeder Kanalbericht wertet nur die Videos seines Kanals aus (Clips, Ranking und Longform). Der Gesamtbericht führt alle Kanäle zusammen und zeigt zusätzlich eine Tabelle `Kanal` sowie die TikTok-Zahlen aller Kanäle. Alte Einträge ohne Feld `kanal` zählen zum Hauptkanal. Jeder Bericht enthält zusätzlich einen Abschnitt `TikTok` mit den Zahlen des TikTok-Kontos dieses Kanals (letzte 45 Tage, über Zernio). Ausgewertet werden nur TikTok-Videos, die das Tool selbst hochgeladen hat (Zernio-Post-ID in `data/uploads/` bzw. `data/ranking/`); andere Videos des Kontos werden nur gezählt. Videos bleiben nur begrenzt im Bericht: normale Clips 45 Tage, Ranking und Longform 60 Tage ab Veröffentlichung; ältere Videos bleiben in den Daten, werden aber nicht mehr ausgewertet. Dafür braucht der Views-Workflow `ZERNIO_API_KEY` (Secret) sowie die Variablen `ZERNIO_TIKTOK_ACCOUNT_ID` und `ZERNIO_TIKTOK_ACCOUNT_ID_2`; in Zernio muss der Analytics-Zugang gebucht sein. Fehlt etwas, nennt der Abschnitt nur den Grund und der YouTube-Bericht läuft normal weiter.
- Fehlen die Zugangsdaten eines zweiten Kanals, werden nur dessen Clips übersprungen (Status `auth`, Lauf bleibt pending); Clips auf `haupt` laufen normal weiter. Es gibt keinen Rückfall auf den Hauptkanal.

Neuen Streamer einem Kanal zuordnen: in `kanaele.json` unter `streamer` z. B. `"trymacs": "astreamer"` eintragen. Danach die passenden Secrets/Variablen in GitHub setzen.

## Upload-Pause (ein Tag ohne Upload)
Für einen Tag mit absolut keinem Upload auf keinem Kanal und keiner Plattform steht in `data/upload_pause.txt` pro Zeile ein Datum `YYYY-MM-DD` (Europe/Berlin); Zeilen mit `#` sind Kommentare. Ist der heutige Tag oder der Slot-Tag eines Clips eingetragen, wird an dem Tag nichts ausgewählt, gerendert oder hochgeladen: keine normalen Clips, kein Ranking, kein Longform, kein TikTok, auch kein Upload-Test. Neue Upload-Slots werden nicht auf den Pausentag gelegt, sondern auf den nächsten freien Tag danach. Auch der tägliche Lauf startet an dem Tag nichts: keine VOD-Suche und keine neuen Auto-Clips-Läufe. Die Pause endet von selbst, die Zeile kann stehen bleiben; zum Beenden reicht es, das Datum zu entfernen.

Damit keine schon geplanten Videos (YouTube privat mit `publishAt`, TikTok mit `scheduledFor`) auf den Pausentag fallen, das Datum möglichst früh eintragen, am besten zwei Tage vorher. Bereits geplante Uploads müssen im YouTube Studio bzw. bei Zernio von Hand verschoben oder gelöscht werden. Einen Branch-Wechsel braucht die Pause nicht.
