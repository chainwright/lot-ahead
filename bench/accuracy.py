"""Does a try-on keep the person? Face and background kept, measured on the demo show's five live renders.

    pip install numpy pillow        # bench only; the server needs neither
    python3 -m bench.accuracy       # prints the table and writes bench/accuracy.csv

Inputs are all in the repo: the sample model (web/sample/model.jpg, an AI-generated person), the five garment
photos (shows/demo/lot1..5.jpg) and the five finished Clothsy renders of that model in them
(shows/demo/tryon_seed/<sha256(person)[:24]>_<sha256(garment)[:24]>, the same files the server serves).

SSIM (Wang et al. 2004; 7x7 uniform window, sample covariance, mean over RGB) between the person photo and the
render, pixel to pixel (the API returns the same size):
  face        top 20 % of the frame, middle 40 % of its width (head and hair)
  background  the left and right 12 % strips, full height
A control runs with it, so the number has a scale: the same photo re-saved as JPEG quality 60, i.e. what "nothing
changed but compression" scores.

Garment colour is NOT scored here. A palette measure (garment photo vs the render's torso, CIEDE2000) scored the
person's own clothes, before any try-on, about as close as the render on 2 of 5 pieces, so it could not tell a
right colour from a wrong one. The seller's pre-show check stays the accuracy gate (README "Latency and accuracy").
"""
from __future__ import annotations

import csv
import hashlib
import io
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def load(b: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(b)).convert("RGB"), dtype=np.float64) / 255.0


def _box(a: np.ndarray, k: int = 7) -> np.ndarray:
    """mean over every k x k window (valid part only)"""
    c = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def ssim(x: np.ndarray, y: np.ndarray) -> float:
    c1, c2, n = 0.01 ** 2, 0.03 ** 2, 49
    out = []
    for ch in range(3):
        a, b = x[..., ch], y[..., ch]
        ma, mb = _box(a), _box(b)
        va = (_box(a * a) - ma * ma) * n / (n - 1)
        vb = (_box(b * b) - mb * mb) * n / (n - 1)
        cov = (_box(a * b) - ma * mb) * n / (n - 1)
        s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
        out.append(s[3:-3, 3:-3].mean() if min(s.shape) > 6 else s.mean())
    return float(np.mean(out))


def regions(p: np.ndarray, r: np.ndarray):
    h, w, _ = p.shape
    face = (slice(0, int(.2 * h)), slice(int(.3 * w), int(.7 * w)))
    s = int(.12 * w)
    bg_p = np.concatenate([p[:, :s], p[:, -s:]], 1)
    bg_r = np.concatenate([r[:, :s], r[:, -s:]], 1)
    return ssim(p[face], r[face]), ssim(bg_p, bg_r)


def key(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:24]


def main() -> int:
    import json
    spec = json.loads((ROOT / "shows" / "demo.json").read_text())
    person_b = (ROOT / "web" / "sample" / "model.jpg").read_bytes()
    person = load(person_b)
    rows = []
    for lot in spec["lots"]:
        g = (ROOT / lot["photo"]).read_bytes()
        f = ROOT / "shows" / "demo" / "tryon_seed" / f"{key(person_b)}_{key(g)}"
        render = load(f.read_bytes())
        if render.shape != person.shape:
            print(f"{lot['id']}: render {render.shape} is not the photo's size {person.shape}; skipped")
            continue
        face, bg = regions(person, render)
        rows.append({"lot": lot["id"], "garment": lot["title"], "face_ssim": round(face, 3), "background_ssim": round(bg, 3)})
    # controls
    buf = io.BytesIO(); Image.open(io.BytesIO(person_b)).save(buf, "JPEG", quality=60)
    kept = regions(person, load(buf.getvalue()))
    w = ROOT / "bench" / "accuracy.csv"
    with w.open("w", newline="") as fh:
        wr = csv.DictWriter(fh, fieldnames=list(rows[0]))
        wr.writeheader(); wr.writerows(rows)
    print("| lot | garment | face SSIM | background SSIM |\n|---|---|---|---|")
    for r in rows:
        print(f"| {r['lot']} | {r['garment']} | {r['face_ssim']:.3f} | {r['background_ssim']:.3f} |")
    print(f"| control | same photo re-saved as JPEG q60 | {kept[0]:.3f} | {kept[1]:.3f} |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
