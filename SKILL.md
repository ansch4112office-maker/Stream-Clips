Stream-Clips
Regeln
Nur Streamer, die in streamers.txt stehen (Clips offiziell erlaubt). Steht der Streamer nicht drin: nicht weitermachen, Nutzer darauf hinweisen.
Streamername und Original-Link immer in die Beschreibung jedes Clips schreiben.
Rechte: Eine Freigabe in streamers.txt erlaubt Clips des Streamers, aber nicht automatisch alle Inhalte im VOD. Hintergrundmusik, fremde Videoausschnitte (andere Streams, Werbe- oder Spielclips) und Plattformregeln zu wiederverwendeten Inhalten koennen weiterhin Rechte Dritter oder Sperren bedeuten. Bei Musik im Hintergrund darauf hinweisen; im Zweifel Clip nicht veroeffentlichen. Freigabe-Datum und Art koennen als #-Kommentarzeile in streamers.txt stehen.
Ablauf
Nutzer schickt VOD-Link und Streamername.
Nutzer startet in GitHub unter Actions den Workflow "Transkribieren" mit Link, Streamer, Start und Ende (Format HH:MM:SS, z. B. Start 01:00:00, Ende 02:00:00). Ergebnis landet in data/latest.json.
data/latest.json lesen. Enthalten sind loud_moments (laute Lautstaerke-Spitzen: jedes 5-Sekunden-Fenster im Vergleich zur Baseline der 10 Minuten davor, nicht zum Median des ganzen VODs, Faktor mindestens 1.6) und transcript (Text mit Zeitstempeln).
5 bis 10 Clips auswaehlen, jeweils 10 bis 45 Sekunden. Laenger bis 90 Sekunden nur, wenn die Pointe sonst nicht verstaendlich ist (braucht_ueberlaenge). Gute Kandidaten:
laute Reaktion plus passender Text im Transkript (Lachen, Schreien, "was?!")
klare Pointe oder Wendung in wenigen Saetzen
Moment, der ohne Vorwissen verstaendlich ist
Start etwa 6 Sekunden vor dem Hoehepunkt (hoechstens 8 Sekunden), Ende etwa 5 Sekunden nach dem Hoehepunkt (hoechstens 8 Sekunden), nie mitten im Satz
Ausgabe pro Clip als Tabelle oder Liste:
Start- und Endzeit (HH:MM:SS)
Hook fuer die ersten Sekunden
Titel ohne Hashtags
Hoechstens 3 Hashtags (nur in der Beschreibung): Anzeigename, Spiel oder Event, Situations-Tag (Crashout, FunnyMoment, Fail, Clutch, Reaktion, Action). Generische Hashtags wie #viral, #shorts, #fyp werden entfernt
Beschreibung mit Streamername und Original-Link
eine Zeile Begruendung, warum der Moment funktionieren koennte
Nutzer startet pro Clip den Workflow "Clip schneiden" mit Link, Start, Ende und Name. Die fertige 1080x1920-Datei liegt danach als Artifact beim Workflow-Lauf.
Layout und Design
Canvas bleibt 1080x1920, Hintergrund einfarbig #0D0D0D (BG_FARBE in scripts/layout.py). Keine zusaetzliche Karte.
Die Video-Box ist 1000x1200 an x=40, y=380, mit abgerundeten Ecken (Radius 44). Die unteren 340 px bleiben fuer die YouTube-Oberflaeche frei.
Box-Video: oben Facecam 1000x560, darunter Gameplay 1000x640. Ohne Facecam: unscharfer Hintergrund der Box plus scharfes 16:9-Video mittig. to_split.py/to_vertical.py liefern direkt das 1000x1200-Box-Video.
Ueberschrift: Montserrat ExtraBold, weiss, linksbuendig x=52, Oberkante y=170, hoechstens 2 Zeilen, hoechstens 960 px breit. Start 76 px, bei Bedarf bis 52 px verkleinern, erst dann mit "…" kuerzen. Normale Gross-/Kleinschreibung. Text = FINAL_HOOK_TEXT, sonst FINAL_TITLE. Die Ueberschrift steht die ganze Zeit auch im Intro und Loop-Intro (karte.py, ASS-Overlay).
Untertitel sitzen IN der Box (1000x1200): PlayResX 1000, PlayResY 1200, SUB_Y=1000, SUB_SIZE=76, maximale Breite 880, hoechstens 3 Woerter pro Einblendung. Alle Woerter stehen in Grossbuchstaben. Stil bleibt weiss mit lila Kasten #B26BFF hinter dem gesprochenen Wort.
Intro: 2,5 s Hoehepunkt im Box-Layout ohne Untertitel, mit Ueberschrift oben und Whoosh an der Naht. Der fruehere weisse Hook-Kasten ist entfernt. Loop-Intro bleibt, nur im neuen Layout; es braucht einen Nachlauf von 2 bis 5 Sekunden und einen Hauptteil von mindestens 5 Sekunden.
Ranking-Short: pro Clip 3,5 s vor und 5 s nach dem Hoehepunkt (insgesamt 8 bis 11 s). Dunkler Hintergrund, Titel "Top 5" (Montserrat ExtraBold 96 px, weiss, x=56, y=150), Liste ab y=290 mit 78 px Zeilenabstand, Nummern 60 px (Platz 1 gold #FFC700, Plaetze 2-5 grau #9A9A9A), Kurztitel 52 px weiss ab x=146 (max. 894 px). Bis zum Clipstart steht ein grauer Platzhalter-Balken (#2B2B2B, 28 px hoch, Radius 8). Keine Verbindungslinie. Clip-Box 720x864 an x=180, y=700, Radius 32; unter y=1564 bleibt alles frei.
Fuer das Ranking ist <clip>_haupt.mp4 jetzt das volle Box-Video (1000x1200, Untertitel, ohne Intro, ohne Ueberschrift, ohne Hintergrund). Aeltere Hauptteile in 1080x1920 werden ausgelassen; das Ranking pausiert, bis wieder 5 Clips im neuen Format vorliegen.
Ranking-Timing: Der Ranking-Lauf startet frueh am Tag (zeitgleich mit "Taeglich") und plant die Veroeffentlichung fuer 20:03 Uhr (Europe/Berlin). Ein Lauf nach 19:43 Uhr Berlin gibt auf. Auf TikTok geht das Ranking nur, solange TIKTOK_MAX_PRO_TAG 0 ist (sonst gehoeren die TikTok-Plaetze den besten Clips des Tages).
Veroeffentlichen und Tageslimit
Clips laufen automatisch ueber die Workflows "Taeglich" und "Veroeffentlichen" (scripts/daily_publish.py). Nach jedem YouTube-Upload folgt ein TikTok-Upload ueber Zernio (TIKTOK_AKTIV=false schaltet ihn ab; ohne ZERNIO_API_KEY wird TikTok uebersprungen).
Es gibt zwei Kanaele in kanaele.json (Standard "haupt", weiterer Kanal "astreamer"). Jeder Kanal hat ein eigenes YouTube- und TikTok-Konto.
Pro Tag und Kanal gilt hoechstens MAX_UPLOADS = 10 Uploads: hoechstens 9 normale Clips, das Ranking ist der 10. Upload. Am Montag kommt das Longform-Video dazu, dann hoechstens 8 normale Clips.
Upload-Pause: Fuer einen Tag ohne jeden Upload (alle Kanaele, YouTube und TikTok, auch Ranking und Longform) steht das Datum (YYYY-MM-DD, Europe/Berlin) in data/upload_pause.txt, ein Datum pro Zeile; # sind Kommentare. An dem Tag wird nichts ausgewaehlt, gerendert oder hochgeladen, kein Slot wird auf den Tag gelegt, und der taegliche Lauf startet keine VOD-Suche und keine Auto-Clips-Laeufe. Einen Branch-Wechsel braucht die Pause nicht.
TikTok-Pause: Fuer Tage ohne TikTok-Upload (YouTube, Ranking und Longform laufen weiter) steht das Datum (YYYY-MM-DD, Europe/Berlin) in data/tiktok_pause.txt, gleiches Format wie data/upload_pause.txt. Der TikTok-Schritt wird dann wie bei TIKTOK_AKTIV=false uebersprungen (tiktok_status "uebersprungen") und nie nachgeholt.
TikTok-Tageslimit: Pro Kanal und Tag (Europe/Berlin) gehen hoechstens TIKTOK_MAX_PRO_TAG (Standard 2) Clips auf TikTok, naemlich die besten des Tages in Rangfolge der Auswahl (Feld "tiktok" im Gruppen-Eintrag). Alle anderen Clips werden fuer TikTok uebersprungen und nie nachgeholt. Die TikTok-Uhrzeiten sind fest (TIKTOK_ZEITEN, Standard "14:07,18:37", Europe/Berlin): der 1. Clip um 14:07, der 2. um 18:37 (Feld "tiktok_zeit"). Solange TIKTOK_MAX_PRO_TAG groesser als 0 ist, geht das Ranking-Short nicht zusaetzlich auf TikTok. Fuer beide Kanaele gilt dasselbe.
Upload-Slots: Feste Upload-Zeiten (Europe/Berlin) fuer die normalen Clips stehen in SLOT_ZEITEN der Workflow-Datei veroeffentlichen.yml: 14:07, 14:41, 15:16, 15:52, 16:09, 17:02, 18:11, 18:37, 19:25, je ein Clip, bester zuerst. Der zehnte Upload des Tages ist das Ranking um 20:03. Ist SLOT_ZEITEN leer, gilt die alte Stunden-Logik.
Grenzen
Nur Text und Ton-Daten, keine Bilder. Rein visuelle Momente werden nicht erkannt.
"Viral" ist eine Einschaetzung nach Mustern, keine Garantie.
Bei Songs im Hintergrund auf Musikrechte hinweisen.
