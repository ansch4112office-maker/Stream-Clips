"""Schreibt den Stand nach dem Veroeffentlichen fort und fasst den Lauf zusammen.

Aufruf: python scripts/abschluss.py  (TESTLAUF=true fuer den Testlauf)

Aufgaben (Job "abschluss", laeuft mit if: always()):
  - data/uploads.jsonl aus den Dateien in data/uploads/ ergaenzen: nur der Job abschluss schreibt
    dort hinein. Jede video_id steht hoechstens einmal, Zeilen die bei einem frueheren Abbruch
    gefehlt haben werden nachgetragen.
  - Laeufe, deren gewaehlte Clips alle fertig (oder endgueltig abgelehnt) sind, als erledigt
    eintragen: VOD in data/processed_vods.txt, pending-Datei und Auswahl loeschen.
    Clips mit unklarem Status blockieren den Lauf nicht, werden aber gemeldet.
  - Verfallene Laeufe endgueltig schliessen: Laeufe, die aelter als stand.VERFALL_TAGE Berliner
    Kalendertage sind (heute und gestern zaehlen) oder kein Datum haben, werden nicht mehr
    veroeffentlicht. VOD in data/processed_vods.txt, pending-Datei loeschen, Auswahl nach
    data/verworfen/ verschieben, Eintrag in data/versuche.json entfernen.
  - Zusammenfassung: hochgeladen mit Links, ohne Untertitel, Intro (angefordert, gebaut, Quote,
    Verteilung loop/klassisch/kein, Fehlergruende), noch pending, fehlgeschlagen, unklar.

Im Testlauf wird nur zusammengefasst, nichts am Stand geaendert.
"""
import glob
import os
import sys

import stand


def gruppen_ergebnisse():
    out = []
    for path in glob.glob(os.path.join(stand.GRUPPEN_DIR, "*.json")):
        g = stand.read_json(path, None)
        if isinstance(g, dict):
            out.append(g)
    # spaetere Versuche (attempt) ueberschreiben fruehere Eintraege
    out.sort(key=lambda g: (
        str(g.get("workflow_run", "")),
        stand.versuch_nummer(g),
        str(g.get("gruppe", "")),
    ))
    return out


def status_map(gruppen):
    m = {}
    for g in gruppen:
        for c in g.get("clips") or []:
            if isinstance(c, dict) and c.get("run_id") and c.get("clip"):
                m[(str(c["run_id"]), str(c["clip"]))] = c
    return m


def sammle_zeilen(gruppen):
    """Alle fertigen Upload-Zeilen: aus data/uploads/ und - als Absicherung, falls der Push der
    fertig-Datei scheiterte - aus dem Zeilen-Abbild im Gruppen-Ergebnis."""
    zeilen = []
    for d in stand.upload_files():
        if d.get("status") == stand.STATUS_FERTIG and d.get("video_id"):
            zeilen.append(stand.row_of(d))
    for g in gruppen:
        for c in g.get("clips") or []:
            if c.get("status") == stand.STATUS_HOCHGELADEN and isinstance(c.get("zeile"), dict):
                z = c["zeile"]
                if z.get("video_id"):
                    zeilen.append({name: z.get(name) for name in stand.ROW_FIELDS})
    return zeilen


def merge_uploads_jsonl(zeilen):
    """Traegt fehlende Zeilen nach und entfernt doppelte video_ids. Gibt (neu, entfernt) zurueck.

    Steht eine video_id schon in uploads.jsonl, bleibt die vorhandene Zeile der Kern. Fehlende
    oder leere Felder werden aus der neuen Zeile ergaenzt (z. B. Intro-Felder, die bei einem
    frueheren Zusammenfuehren verloren gingen). Vorhandene Werte werden nie ueberschrieben, und
    leere Werte (None) aus alten Zeilen werden nicht eingetragen: alte Zeilen bleiben ohne
    Intro-Angabe ("unbekannt (alt)").
    """
    vorhanden = stand.jsonl_rows()
    gesehen, neu = {}, []
    for row in vorhanden:
        vid = row.get("video_id")
        if vid and vid in gesehen:
            continue
        if vid:
            gesehen[vid] = row
        neu.append(row)
    entfernt = len(vorhanden) - len(neu)
    dazu = ergaenzt = 0
    for row in zeilen:
        if not isinstance(row, dict):
            continue
        vid = row.get("video_id")
        if not vid:
            continue
        alt = gesehen.get(vid)
        if alt is None:
            gesehen[vid] = row
            neu.append(row)
            dazu += 1
            continue
        for name in stand.ROW_FIELDS:
            if name == "video_id":
                continue
            wert = row.get(name)
            if wert is not None and alt.get(name) is None:
                alt[name] = wert
                ergaenzt += 1
    if dazu or entfernt or ergaenzt:
        stand.write_jsonl(neu)
    return dazu, entfernt


