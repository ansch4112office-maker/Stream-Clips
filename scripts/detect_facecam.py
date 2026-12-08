"""Findet die Facecam, und zwar das GANZE Kamerafenster, nicht nur das Gesicht.

Zwei Modi:
  python scripts/detect_facecam.py facecam.json debug.jpg snip1.mp4 [snip2.mp4 ...]
      Gemerkte Position pro Streamer (Backup). Mehrere kurze Ausschnitte aus dem VOD.
  python scripts/detect_facecam.py --clip trimmed.mp4 facecam.json debug.jpg [backup.json]
      Frisch fuer einen behaltenen Clip (im cut-Job, nach der Gemini-Pruefung). backup.json ist die
      gemerkte Position des Streamers aus dem Facecam-Job.

Ablauf:
  1. YuNet sucht die Gesichter (cv2.FaceDetectorYN, Modell in assets/models; Haar nur als
     Rueckfall, wenn YuNet fehlt oder nichts findet).
  2. Es zaehlen nur Gesichter und Rahmen, deren Mitte in den aeusseren 30 % links oder rechts
     liegt (Variable FACECAM_RAND). Gesichter in der Bildmitte sind meist Spielfiguren.
  3. Gemini sucht den Rahmen des ganzen Kamerafensters. Sparsam: ein Aufruf, nur bei
     unbrauchbarem Ergebnis ein zweiter. Bleibt es unbrauchbar, wird ein grosszuegiger
     16:9-Ausschnitt um das Gesicht genommen. Die Kanten rasten auf feste Linien im Bild ein.
  4. Findet die lokale Erkennung kein Gesicht, wird die gemerkte Position des Streamers geprueft
     und nur uebernommen, wenn an dieser Stelle im aktuellen Clip ein Gesicht ist.

Schreibt facecam.json:
  {"found": true, "box": [x0, y0, x1, y1], "face": [x0, y0, x1, y1],
   "method": "gemini"|"opencv"|"gemerkt", ...}   (Anteile 0 bis 1, face darf fehlen)
  {"found": false, "reason": "..."}

Dieses Skript bricht nie ab: Bei jedem Problem steht found=false in der Datei.

Installieren: pip install numpy "opencv-python-headless<5"
"""
import json
import os
import statistics
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
YUNET_MODEL = os.path.normpath(
    os.path.join(HERE, "..", "assets", "models", "face_detection_yunet_2023mar.onnx")
)

try:
    import cv2
    if not hasattr(cv2, "CascadeClassifier"):
        raise ImportError(f"OpenCV {cv2.__version__} hat keinen CascadeClassifier (Version <5 noetig)")
    CV2_ERROR = None
except ImportError as e:  # dann laeuft nur Gemini
    cv2 = None
    CV2_ERROR = str(e)

# Mitte des Gesichts/Rahmens muss in den aeusseren RAND-Anteilen links oder rechts liegen.
RAND = float(os.environ.get("FACECAM_RAND", "0.3"))
FRAC = (0.1, 0.3, 0.5, 0.7, 0.9)  # Positionen im Video, aus denen Bilder entnommen werden
MIN_AGREE_IOU = 0.5
MIN_SHARE = 0.5  # so viel Anteil der Bilder muss das Gesicht an derselben Stelle zeigen
MIN_HITS = 3
EDGE_SNAP = 0.03  # liegt Geminis Rahmen so nah an einer Bildkante, wird er bis dahin gezogen
LINE_SEARCH = 0.02  # so weit darf eine Kante beim Einrasten wandern
LINE_SHARE = 0.6  # so viel der Kantenlaenge muss eine feste Linie sein
FACE_ZOOM_OUT = 4.2  # Rueckfall: Breite des Ausschnitts in Gesichtsbreiten (groesser = weiter weg)
HEADROOM = 0.25  # Rueckfall: Platz ueber dem Gesicht (Anteil der Ausschnitthoehe)
YUNET_SCORE = 0.55  # ab dieser Sicherheit zaehlt ein YuNet-Gesicht
GEMINI_AUFRUFE = 2  # hoechstens so viele Gemini-Aufrufe pro Clip


def duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def extract_frames(videos):
    tmp = tempfile.mkdtemp()
    frames = []
    for vi, video in enumerate(videos):
        try:
            dur = duration(video)
        except Exception as e:
            print("Video uebersprungen:", video, e)
            continue
        for fi, frac in enumerate(FRAC):
            p = os.path.join(tmp, f"v{vi}_f{fi}.jpg")
            try:
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-ss", f"{dur * frac:.2f}", "-i", video,
                     "-frames:v", "1", "-vf", "scale=1280:-2", "-q:v", "2", p],
                    check=True,
                )
                if os.path.exists(p):
                    frames.append(p)
            except Exception as e:
                print("Bild uebersprungen:", e)
    return frames


def iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def median_box(boxes):
    return [statistics.median(b[i] for b in boxes) for i in range(4)]


def plausible(box):
    w, h = box[2] - box[0], box[3] - box[1]
    return 0.06 <= w <= 0.6 and 0.06 <= h <= 0.7 and 0.5 <= (w / h) * (16 / 9) <= 3


def im_rand(box):
    """Liegt die Mitte in den aeusseren RAND-Anteilen links oder rechts?"""
    cx = (box[0] + box[2]) / 2
    return cx <= RAND or cx >= 1 - RAND


# ---------- Gesicht mit YuNet (Haar nur als Rueckfall) ----------
_CASCADES = []


def cascades():
    if _CASCADES or cv2 is None:
        return _CASCADES
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml"):
        c = cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, name))
        if not c.empty():
            _CASCADES.append(c)
    return _CASCADES


def haar_faces(img):
    cs = cascades()
    if not cs:
        return []
    gray = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    h, w = gray.shape
    found = []
    for c in cs:
        rects = c.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6,
                                   minSize=(int(w * 0.03), int(w * 0.03)))
        for x, y, fw, fh in rects:
            found.append([x / w, y / h, (x + fw) / w, (y + fh) / h])
    return found


def find_faces(img):
    """Gesichter im Bild als normalisierte Boxen plus die benutzte Methode."""
    if cv2 is None:
        return [], None
    h, w = img.shape[:2]
    if os.path.exists(YUNET_MODEL):
        try:
            det = cv2.FaceDetectorYN.create(YUNET_MODEL, "", (w, h), YUNET_SCORE, 0.3, 500)
            det.setInputSize((w, h))
            _, faces = det.detect(img)
        except cv2.error as e:  # z. B. Modell/Version passt nicht: Haar als Rueckfall
            print("YuNet nicht nutzbar:", str(e)[:160])
            faces = None
        boxes = []
        for f in (faces if faces is not None else []):
            x, y, fw, fh = (float(v) for v in f[:4])
            boxes.append([x / w, y / h, (x + fw) / w, (y + fh) / h])
        if boxes:
            return boxes, "yunet"
    return haar_faces(img), "haar"


def detect_face(frames, nur_rand=True):
    """Stabiles Gesicht ueber mehrere Bilder. None, wenn keines gefunden wird."""
    if cv2 is None:
        return None, f"OpenCV nicht nutzbar: {CV2_ERROR}", None
    per_frame, methoden = [], set()
    for p in frames:
        img = cv2.imread(p)
        if img is None:
            continue
        boxes, methode = find_faces(img)
        if methode:
            methoden.add(methode)
        if nur_rand:
            boxes = [b for b in boxes if im_rand(b)]
        per_frame.append(boxes)
    n = len(per_frame)
    if n < MIN_HITS:
        return None, f"nur {n} Bilder", None
    method = ",".join(sorted(methoden)) or None

    # fuer jede gefundene Box zaehlen, in wie vielen Bildern etwas Aehnliches liegt
    best = None
    for boxes in per_frame:
        for b in boxes:
            members = []
            for other in per_frame:
                match = max((o for o in other if iou(b, o) >= MIN_AGREE_IOU),
                            key=lambda o: iou(b, o), default=None)
                if match:
                    members.append(match)
            if best is None or len(members) > len(best):
                best = members
    if not best or len(best) < max(MIN_HITS, MIN_SHARE * n):
        wo = " im Randbereich" if nur_rand else ""
        return None, f"kein stabiles Gesicht{wo} ({len(best or [])} von {n} Bildern)", method
    return {"face": median_box(best), "hits": len(best), "frames": n}, None, method


