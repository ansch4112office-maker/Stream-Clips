"""Transkribiert die Audiospur (mit Wortzeiten fuer Untertitel) und findet Lautstaerke-Spitzen.

Aufruf: python scripts/analyze.py audio.wav ausgabe.json

Die Audiodatei wird in Stuecken (Standard: 15 Minuten) verarbeitet statt in einem Rutsch:
- Der Speicherbedarf bleibt klein, egal wie lang das VOD ist.
- Das Log zeigt nach jedem Stueck den Fortschritt und den Speicherverbrauch. Bricht der Lauf ab,
  sieht man sofort, wo es passiert ist.

Die Ausgabe enthaelt "transcript" (Segmente), "words" (jedes Wort mit Start und Ende in Sekunden)
und "loud_moments".

Laute Momente: Jedes 5-Sekunden-Fenster wird mit dem Median der Fenster aus den
LOUD_BASE_MIN Minuten davor verglichen (nicht mit dem Median der ganzen Datei). Dadurch fallen
auch laute Phasen in einem sonst lauten Stream auf. Am Dateianfang, solange es noch keinen
Vorlauf gibt, gilt der Median der ersten LOUD_BASE_MIN Minuten (bei kuerzeren Dateien der ganzen
Datei). Die Baseline ist nie kleiner als die Haelfte des Medians der ganzen Datei und laeuft
ueber die 15-Minuten-Stuecke hinweg durch.

Einstellungen ueber Umgebungsvariablen (alle optional):
  WHISPER_MODEL    Modellgroesse, Standard "tiny"
  CHUNK_SEC        Laenge eines Stuecks in Sekunden, Standard 900 (wird auf ein Vielfaches von 5 gerundet)
  WHISPER_THREADS  Rechenkerne fuer Whisper, Standard: alle Kerne minus einer (mindestens 1),
                   damit der GitHub-Runner selbst genug Luft hat
  LOUD_BASE_MIN    Vorlauf fuer die Lautstaerke-Baseline in Minuten, Standard 10
"""
import json
import os
import resource
import sys
import time
import wave

import numpy as np
from faster_whisper import WhisperModel

audio_path, out_path = sys.argv[1], sys.argv[2]

MODEL = os.environ.get("WHISPER_MODEL", "tiny")
WIN_SEC = 5  # Fensterbreite fuer die Lautstaerke
CHUNK_SEC = max(WIN_SEC, int(os.environ.get("CHUNK_SEC", "900")) // WIN_SEC * WIN_SEC)
THREADS = int(os.environ.get("WHISPER_THREADS") or max(1, (os.cpu_count() or 2) - 1))
LOUD_FACTOR = 1.6  # ab dem Wievielfachen der Baseline ein Fenster als laut gilt
MAX_LOUD = 150  # so viele laute Fenster werden hoechstens gespeichert
LOUD_BASE_MIN = float(os.environ.get("LOUD_BASE_MIN", "10"))  # Vorlauf der Baseline in Minuten
BASE_FLOOR = 0.5  # die Baseline sinkt nie unter diesen Anteil des Medians der ganzen Datei


def log(*args):
    print(*args, flush=True)


def peak_ram_mb():
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024  # Linux liefert KB


t0 = time.time()

w = wave.open(audio_path, "rb")
rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
if rate != 16000 or channels != 1 or width != 2:
    raise SystemExit(
        f"Audio muss 16 kHz, mono, 16 Bit sein, ist aber {rate} Hz, {channels} Kanal, {width * 8} Bit"
    )
total = w.getnframes()
if total == 0:
    raise SystemExit("Die Audiodatei ist leer.")

chunk_frames = CHUNK_SEC * rate
n_chunks = total // chunk_frames + (1 if total % chunk_frames else 0)
log(
    f"Audio: {total / rate / 60:.1f} Minuten, {n_chunks} Stuecke a {CHUNK_SEC // 60} Minuten, "
    f"Modell '{MODEL}', {THREADS} Threads, {os.cpu_count()} Kerne"
)

model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=THREADS)

transcript = []  # Segmente mit Zeitstempeln
words = []  # einzelne Woerter mit Zeitstempeln (fuer Untertitel und genaues Schneiden)
rms = []  # Lautstaerke pro 5-Sekunden-Fenster ueber die ganze Datei
language = os.environ.get("WHISPER_LANG") or None  # wird beim ersten sicheren Treffer festgelegt und danach beibehalten