INTRO_MODI = ("loop", "klassisch", "kein")


def intro_zeilen(eigene, uploads):
    """Upload-Zeilen der hochgeladenen Clips dieses Laufs fuer die Intro-Auswertung.

    Bevorzugt die Zeile aus dem Gruppen-Ergebnis; fehlende Werte kommen aus der Upload-Datei.
    """
    zeilen = []
    for g in eigene:
        for c in g.get("clips") or []:
            if not isinstance(c, dict) or c.get("status") != stand.STATUS_HOCHGELADEN:
                continue
            z = c.get("zeile") if isinstance(c.get("zeile"), dict) else {}
            d = uploads.get((str(c.get("run_id")), str(c.get("clip"))))
            u = stand.row_of(d) if isinstance(d, dict) else {}
            row = dict(u)
            for k, v in z.items():
                if row.get(k) is None:
                    row[k] = v
            zeilen.append(row)
    return zeilen


def intro_uebersicht(zeilen):
    """Zaehlt Intro-Anforderungen, Erfolge, Modi und Fehlergruende.

    Alte Zeilen ohne Intro-Angaben zaehlen als "alt" und werden nicht geraten.
    """
    out = {
        "gesamt": 0,
        "angefordert": 0,
        "gebaut": 0,
        "quote": None,
        "modi": {m: 0 for m in INTRO_MODI},
        "fehler": {},
        "alt": 0,
    }
    for row in zeilen:
        if not isinstance(row, dict):
            continue
        out["gesamt"] += 1
        angef = row.get("intro_angefordert")
        gebaut = row.get("intro_gebaut")
        modus = row.get("intro_modus")
        hat_daten = (isinstance(angef, bool) or isinstance(gebaut, bool)
                     or modus in out["modi"])
        if not hat_daten:
            out["alt"] += 1
            continue
        if angef is True:
            out["angefordert"] += 1
        if gebaut is True:
            out["gebaut"] += 1
        if modus in out["modi"]:
            out["modi"][modus] += 1
        grund = str(row.get("intro_fehler") or "").strip()
        if grund:
            out["fehler"][grund] = out["fehler"].get(grund, 0) + 1
    if out["angefordert"]:
        out["quote"] = round(100.0 * out["gebaut"] / out["angefordert"], 1)
    return out


def intro_block(zeilen):
    """Markdown-Zeilen fuer den Block "Intro" der Lauf-Zusammenfassung."""
    u = intro_uebersicht(zeilen)
    out = ["", "### Intro"]
    if not u["angefordert"] and not u["gebaut"] and not any(u["modi"].values()):
        if u["alt"]:
            out.append(f"Keine Intro-Angaben ({u['alt']} alte Zeile(n), unbekannt (alt)).")
        else:
            out.append("Keine Clips mit Intro-Angaben.")
        return out
    quote = f"{u['quote']:.1f} %" if u["quote"] is not None else "-"
    out.append(f"- Angefordert: {u['angefordert']}")
    out.append(f"- Gebaut: {u['gebaut']} (Quote {quote})")
    out.append("- Verteilung: " + ", ".join(f"{m} {u['modi'][m]}" for m in INTRO_MODI))
    if u["fehler"]:
        out.append("- Fehlergruende:")
        for grund, anzahl in sorted(u["fehler"].items(), key=lambda kv: (-kv[1], kv[0])):
            out.append(f"  - {anzahl}x {grund}")
    else:
        out.append("- Fehlergruende: keine")
    if u["alt"]:
        out.append(f"- Unbekannt (alt): {u['alt']}")
    return out