def gesicht_im_bereich(frames, box):
    """Ist an dieser Stelle (z. B. der gemerkten Position) im aktuellen Clip ein Gesicht?

    Der Bereich wird ausgeschnitten und vergroessert, damit auch kleine Facecams erkannt werden.
    Gibt die Gesichtsbox (normalisiert) zurueck oder None.
    """
    if cv2 is None:
        return None
    treffer = []
    for p in frames:
        img = cv2.imread(p)
        if img is None:
            continue
        h, w = img.shape[:2]
        m = 0.1  # etwas Umfeld, damit das Kinn nicht am Rand klebt
        x0 = int(max(0.0, (box[0] - m) * w))
        x1 = int(min(w, (box[2] + m) * w))
        y0 = int(max(0.0, (box[1] - m) * h))
        y1 = int(min(h, (box[3] + m) * h))
        if x1 - x0 < 20 or y1 - y0 < 20:
            continue
        crop = img[y0:y1, x0:x1]
        faktor = max(1, int(round(480 / max(1, crop.shape[1]))))
        if faktor > 1:
            crop = cv2.resize(crop, None, fx=faktor, fy=faktor, interpolation=cv2.INTER_CUBIC)
        boxes, _ = find_faces(crop)
        ch, cw = crop.shape[:2]
        innen = []
        for b in boxes:
            g = [(x0 + b[0] * cw) / w, (y0 + b[1] * ch) / h,
                 (x0 + b[2] * cw) / w, (y0 + b[3] * ch) / h]
            if box[0] <= (g[0] + g[2]) / 2 <= box[2] and box[1] <= (g[1] + g[3]) / 2 <= box[3]:
                innen.append(g)
        if innen:
            treffer.append(max(innen, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])))
    if len(treffer) < max(1, 0.5 * len(frames)):
        return None
    return median_box(treffer)


def around_face(face):
    """Rueckfall: 16:9-Ausschnitt mit viel Luft. Bei 16:9-Quellen sind Breite und Hoehe als
    Anteil dann gleich gross. An Bildkanten wird verschoben statt abgeschnitten."""
    size = min(0.5, (face[2] - face[0]) * FACE_ZOOM_OUT)
    cx = (face[0] + face[2]) / 2
    x0 = min(max(0.0, cx - size / 2), 1.0 - size)
    y0 = min(max(0.0, face[1] - size * HEADROOM), 1.0 - size)
    return [x0, y0, x0 + size, y0 + size]


def fits_face(box, face):
    """Passt Geminis Rahmen zum Gesicht? Das Gesicht muss drin liegen und darf ihn nicht fuellen."""
    cx, cy = (face[0] + face[2]) / 2, (face[1] + face[3]) / 2
    inside = box[0] <= cx <= box[2] and box[1] <= cy <= box[3]
    return inside and (box[2] - box[0]) >= 1.8 * (face[2] - face[0])