win = rate * WIN_SEC
for idx in range(n_chunks):
    pcm = np.frombuffer(w.readframes(chunk_frames), dtype=np.int16)
    if pcm.size == 0:
        break
    base = idx * CHUNK_SEC  # Startzeit dieses Stuecks in Sekunden

    # 1) Lautstaerke (nur volle Fenster, ein angefangenes Fenster am Ende faellt weg)
    for i in range(0, pcm.size - win + 1, win):
        part = pcm[i : i + win].astype(np.float32)
        rms.append(float(np.sqrt(np.mean(part**2))))

    # 2) Transkript dieses Stuecks, mit Wortzeiten.
    # condition_on_previous_text=False verhindert, dass sich Whisper in Wiederholungen verfaengt.
    samples = pcm.astype(np.float32) / 32768.0
    segments, info = model.transcribe(
        samples,
        vad_filter=True,
        language=language,
        word_timestamps=True,
        condition_on_previous_text=False,
    )
    for s in segments:
        transcript.append(
            {
                "start": round(base + s.start, 1),
                "end": round(base + s.end, 1),
                "text": s.text.strip(),
            }
        )
        for wd in s.words or []:
            text = wd.word.strip()
            if text:
                words.append(
                    {"word": text, "start": round(base + wd.start, 2), "end": round(base + wd.end, 2)}
                )
    # Sprache nur festhalten, wenn Whisper sich sicher ist (sonst im naechsten Stueck neu erkennen)
    if language is None and info.language_probability >= 0.7:
        language = info.language

    del pcm, samples
    done_min = min((idx + 1) * CHUNK_SEC, total / rate) / 60
    log(
        f"[{idx + 1}/{n_chunks}] bis Minute {done_min:.0f} fertig | {len(transcript)} Segmente, "
        f"{len(words)} Woerter | RAM-Spitze {peak_ram_mb():.0f} MB | {time.time() - t0:.0f} s"
    )

w.close()

# 3) laute Momente: jedes Fenster wird mit seiner eigenen Umgebung verglichen, nicht mit dem
# Median der ganzen Datei. Der rms-Verlauf sammelt sich ueber alle 15-Minuten-Stuecke in einer
# Liste; die Baseline laeuft deshalb an den Stueckgrenzen weiter und faengt dort nicht neu an.
rms_arr = np.array(rms)
whole_median = float(np.median(rms_arr)) if rms_arr.size else 0.0
min_base = whole_median * BASE_FLOOR  # Untergrenze gegen fast stille Abschnitte
base_windows = max(1, int(LOUD_BASE_MIN * 60 // WIN_SEC))  # Vorlauf in 5-Sekunden-Fenstern

# Am Anfang gibt es noch keinen Vorlauf. Dort gilt fuer alle Fenster der Median der ersten
# LOUD_BASE_MIN Minuten, bei kuerzeren Dateien der Median der ganzen Datei.
head = rms_arr[:base_windows]
head_base = float(np.median(head)) if head.size else 0.0


def baseline_at(i):
    """Median der Fenster aus den LOUD_BASE_MIN Minuten vor Fenster i; Fenster i zaehlt nicht mit."""
    base = head_base if i < base_windows else float(np.median(rms_arr[i - base_windows : i]))
    base = max(base, min_base)
    return base if base > 0 else 1.0  # komplett stille Datei: keine Division durch 0

loud = []
for i, v in enumerate(rms):
    factor = v / baseline_at(i)
    if factor >= LOUD_FACTOR:
        loud.append({"start": i * WIN_SEC, "end": i * WIN_SEC + WIN_SEC, "factor": round(factor, 2)})
loud.sort(key=lambda x: x["factor"], reverse=True)

with open(out_path, "w", encoding="utf-8") as f:
    json.dump(
        {
            "language": language or "unbekannt",
            "duration_sec": round(total / rate),
            "loud_moments": loud[:MAX_LOUD],
            "transcript": transcript,
            "words": words,
        },
        f,
        ensure_ascii=False,
        separators=(",", ":"),
    )
log("fertig:", len(transcript), "Segmente,", len(words), "Woerter,", len(loud), "laute Momente")