def main():
    testlauf = stand.testlauf()
    gruppen = gruppen_ergebnisse()
    gruppen_by = status_map(gruppen)
    uploads = {}
    for d in stand.upload_files():
        if d.get("run_id") and d.get("clip"):
            uploads[(str(d["run_id"]), str(d["clip"]))] = d

    aenderungen = []
    versuche = stand.load_versuche()
    versuche_geaendert = False

    # 1. uploads.jsonl nachziehen (nur ausserhalb des Testlaufs).
    dazu = entfernt = 0
    if not testlauf:
        dazu, entfernt = merge_uploads_jsonl(sammle_zeilen(gruppen))
        if dazu or entfernt:
            aenderungen.append(stand.UPLOADS_JSONL)

    # 2. Laeufe abschliessen; zuerst die Verfallsregel.
    erledigt, offen, unklar, verfallen = [], [], [], []
    grenze = stand.verfallsgrenze()
    for p in stand.load_pending():
        rid = str(p.get("run_id"))
        name = f"{p.get('streamer') or '?'} (VOD {p.get('vod_id') or '?'}, Lauf {rid})"
        auswahl_datei = os.path.join(stand.AUSWAHL_DIR, f"{rid}.json")
        sel = stand.read_json(auswahl_datei, None)
        datum = stand.lauf_datum(rid)
        if datum is None or datum < grenze:
            anzahl = len(sel.get("clips") or []) if isinstance(sel, dict) else 0
            grund = f"Lauf vom {datum}" if datum else "ohne Datum"
            if testlauf:
                verfallen.append(f"{name}: {grund}, {anzahl} Clip(s) - Testlauf, nichts geaendert")
                continue
            vod_id = str(p.get("vod_id") or "")
            if vod_id:
                stand.add_processed(vod_id)
                versuche.pop(vod_id, None)
                versuche_geaendert = True
            if os.path.exists(p["_path"]):
                os.remove(p["_path"])
            aenderungen += [stand.PROCESSED, p["_path"]]
            if os.path.exists(auswahl_datei):
                os.makedirs(stand.VERWORFEN_DIR, exist_ok=True)
                ziel = os.path.join(stand.VERWORFEN_DIR, f"{rid}.json")
                os.replace(auswahl_datei, ziel)
                aenderungen.append(ziel)
            verfallen.append(f"{name}: {grund}, {anzahl} Clip(s) verworfen")
            print(f"verfallen: {name} ({grund}), {anzahl} Clip(s) verworfen")
            continue
        if not isinstance(sel, dict):
            offen.append((name, "noch nicht ausgewaehlt"))
            continue
        clips = [str(x) for x in (sel.get("clips") or [])]
        blockierend, offene_unklare = [], []
        for clip in clips:
            zustand = stand.clip_zustand(uploads.get((rid, clip)), gruppen_by.get((rid, clip)))
            if zustand == stand.ERLEDIGT:
                continue
            if zustand == stand.STATUS_UNKLAR:
                offene_unklare.append(clip)
                continue
            blockierend.append(clip)
        if blockierend:
            offen.append((name, "offene Clips: " + ", ".join(blockierend)))
            unklar.extend(f"{name}: {c}" for c in offene_unklare)
            continue
        unklar.extend(f"{name}: {c}" for c in offene_unklare)
        if testlauf:
            erledigt.append(name)
            continue
        vod_id = str(p.get("vod_id") or "")
        if vod_id:
            stand.add_processed(vod_id)
            versuche.pop(vod_id, None)
            versuche_geaendert = True
        if os.path.exists(p["_path"]):
            os.remove(p["_path"])
        if os.path.exists(auswahl_datei):
            os.remove(auswahl_datei)
        aenderungen += [stand.PROCESSED, p["_path"], auswahl_datei]
        erledigt.append(name)

    if aenderungen and not testlauf:
        if versuche_geaendert:
            stand.save_versuche(versuche)
            aenderungen.append(stand.VERSUCHE)
        if not stand.commit_push(aenderungen, "Stand nach dem Veroeffentlichen aktualisiert"):
            print("WARNUNG: Stand konnte nicht gepusht werden.")

    # 3. Zusammenfassung, nur was in diesem Workflow-Lauf passiert ist.
    lauf_id = os.environ.get("GITHUB_RUN_ID", "")
    eigene = [g for g in gruppen if not lauf_id or str(g.get("workflow_run", "")) == str(lauf_id)]
    hochgeladen = []
    fehlgeschlagen = []
    for g in eigene:
        for c in g.get("clips") or []:
            if c.get("status") == stand.STATUS_HOCHGELADEN and c.get("video_id"):
                hochgeladen.append(c)
            elif c.get("status") in (stand.STATUS_FEHLER, stand.STATUS_ABGELEHNT):
                fehlgeschlagen.append(c)

    summ = ["## Veroeffentlichen", ""]
    if testlauf:
        summ.append("**Testlauf**: gesammelt, ausgewaehlt und gerendert, aber nichts hochgeladen "
                    "und nichts am Stand geaendert.")
        summ.append("")
    if hochgeladen:
        summ.append(f"### Hochgeladen ({len(hochgeladen)})")
        for c in hochgeladen:
            zusatz = "" if c.get("untertitel") else " - **ohne Untertitel**"
            summ.append(f"- [{c.get('titel')}](https://youtu.be/{c.get('video_id')}) "
                        f"({c.get('streamer')}){zusatz}")
    else:
        summ.append("### Hochgeladen")
        summ.append("")
        summ.append("Nichts.")
    ohne = [c for c in hochgeladen if not c.get("untertitel")]
    if ohne:
        summ.append("")
        summ.append(f"### Ohne Untertitel ({len(ohne)})")
        summ.extend(f"- {c.get('streamer')}: \"{c.get('titel')}\" (Endfassung fehlgeschlagen)" for c in ohne)
    tiktok_clips = [c for c in hochgeladen if "tiktok_status" in c]
    if tiktok_clips:
        tiktok_fertig = [c for c in tiktok_clips if c.get("tiktok_status") == "fertig"]
        tiktok_fehler = [c for c in tiktok_clips
                         if c.get("tiktok_status") not in ("fertig", "uebersprungen")]
        summ.append("")
        summ.append(f"### TikTok ({len(tiktok_fertig)} gepostet, {len(tiktok_fehler)} Fehler)")
        for c in tiktok_fehler:
            summ.append(f"- {c.get('tiktok_status')}: {c.get('streamer')} \"{c.get('titel')}\"")
    if eigene:
        summ.extend(intro_block(intro_zeilen(eigene, uploads)))
    if fehlgeschlagen:
        summ.append("")
        summ.append(f"### Fehlgeschlagen ({len(fehlgeschlagen)})")
        for c in fehlgeschlagen:
            summ.append(f"- {c.get('status')}: {c.get('streamer')} \"{c.get('titel')}\" - {stand.kurz(c.get('grund'), 200)}")
    if unklar:
        summ.append("")
        summ.append(f"### Unklar, ob der Upload ankam ({len(unklar)})")
        summ.append("Diese Clips werden nie automatisch erneut hochgeladen. Bitte auf YouTube pruefen:")
        summ.extend(f"- {x}" for x in unklar)
    if verfallen:
        summ.append("")
        summ.append(f"### Verfallen ({len(verfallen)})")
        summ.append(f"Aelter als {stand.VERFALL_TAGE} Kalendertage: endgueltig geschlossen, "
                    "diese Clips werden nicht mehr veroeffentlicht (Auswahl in `"
                    f"{stand.VERWORFEN_DIR}/`).")
        summ.extend(f"- {x}" for x in verfallen)
    summ.append("")
    summ.append(f"### Noch pending ({len(offen)})")
    if offen:
        summ.extend(f"- {name}: {grund}" for name, grund in offen)
    else:
        summ.append("Keine.")
    if erledigt:
        summ.append("")
        summ.append(f"### Erledigt ({len(erledigt)})")
        summ.extend(f"- {x}" for x in erledigt)
    if dazu or entfernt:
        summ.append("")
        summ.append(f"`data/uploads.jsonl`: {dazu} Zeile(n) nachgetragen, {entfernt} doppelte entfernt.")
    if not eigene and not offen and not hochgeladen and not verfallen:
        summ.append("")
        summ.append("Nichts Neues.")
    stand.summary("\n".join(summ))
    print("\n".join(summ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
