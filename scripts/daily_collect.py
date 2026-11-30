"""Prueft die vorgemerkten Clip-Laeufe ohne Warten, laedt fertige Clips und pflegt den Stand.

Aufruf: python scripts/daily_collect.py  (TESTLAUF=true fuer den Testlauf)

Liest data/pending/<run_id>.json und fragt fuer jeden Lauf Status und Artefakte ab:
  - laeuft oder wartet noch             -> bleibt pending
  - fertig, Artefakt "fertige-clips"    -> Clips nach clips/<run_id>/ laden, VOD wird verarbeitet
  - erfolgreich ohne Artefakt           -> es gab keine guten Clips, VOD gilt als erledigt
  - fehlgeschlagen/abgebrochen ohne     -> melden, pending entfernen, VOD offen lassen, damit
    Artefakt                              Workflow 1 es erneut versuchen kann (hoechstens 2 Versuche)
  - Download- oder API-Fehler           -> bleibt pending; ein Fehler heisst nicht "keine Clips"
  - Artefakt abgelaufen (7 Tage)        -> melden, pending entfernen; VOD bleibt offen

Schreibt collect.json mit den brauchbaren Laeufen fuer die Auswahl. Im Testlauf wird nur gelesen
und heruntergeladen, der Stand bleibt unveraendert.
"""
import os
import sys

import stand

ARTIFACT = "fertige-clips"


def log(zeilen, art, label, text):
    zeilen.append((art, label, text))
    print(f"[{art}] {label}: {text}")


def download(run_id, ziel):
    os.makedirs(ziel, exist_ok=True)
    r = stand.gh(["run", "download", str(run_id), "-n", ARTIFACT, "-D", ziel], timeout=1200)
    return r.returncode == 0, stand.kurz(r.stderr or r.stdout)


def auswahl_loeschen(p, aenderungen):
    """Die Auswahl des Laufs mit entfernen, damit kein toter Stand im Repo bleibt."""
    path = os.path.join(stand.AUSWAHL_DIR, f"{p.get('run_id')}.json")
    if os.path.exists(path):
        os.remove(path)
        aenderungen.append(path)


def erledigt(p, versuche, aenderungen, zeilen, grund):
    """VOD ist fertig (Clips verarbeitet oder keine guten Clips): processed + pending weg."""
    vod_id = str(p.get("vod_id") or "")
    if vod_id:
        stand.add_processed(vod_id)
        versuche.pop(vod_id, None)
    if os.path.exists(p["_path"]):
        os.remove(p["_path"])
    auswahl_loeschen(p, aenderungen)
    aenderungen += [stand.PROCESSED, p["_path"], stand.VERSUCHE]
    log(zeilen, "erledigt", label(p), grund)


def lauf_entfernen(p, aenderungen, zeilen, grund):
    """Artefakt ist weg (7 Tage): melden und den Lauf entfernen. Das VOD gilt nicht als erledigt,
    damit Workflow 1 es erneut versuchen kann."""
    if os.path.exists(p["_path"]):
        os.remove(p["_path"])
    auswahl_loeschen(p, aenderungen)
    aenderungen.append(p["_path"])
    log(zeilen, "abgelaufen", label(p), f"{grund} - Lauf entfernt, VOD bleibt offen")


def versuch_zaehlen(p, versuche, aenderungen, zeilen, grund):
    """Lauf ist ohne Artefakt gescheitert. Nach zwei Versuchen gilt das VOD als erledigt."""
    vod_id = str(p.get("vod_id") or "")
    versuch = int(p.get("versuch") or 1)
    if vod_id:
        versuche[vod_id] = max(int(versuche.get(vod_id, 0) or 0), versuch)
    if os.path.exists(p["_path"]):
        os.remove(p["_path"])
    auswahl_loeschen(p, aenderungen)
    aenderungen += [p["_path"], stand.VERSUCHE]
    if versuch >= 2:
        if vod_id:
            stand.add_processed(vod_id)
            versuche.pop(vod_id, None)
        aenderungen.append(stand.PROCESSED)
        log(zeilen, "aufgegeben", label(p), f"{grund} - nach {versuch} Versuchen als erledigt markiert")
    else:
        log(zeilen, "fehlgeschlagen", label(p), f"{grund} - wird erneut versucht (Versuch {versuch} von 2)")