# ---------- Kamerafenster mit Gemini ----------
PROMPT = """Das sind {n} Bilder aus demselben Twitch-Stream.
Finde die Facecam: das Live-Kamerabild des Streamers (eine Person vor der Kamera), das ins
Spielbild eingeblendet ist. Sie sitzt meistens in einer Ecke, oft mit Rahmen. Sie steht links oder
rechts am Bildrand, nie in der Bildmitte.

Gib das KOMPLETTE rechteckige Kamerafenster zurueck, von Aussenkante zu Aussenkante, also mit
Hintergrund, Schultern und allem, was die Kamera zeigt. NICHT nur Kopf oder Gesicht. Nimm aber
nichts vom Spiel oder von anderen Einblendungen mit. Koordinaten normiert auf 0 bis 1000
(0,0 = oben links, 1000,1000 = unten rechts).

Setze found auf false, wenn keine eingeblendete Facecam zu sehen ist (zum Beispiel nur Spiel,
oder die Kamera fuellt das ganze Bild). Eine Person, die im Spiel selbst vorkommt (Spielfigur,
Video im Spiel), ist keine Facecam.
"""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "found": {"type": "BOOLEAN"},
        "xmin": {"type": "INTEGER"},
        "ymin": {"type": "INTEGER"},
        "xmax": {"type": "INTEGER"},
        "ymax": {"type": "INTEGER"},
    },
    "required": ["found"],
}


def parse_gemini_box(answer):
    if not isinstance(answer, dict) or not answer.get("found"):
        return None
    try:
        x0, y0, x1, y1 = (int(answer[k]) for k in ("xmin", "ymin", "xmax", "ymax"))
    except (KeyError, TypeError, ValueError):
        return None
    box = [x0 / 1000, y0 / 1000, x1 / 1000, y1 / 1000]
    return box if plausible(box) else None


def gemini_rahmen(frames, face):
    """Ein Gemini-Aufruf, bei unbrauchbarem Ergebnis ein zweiter. Gibt (box, grund, aufrufe)."""
    if not os.environ.get("GEMINI_API_KEY"):
        return None, "kein GEMINI_API_KEY", 0
    from gemini import ask, image_part

    gruppen = [frames[:6], frames[1::2][:6]]
    key = os.environ["GEMINI_API_KEY"]
    grund, aufrufe = "kein Aufruf", 0
    for sub in gruppen[:GEMINI_AUFRUFE]:
        if not sub:
            continue
        aufrufe += 1
        try:
            answer = ask([{"text": PROMPT.format(n=len(sub))}] + [image_part(p) for p in sub],
                         SCHEMA, temperature=0.1, attempts=1)
        except (Exception, SystemExit) as e:
            grund = "Gemini-Aufruf fehlgeschlagen: " + str(e)[:200].replace(key, "***")
            print(grund)
            return None, grund, aufrufe
        box = parse_gemini_box(answer)
        print("Gemini-Antwort:", str(answer)[:300])
        if box and face and not fits_face(box, face):
            print("Verworfen, passt nicht zum Gesicht (zu eng oder falsche Stelle):", box)
            box = None
        if box and not im_rand(box):
            print(f"Verworfen, Mitte nicht in den aeusseren {RAND * 100:.0f} %: {box}")
            box = None
        if box:
            return box, None, aufrufe
        grund = "Gemini: kein brauchbarer Rahmen"
    return None, grund, aufrufe


def snap_to_lines(frames, box):
    """Zieht jede Seite auf eine Linie, die in fast allen Bildern an derselben Stelle liegt
    (= Rand des Kamerafensters). Ohne klare Linie bleibt die Seite, wie sie ist."""
    if cv2 is None:
        return box
    import numpy as np

    sums, count, shape = [None, None], 0, None
    for p in frames:
        img = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
        if img is None or (shape and img.shape != shape):
            continue
        shape = img.shape
        for axis, (dx, dy) in enumerate(((1, 0), (0, 1))):
            mask = (np.abs(cv2.Sobel(img, cv2.CV_32F, dx, dy)) > 60).astype(np.float32)
            sums[axis] = mask if sums[axis] is None else sums[axis] + mask
        count += 1
    if count < MIN_HITS:
        return box
    h, w = shape
    stable_x, stable_y = (s / count >= 0.7 for s in sums)

    result = list(box)
    for i in range(4):
        vertical = i % 2 == 0  # linke und rechte Seite
        size = w if vertical else h
        if box[i] < EDGE_SNAP:
            result[i] = 0.0
            continue
        if box[i] > 1 - EDGE_SNAP:
            result[i] = 1.0
            continue
        center, reach = int(box[i] * size), int(LINE_SEARCH * size)
        if vertical:
            span = stable_x[int(box[1] * h):int(box[3] * h), :]
            scores = span.mean(axis=0)
        else:
            span = stable_y[:, int(box[0] * w):int(box[2] * w)]
            scores = span.mean(axis=1)
        lo, hi = max(0, center - reach), min(size, center + reach + 1)
        best = lo + int(np.argmax(scores[lo:hi]))
        if scores[best] >= LINE_SHARE:
            # 2 Pixel nach innen, damit der Rand selbst nicht im Bild ist
            result[i] = (best + (2 if i < 2 else -1)) / size
    return result


