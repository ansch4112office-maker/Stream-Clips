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
- Beide Kanäle haben dieselben Regeln: höchstens 10 Uploads pro Tag, dieselben festen Upload-Zeiten (9 Clip-Zeiten von 14:07 bis 19:25, siehe „Feste Upload-Zeiten“), dasselbe Limit pro Streamer (`MAX_PER_STREAMER`) und dasselbe Ranking und Longform am selben Tag zur selben Zeit (20:03 bzw. Montag 14 Uhr), jeweils aus den eigenen Clips des Kanals.
- Das Ranking-Short erscheint um 20:03. Auf TikTok geht es nur, solange `TIKTOK_MAX_PRO_TAG` 0 ist; solange die Zwei-Clip-Regel läuft, gehören die TikTok-Plätze den besten Clips des Tages. Scheitert TikTok, bleibt der YouTube-Upload gültig; ein Stand auf `laeuft` wird nie erneut gepostet.
- Die Upload-Grenze ist für alle Kanäle gemeinsam (`data/upload_limit.json`): Sperrt YouTube einen Kanal oder wird die Grenze gesetzt, sind automatisch alle Kanäle gleich betroffen. Auch die Tagesgrenze `MAX_UPLOADS` gilt gleich für alle Kanäle und wird zentral über die GitHub-Variable `MAX_UPLOADS` gesetzt (Standard 10). Jeder Kanal hat nur sein eigenes Tageskontingent.
- Der Views-Bericht erscheint täglich in drei Auswertungen: `data/viewsberichte_de.md` für den Hauptkanal `haupt` (Deutsche Streamer), `data/viewsberichte_na.md` für `astreamer` (A-Streamer) und `data/viewsberichte_alle.md` als Gesamtbericht über alle in `kanaele.json` verbundenen Kanäle. Jeder Kanalbericht wertet nur die Videos seines Kanals aus (Clips, Ranking und Longform). Der Gesamtbericht führt alle Kanäle zusammen und zeigt zusätzlich eine Tabelle `Kanal` sowie die TikTok-Zahlen aller Kanäle. Alte Einträge ohne Feld `kanal` zählen zum Hauptkanal. Jeder Bericht enthält zusätzlich einen Abschnitt `TikTok` mit den Zahlen des TikTok-Kontos dieses Kanals (letzte 45 Tage, über Zernio). Ausgewertet werden nur TikTok-Videos, die das Tool selbst hochgeladen hat (Zernio-Post-ID in `data/uploads/` bzw. `data/ranking/`); andere Videos des Kontos werden nur gezählt. Videos bleiben nur begrenzt im Bericht: normale Clips 45 Tage, Ranking und Longform 60 Tage ab Veröffentlichung; ältere Videos bleiben in den Daten, werden aber nicht mehr ausgewertet. Dafür braucht der Views-Workflow `ZERNIO_API_KEY` (Secret) sowie die Variablen `ZERNIO_TIKTOK_ACCOUNT_ID` und `ZERNIO_TIKTOK_ACCOUNT_ID_2`; in Zernio muss der Analytics-Zugang gebucht sein. Fehlt etwas, nennt der Abschnitt nur den Grund und der YouTube-Bericht läuft normal weiter.
- Fehlen die Zugangsdaten eines zweiten Kanals, werden nur dessen Clips übersprungen (Status `auth`, Lauf bleibt pending); Clips auf `haupt` laufen normal weiter. Es gibt keinen Rückfall auf den Hauptkanal.

Neuen Streamer einem Kanal zuordnen: in `kanaele.json` unter `streamer` z. B. `"trymacs": "astreamer"` eintragen. Danach die passenden Secrets/Variablen in GitHub setzen.

## Upload-Pause (ein Tag ohne Upload)
Für einen Tag mit absolut keinem Upload auf keinem Kanal und keiner Plattform steht in `data/upload_pause.txt` pro Zeile ein Datum `YYYY-MM-DD` (Europe/Berlin); Zeilen mit `#` sind Kommentare. Ist der heutige Tag oder der Slot-Tag eines Clips eingetragen, wird an dem Tag nichts ausgewählt, gerendert oder hochgeladen: keine normalen Clips, kein Ranking, kein Longform, kein TikTok, auch kein Upload-Test. Neue Upload-Slots werden nicht auf den Pausentag gelegt, sondern auf den nächsten freien Tag danach. Auch der tägliche Lauf startet an dem Tag nichts: keine VOD-Suche und keine neuen Auto-Clips-Läufe. Die Pause endet von selbst, die Zeile kann stehen bleiben; zum Beenden reicht es, das Datum zu entfernen.