def label(p):
    return f"{p.get('streamer') or '?'} (VOD {p.get('vod_id') or '?'}, Lauf {p.get('run_id')})"


def main():
    testlauf = stand.testlauf()
    pending = stand.load_pending()
    versuche = stand.load_versuche()
    aenderungen = []
    zeilen = []
    brauchbar = []

    if testlauf:
        print("Testlauf: Stand wird nicht veraendert.")

    for p in pending:
        rid = str(p.get("run_id"))
        st = stand.run_state(rid)
        if st is None:
            log(zeilen, "abfrage", label(p), "Status nicht abfragbar, bleibt pending")
            continue
        status = (st.get("status") or "").lower()
        conclusion = (st.get("conclusion") or "").lower()
        if status != "completed":
            log(zeilen, "laeuft", label(p), f"noch nicht fertig ({status or 'unbekannt'}), bleibt pending")
            continue

        arts = stand.artifacts_of(rid)
        if arts is None:
            log(zeilen, "abfrage", label(p), "Artefakte nicht abfragbar, bleibt pending")
            continue

        if ARTIFACT in arts:
            if arts[ARTIFACT]:
                if testlauf:
                    log(zeilen, "abgelaufen", label(p), "Artefakt abgelaufen (7 Tage), im Testlauf bleibt alles stehen")
                else:
                    lauf_entfernen(p, aenderungen, zeilen, "Artefakt abgelaufen (7 Tage)")
                continue
            ziel = os.path.join("clips", rid)
            ok, msg = download(rid, ziel)
            if not ok:
                log(zeilen, "download", label(p), f"Download fehlgeschlagen, bleibt pending: {msg}")
                continue
            brauchbar.append({
                "run_id": p.get("run_id"),
                "streamer": p.get("streamer") or "",
                "vod_id": str(p.get("vod_id") or ""),
                "vod_url": p.get("vod_url") or "",
            })
            log(zeilen, "clips", label(p), f"Clips geladen nach {ziel}")
            continue

        # Kein Artefakt.
        if conclusion == "success":
            if testlauf:
                log(zeilen, "ohne-clips", label(p), "erfolgreich ohne Clips, im Testlauf bleibt alles stehen")
            else:
                erledigt(p, versuche, aenderungen, zeilen, "erfolgreich, aber keine guten Clips")
        else:
            if testlauf:
                log(zeilen, "gescheitert", label(p), f"{conclusion or 'ohne Ergebnis'} ohne Artefakt, im Testlauf bleibt alles stehen")
            else:
                versuch_zaehlen(p, versuche, aenderungen, zeilen, f"{conclusion or 'ohne Ergebnis'} ohne Artefakt")

    stand.write_json("collect.json", {"laeufe": brauchbar, "testlauf": testlauf})

    if aenderungen and not testlauf:
        stand.save_versuche(versuche)
        if not stand.commit_push(aenderungen, "Stand der Clip-Laeufe aktualisiert"):
            print("WARNUNG: Stand konnte nicht gepusht werden.")

    summ = ["## Clip-Laeufe pruefen", ""]
    if not pending:
        summ.append("Keine vorgemerkten Laeufe.")
    else:
        summ.append(f"- Vorgemerkt: {len(pending)}")
        summ.append(f"- Brauchbar (Clips geladen): {len(brauchbar)}")
        gruppen = {}
        for art, lab, text in zeilen:
            gruppen.setdefault(art, []).append(f"- **{lab}**: {text}")
        for art in ("laeuft", "clips", "ohne-clips", "erledigt", "fehlgeschlagen", "aufgegeben", "abgelaufen", "download", "abfrage", "gescheitert"):
            if art in gruppen:
                summ.append("")
                summ.append(f"### {art}")
                summ.extend(gruppen[art])
    if testlauf:
        summ.append("")
        summ.append("Testlauf: der Stand wurde nicht veraendert.")
    stand.summary("\n".join(summ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