def draw_debug(frame, box, debug_path):
    try:
        img = cv2.imread(frame)
        h, w = img.shape[:2]
        cv2.rectangle(img, (int(box[0] * w), int(box[1] * h)), (int(box[2] * w), int(box[3] * h)),
                      (0, 0, 255), 4)
        cv2.imwrite(debug_path, img)
    except Exception as e:
        print("Kontrollbild nicht erstellt:", e)


def detect(videos, debug_path, backup=None):
    frames = extract_frames(videos)
    if not frames:
        return {"found": False, "reason": "keine Bilder aus den Ausschnitten"}

    face_res, why_face, methode = detect_face(frames, nur_rand=True)
    face = face_res["face"] if face_res else None
    print("Gesicht:", face if face else why_face)

    if not face:
        # Gemerkte Position nur als Backup: und nur, wenn dort im aktuellen Clip ein Gesicht ist
        if backup and backup.get("found") and backup.get("box"):
            if not im_rand(backup["box"]):
                return {"found": False,
                        "reason": f"gemerkte Position liegt nicht im Randbereich: {why_face}"}
            gemerkt = gesicht_im_bereich(frames, backup["box"])
            if gemerkt:
                draw_debug(frames[0], backup["box"], debug_path)
                return {"found": True, "box": backup["box"], "face": gemerkt,
                        "method": "gemerkt", "zone": RAND,
                        "reason": "gemerkte Position, dort ist im Clip ein Gesicht"}
        return {"found": False, "reason": f"Gesicht: {why_face} | keine gemerkte Position brauchbar"}

    box, why, aufrufe = gemini_rahmen(frames, face)
    print(f"Gemini-Aufrufe: {aufrufe}")
    if box:
        res = {"box": snap_to_lines(frames, box), "hits": face_res["hits"],
               "frames": face_res["frames"]}
        method = "gemini"
    else:
        print("Kein brauchbarer Rahmen von Gemini:", why, "-> weiter Ausschnitt um das Gesicht")
        method = "opencv"
        res = {"box": around_face(face), "hits": face_res["hits"], "frames": face_res["frames"]}

    draw_debug(frames[0], res["box"], debug_path)
    return {"found": True, "box": res["box"], "face": face, "method": method,
            "erkennung": methode, "gemini_aufrufe": aufrufe, "zone": RAND,
            "hits": res["hits"], "frames": res["frames"]}


def lese_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def main():
    args = sys.argv[1:]
    try:
        if args and args[0] == "--clip":
            if len(args) < 4:
                print(__doc__)
                return 2
            video, out_path, debug_path = args[1:4]
            backup = lese_json(args[4]) if len(args) > 4 and args[4] else None
            result = detect([video], debug_path, backup=backup)
        else:
            if len(args) < 3:
                print(__doc__)
                return 2
            out_path, debug_path = args[0], args[1]
            result = detect(args[2:], debug_path)
    except (Exception, SystemExit) as e:
        reason = f"Erkennung fehlgeschlagen: {e}"
        key = os.environ.get("GEMINI_API_KEY")
        if key:
            reason = reason.replace(key, "***")
        result = {"found": False, "reason": reason[:300]}

    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("Facecam:", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
