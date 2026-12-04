"""Breu's sounds: synthesized tones and a voice from real cat recordings (CC0 / public domain).

Usage:
    python tools/mascot_sfx.py chips                         # tip (synthesis)
    python -I tools/mascot_sfx.py menu [raw-directory] [menu-directory]
        trim the recordings described in manifest.json, apply finishing touches,
        and build the numbered menu (<menu-directory>.wav and .md) to choose by ear
    python -I tools/mascot_sfx.py build [raw-directory]
        write the sounds selected in tools/mascot_sfx_selection.json to overlay/src/assets/mascot/sfx/
        ({"meow-1": 3, ...}: app filename -> menu number)

The recordings are third-party data: they stay outside the repository (default %TEMP%/breu_raw), and this
script only decodes them as audio, with size and duration limits. Requires `soundfile`.
"""
from __future__ import annotations

import json
import os
import sys
import wave
from pathlib import Path

import numpy as np

RATE = 22050
PEAK = 10 ** (-9 / 20)        # -9 dBFS
FADE_MS = 8
SEMITONES = -2.0              # slightly deeper voice
MIX_16K = 0.15                # part of the sound reduced to 16 kHz (an "app-like" tone)
ROOM = ((7.3, 0.30), (11.9, -0.24), (17.1, 0.18), (23.7, -0.12), (31.3, 0.08))
ROOM_MIX = 0.18
MAX_SOURCE_S = 120
ROOT = Path(__file__).resolve().parent.parent
SFX_DIR = ROOT / "overlay" / "src" / "assets" / "mascot" / "sfx"
SELECTION = Path(__file__).resolve().parent / "mascot_sfx_selection.json"
TEMP = Path(os.environ.get("TEMP", "/tmp"))
QUOTA = {"miado neutro": 8, "mrrp": 6, "miado triste": 4, "miado feliz": 4}


def _n(ms: float) -> int:
    return int(RATE * ms / 1000)