Damit keine schon geplanten Videos (YouTube privat mit `publishAt`, TikTok mit `scheduledFor`) auf den Pausentag fallen, das Datum möglichst früh eintragen, am besten zwei Tage vorher. Bereits geplante Uploads müssen im YouTube Studio bzw. bei Zernio von Hand verschoben oder gelöscht werden. Einen Branch-Wechsel braucht die Pause nicht.

## TikTok-Pause (nur TikTok, YouTube läuft weiter)
Falls nur TikTok für ein paar Tage aussetzen soll, steht in `data/tiktok_pause.txt` pro Zeile ein Datum `YYYY-MM-DD` (Europe/Berlin); Zeilen mit `#` sind Kommentare. Das Format ist wie bei `data/upload_pause.txt`. Ist der heutige Tag oder der Slot-Tag eines Clips eingetragen, wird nur der TikTok-Upload übersprungen. YouTube, Ranking und Longform laufen an diesen Tagen normal weiter.

Der TikTok-Schritt wird dann wie bei `TIKTOK_AKTIV=false` übersprungen: In der Upload-Datei steht `tiktok_status: "uebersprungen"` (nichts wird geschrieben), und dieser Clip wird nie nachträglich auf TikTok gepostet. Für einen sauberen Test nach der Pause also neue Clips ab dem ersten Tag nach der Pause nehmen. Die Pause endet von selbst; zum Beenden reicht es, das Datum zu entfernen. Einen Branch-Wechsel braucht die Pause nicht.

## Feste Upload-Zeiten
Die Upload-Zeiten der normalen Clips stehen in der Workflow-Datei `.github/workflows/veroeffentlichen.yml` in `SLOT_ZEITEN` (Europe/Berlin, je Zeit ein Clip, der beste Clip bekommt den frühesten freien Platz): `14:07, 14:41, 15:16, 15:52, 16:09, 17:02, 18:11, 18:37, 19:25`. Der zehnte Upload des Tages ist das Ranking-Short um **20:03** (Slot in `scripts/ranking.py`, `RANKING_SLOT_STUNDE`/`RANKING_SLOT_MINUTE`). Beide Kanäle haben dieselben Zeiten. Ist `SLOT_ZEITEN` leer, gilt die alte Logik mit `SLOT_STUNDEN`, `SLOT_KAPAZITAET` und `SLOT_VERSATZ_MIN`. Das Tageslimit `MAX_UPLOADS` (10, inklusive Ranking) bleibt: 9 normale Clips plus das Ranking um 20:03.

## TikTok: nur die besten zwei Clips pro Tag
Auf TikTok gehen nur die besten Clips des Tages. Pro Kanal (eigenes TikTok-Konto) und Veroeffentlichungstag (Europe/Berlin) sind hoechstens `TIKTOK_MAX_PRO_TAG` TikTok-Posts erlaubt, Standard 2. Die Auswahl markiert in `auswahl.json` je Clip `tiktok: true` für die besten Clips in Rangfolge (bester zuerst) und `tiktok: false` für den Rest. Clips mit `tiktok: false` werden für TikTok uebersprungen und nie nachgeholt; es staut sich also nichts an. Zusätzlich prüft der TikTok-Schritt vor dem Post, wie viele TikTok-Posts der Kanal an dem Tag schon hat (geplant oder fertig, inklusive Ranking) und überspringt, wenn das Limit erreicht ist. Die TikTok-Uhrzeiten stehen in `TIKTOK_ZEITEN` (Standard `14:07,18:37`, Europe/Berlin): der erste (beste) TikTok-Clip des Tages geht um 14:07 raus, der zweite um 18:37, unabhängig von ihrer YouTube-Zeit. Solange `TIKTOK_MAX_PRO_TAG` größer als 0 ist, geht das Ranking-Short nicht zusätzlich auf TikTok (die Plätze gehören den Clips); mit `TIKTOK_MAX_PRO_TAG=0` (Clips aus) gilt wieder der bisherige Weg. Beide Kanäle haben dieselbe Regel. Den Wert änderst du über die Umgebungsvariable `TIKTOK_MAX_PRO_TAG` (z. B. in der Workflow-Datei); `0` schaltet TikTok für die Clips ab.