def write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def fade(x: np.ndarray, ms: float = FADE_MS) -> np.ndarray:
    k = min(_n(ms), len(x) // 2)
    ramp = np.linspace(0, 1, k)
    x = x.copy()
    x[:k] *= ramp
    x[-k:] *= ramp[::-1]
    return x


def normalize(x: np.ndarray, peak: float = PEAK) -> np.ndarray:
    return x / (np.max(np.abs(x)) or 1) * peak


def resample(x: np.ndarray, n_out: int) -> np.ndarray:
    """FFT resampling (truncate or pad the spectrum)."""
    spectrum = np.fft.rfft(x)
    bins = n_out // 2 + 1
    resized = np.zeros(bins, dtype=complex)
    keep = min(bins, len(spectrum))
    resized[:keep] = spectrum[:keep]
    return np.fft.irfft(resized, n_out) * n_out / len(x)


# ---------- reading the recordings ----------

def load(path: Path) -> np.ndarray:
    import soundfile as sf  # only here: synthesized tones do not need it

    info = sf.info(str(path))
    if not 8000 <= info.samplerate <= 192000 or info.frames > info.samplerate * MAX_SOURCE_S or info.channels > 8:
        raise ValueError("áudio fora dos limites")
    data, rate = sf.read(str(path), dtype="float64", always_2d=True)
    x = data.mean(axis=1)
    x = x - np.mean(x)
    return resample(x, int(round(len(x) * RATE / rate)))


def envelope(x: np.ndarray, frame_ms: float = 20, hop_ms: float = 10) -> np.ndarray:
    frame, hop = _n(frame_ms), _n(hop_ms)
    count = max(1, (len(x) - frame) // hop + 1)
    return np.array([np.sqrt(np.mean(x[i * hop:i * hop + frame] ** 2)) for i in range(count)])


def segments(x: np.ndarray) -> list[tuple[int, int, float]]:
    """Segments with vocalizations: (start, end, signal-to-noise ratio)."""
    hop = _n(10)
    rms = envelope(x)
    floor = max(np.percentile(rms, 15), 1e-5)
    active = rms > max(floor * 4, rms.max() * 0.12)
    found, start = [], None
    for i, on in enumerate(np.append(active, False)):
        if on and start is None:
            start = i
        elif not on and start is not None:
            found.append([start, i])
            start = None
    merged: list[list[int]] = []
    for seg in found:
        if merged and seg[0] - merged[-1][1] < 12:  # join gaps shorter than 120 ms
            merged[-1][1] = seg[1]
        else:
            merged.append(seg)
    out = []
    for a, b in merged:
        if 0.18 <= (b - a) * 0.01 <= 1.8:
            lo, hi = max(0, a * hop - _n(40)), min(len(x), b * hop + _n(60))
            out.append((lo, hi, float(np.mean(rms[a:b]) / floor)))
    return out


def pitch_track(x: np.ndarray) -> np.ndarray:
    """F0 from autocorrelation, frame by frame (NaN where there is no voice)."""
    frame, hop = _n(40), _n(10)
    lo, hi = int(RATE / 1100), int(RATE / 250)
    out = []
    for i in range(0, max(1, len(x) - frame), hop):
        w = x[i:i + frame] * np.hanning(frame)
        ac = np.fft.irfft(np.abs(np.fft.rfft(w, 2 * frame)) ** 2)[:frame]
        if ac[0] <= 0:
            out.append(np.nan)
            continue
        lag = lo + int(np.argmax(ac[lo:hi]))
        out.append(RATE / lag if ac[lag] / ac[0] > 0.35 else np.nan)
    return np.array(out)


def describe(x: np.ndarray) -> dict:
    f0 = pitch_track(x)
    voiced = f0[~np.isnan(f0)]
    third = max(1, len(voiced) // 3)
    if len(voiced) < 3:
        return {"dur": len(x) / RATE, "f0": 0.0, "start": 0.0, "end": 0.0, "voiced": 0.0}
    return {"dur": len(x) / RATE, "f0": float(np.median(voiced)), "start": float(np.median(voiced[:third])),
            "end": float(np.median(voiced[-third:])), "voiced": len(voiced) / len(f0)}


# ---------- finishing ----------

def wsola(x: np.ndarray, speed: float) -> np.ndarray:
    """Change the duration without changing pitch (speed > 1 shortens it)."""
    frame, hop, search = 1024, 256, 110
    window = np.hanning(frame)
    x = np.concatenate([np.zeros(search), x, np.zeros(frame + search)])
    count = int((len(x) - frame - 2 * search) / (hop * speed))
    out = np.zeros(count * hop + frame)
    norm = np.zeros_like(out)
    pos = search
    for i in range(count):
        target = search + int(i * hop * speed)
        if i:
            want = x[pos + hop:pos + hop + frame]  # natural continuation of the previous frame
            scores = [np.dot(want, x[target + d:target + d + frame]) for d in range(-search, search)]
            target += int(np.argmax(scores)) - search
        pos = target
        out[i * hop:i * hop + frame] += x[pos:pos + frame] * window
        norm[i * hop:i * hop + frame] += window
    return out / np.maximum(norm, 1e-3)


def deepen(x: np.ndarray, semitones: float) -> np.ndarray:
    """Lower the pitch (and formants) without slowing down: resample and then restore the duration."""
    ratio = 2 ** (-semitones / 12)
    return wsola(resample(x, int(round(len(x) * ratio))), ratio)


def crush_mix(x: np.ndarray) -> np.ndarray:
    idx = np.arange(len(x))
    held = x[np.minimum(np.floor(np.floor(idx * 16000 / RATE) * RATE / 16000).astype(int), len(x) - 1)]
    return (1 - MIX_16K) * x + MIX_16K * held


def room(x: np.ndarray) -> np.ndarray:
    x = np.concatenate([x, np.zeros(_n(40))])
    wet = np.zeros(len(x))
    for ms, gain in ROOM:
        d = _n(ms)
        wet[d:] += gain * x[:-d]
    return x + ROOM_MIX * wet


def finish_voice(x: np.ndarray) -> np.ndarray:
    return normalize(fade(room(crush_mix(deepen(x, SEMITONES)))))


# ---------- menu ----------

def candidates(raw: Path) -> list[dict]:
    manifest = json.loads((raw / "manifest.json").read_text(encoding="utf-8"))
    voice = []
    for item in manifest:
        try:
            x = load(raw / Path(item["file"]).name)
        except Exception as error:  # unreadable third-party file: skip it and keep going
            print(f"pulado {item['file']}: {type(error).__name__}")
            continue
        for lo, hi, snr in segments(x):
            info = describe(x[lo:hi])
            if info["voiced"] >= 0.4 and snr >= 3:
                voice.append({"source": item, "raw": x[lo:hi], "info": info, "snr": snr, "at": lo / RATE})
    for cand in voice:
        info = cand["info"]
        cand["slope"] = info["end"] / info["start"] if info["start"] else 1.0
    chosen: list[dict] = []

    def take(category: str, pool: list[dict], key, why: str) -> None:
        picked = sorted(pool, key=key)[:QUOTA[category]]
        for cand in picked:
            voice.remove(cand)
            chosen.append({**cand, "category": category, "why": why, "audio": finish_voice(cand["raw"])})

    take("mrrp", [c for c in voice if c["info"]["dur"] <= 0.5], lambda c: c["info"]["dur"], "os trechos mais curtos")
    take("miado triste", [c for c in voice if c["info"]["dur"] >= 0.5 and c["slope"] < 0.97], lambda c: c["slope"], "longo, com o tom caindo")
    take("miado feliz", [c for c in voice if c["slope"] >= 1.0], lambda c: -c["slope"], "tom subindo ou sustentado no alto")
    take("miado neutro", list(voice), lambda c: -c["snr"], "os mais limpos que sobraram")
    order = list(QUOTA)
    chosen.sort(key=lambda c: order.index(c["category"]))
    for number, cand in enumerate(chosen, start=1):
        cand["number"] = number
    return chosen


def beep(hz: float, ms: float) -> np.ndarray:
    t = np.arange(_n(ms)) / RATE
    return fade(np.sin(2 * np.pi * hz * t) * 0.12, 5)


def menu(raw: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    chosen = candidates(raw)
    silence = lambda ms: np.zeros(_n(ms))
    parts, lines, clock, current, within = [], [], 0.0, None, 0
    lines += ["# Cardápio de sons do Breu", "",
              "Cada bloco do `.wav`: N bipes curtos (a posição dentro da categoria) e o som. Um tom grave e longo marca a troca de categoria.",
              "Os mesmos sons estão soltos na pasta ao lado, um arquivo por número.", ""]

    def add(x: np.ndarray) -> None:
        nonlocal clock
        parts.append(x)
        clock += len(x) / RATE

    for cand in chosen:
        if cand["category"] != current:
            current, within = cand["category"], 0
            add(seq(beep(330, 450), silence(500)))
            lines += ["", f"## {current} ({cand['why']})", "", "| Nº | Bipes | Tempo | Duração | Tom | Fonte | Autor | Licença |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        within += 1
        for _ in range(within):
            add(seq(beep(880, 70), silence(110)))
        add(silence(300))
        start = clock
        add(seq(cand["audio"], silence(800)))
        src, info = cand["source"], cand["info"]
        name = f"{cand['number']:02d}-{current.replace(' ', '-')}.wav"
        write_wav(out / name, cand["audio"])
        tone = f"{info['f0']:.0f} Hz" if info["f0"] else "-"
        lines.append(f"| {cand['number']} | {within} | {int(start // 60)}:{start % 60:04.1f} | {len(cand['audio']) / RATE:.2f} s | {tone} | "
                     f"[{src['title'].removeprefix('File:')}]({src['page']}), a partir de {cand['at']:.1f} s | {src['author'][:60]} | {src['license']} |")
    write_wav(out.with_suffix(".wav"), np.concatenate(parts))
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    index = [{"number": c["number"], "category": c["category"], "file": c["source"]["file"], "at": c["at"], "dur": c["info"]["dur"]} for c in chosen]
    (out / "candidates.json").write_text(json.dumps(index, indent=2), encoding="utf-8")
    print(f"{len(chosen)} candidatos; {clock:.0f} s de cardápio em {out.with_suffix('.wav')}")


def build(raw: Path) -> None:
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    by_number = {c["number"]: c for c in candidates(raw)}
    for name, number in selection.items():
        write_wav(SFX_DIR / f"{name}.wav", by_number[number]["audio"])
        print(f"{name}.wav <- candidato {number}")


# ---------- tones (chip) ----------

def seq(*parts: np.ndarray) -> np.ndarray:
    return np.concatenate(parts)


def osc(freq: np.ndarray) -> np.ndarray:
    phase = np.cumsum(freq) / RATE % 1.0
    return 4 * np.abs(phase - 0.5) - 1


def env(n: int, attack_ms: float, decay: float) -> np.ndarray:
    return np.clip(np.arange(n) / max(1, _n(attack_ms)), 0, 1) * np.exp(-decay * np.linspace(0, 1, n))


def note(hz: float, ms: float, decay: float) -> np.ndarray:
    f = np.full(_n(ms), hz)
    return osc(f) * env(len(f), 4, decay)


def lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    a = 1 - np.exp(-2 * np.pi * cutoff / RATE)
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):
        acc += a * (v - acc)
        y[i] = acc
    return y


def tip() -> np.ndarray:  # tip chime: two rising notes
    return seq(note(1046.5, 60, 2.5), note(1568.0, 130, 4.5))


def chips() -> None:
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    x = normalize(fade(lowpass(tip(), 3800), 6), 0.35)
    write_wav(SFX_DIR / "tip.wav", x)
    print(f"tip.wav  {len(x) * 1000 / RATE:.0f} ms")


def main(argv: list[str]) -> None:
    command = argv[0] if argv else ""
    raw = Path(argv[1]) if len(argv) > 1 else TEMP / "breu_raw"
    if command == "chips":
        chips()
    elif command == "menu":
        menu(raw, Path(argv[2]) if len(argv) > 2 else TEMP / "breu_cardapio")
    elif command == "build":
        build(raw)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
