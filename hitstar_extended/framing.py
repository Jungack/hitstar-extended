"""Framing: where to crop a picture so that the people in it stay whole.

With picture_crop: smart, two detectors from the OpenCV Zoo
(github.com/opencv/opencv_zoo) look for people: YuNet finds faces (MIT license)
and YOLOX-S finds whole people, also those seen from behind (Apache-2.0). They
run on this computer; only the two model files are downloaded, once, into the
cache folder, and checked against their SHA-256. Pictures never leave the
computer. What the detectors find is cached by the picture's SHA-256, so a
reprint crops exactly like the first print.

A face counts with hair and chin; a person whose face isn't found counts with
the top of the body, which is where the head is when they turn their back. The
crop keeps as many of them whole as it can, bigger ones counting more; it leaves
someone out rather than cutting through them, and then shows as little of them as
it can.
"""

import functools
import hashlib
import json
import math
import os
import tempfile
import threading
import urllib.request
from pathlib import Path

from . import photos

_ZOO = ("https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        "48b10fa505aeb51fbd127fc60a5c660040e823b7/models/")
MODELS = {  # file in the zoo: SHA-256, as its Git LFS pointer publishes it
    "face_detection_yunet/face_detection_yunet_2026may.onnx":
        "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0",
    "object_detection_yolox/object_detection_yolox_2022nov.onnx":
        "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
}
FACES, PEOPLE = MODELS
DETECT_SIZE = 1920  # pictures are scaled down to this before detection
FACE_SIDES = (320, 1920)  # YuNet sees faces of about 10 to 300 pixels, so it looks twice
FACE_SCORE, PERSON_SCORE = 0.7, 0.4
VERSION = 1  # of the cached results; change it when detection changes
STEPS = 400  # positions tried along the picture


class FramingError(Exception):
    pass


# --- models ----------------------------------------------------------------------------

def model_folder(cache_dir: Path) -> Path:
    return Path(cache_dir) / "models"


def missing_models(cache_dir: Path) -> list[str]:
    folder = model_folder(cache_dir)
    return [name for name in MODELS if not (folder / Path(name).name).is_file()]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_file(name: str, cache_dir: Path) -> Path:
    """The model file, downloaded first if needed; its SHA-256 is checked either way."""
    folder = model_folder(cache_dir)
    path = folder / Path(name).name
    if not path.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(_ZOO + name, headers={"User-Agent": "hitstar-extended"})
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as out, urllib.request.urlopen(request, timeout=120) as r:
                while chunk := r.read(1 << 20):
                    out.write(chunk)
            if _sha256(Path(tmp)) != MODELS[name]:
                raise FramingError(f"{_ZOO + name} has the wrong SHA-256; not used")
            os.replace(tmp, path)
        except OSError as exc:
            raise FramingError(f"can't download {_ZOO + name}: {exc}") from None
        finally:
            Path(tmp).unlink(missing_ok=True)
    elif _checked(str(path)) != MODELS[name]:
        raise FramingError(f"{path} is damaged (wrong SHA-256): delete it to download it again")
    return path


@functools.cache
def _checked(path: str) -> str:
    return _sha256(Path(path))


@functools.cache
def _detectors(cache_dir: str):
    import cv2

    # Errors only: the new DNN engine warns about the default target it can't set.
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    faces = cv2.FaceDetectorYN.create(str(model_file(FACES, Path(cache_dir))), "", (320, 320),
                                      FACE_SCORE, 0.3, 5000)
    people = cv2.dnn.readNet(str(model_file(PEOPLE, Path(cache_dir))))
    return faces, people


# --- finding people --------------------------------------------------------------------

_DETECTING = threading.Lock()  # the detectors are shared: one picture at a time


def _cached(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return found if found.get("version") == VERSION else None


def find(path: Path, cache_dir: Path) -> dict:
    """Faces and people in a picture as [x, y, w, h, score] fractions of its upright size."""
    folder = Path(cache_dir) / "people"
    cached = folder / f"{_sha256(path)}.json"
    found = _cached(cached)
    if found:
        return found
    with _DETECTING:
        found = _cached(cached)  # another task may have looked meanwhile
        if found:
            return found
        img = photos.open_upright(path, DETECT_SIZE)
        img.thumbnail((DETECT_SIZE, DETECT_SIZE))
        faces_net, people_net = _detectors(str(cache_dir))
        width, height = img.size

        def fractions(boxes):
            return [[round(x / width, 4), round(y / height, 4), round(w / width, 4),
                     round(h / height, 4), round(score, 4)] for x, y, w, h, score in boxes]

        found = {"version": VERSION, "ratio": round(width / height, 6),
                 "faces": fractions(_faces(img, faces_net)),
                 "people": fractions(_people(img, people_net))}
        folder.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_name(f".{cached.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(found) + "\n")
        os.replace(tmp, cached)  # never half written for whoever reads it
    return found


def _faces(img, detector) -> list[tuple]:
    import cv2
    import numpy as np

    rgb = np.asarray(img)
    boxes, scores = [], []
    for side in FACE_SIDES:
        scale = min(1.0, side / max(img.size))
        small = rgb if scale == 1 else cv2.resize(
            rgb, (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
            interpolation=cv2.INTER_AREA)
        detector.setInputSize((small.shape[1], small.shape[0]))
        _, rows = detector.detect(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
        for row in rows if rows is not None else ():
            boxes.append([float(v) / scale for v in row[:4]])
            scores.append(float(row[14]))
    keep = cv2.dnn.NMSBoxes(boxes, scores, FACE_SCORE, 0.3) if boxes else []
    return [(*boxes[i], scores[i]) for i in np.array(keep).flatten()]


@functools.cache
def _yolox_grid():
    import numpy as np

    cells, strides = [], []
    for stride in (8, 16, 32):
        n = 640 // stride
        xs, ys = np.meshgrid(np.arange(n), np.arange(n))
        cells.append(np.stack((xs, ys), 2).reshape(-1, 2))
        strides.append(np.full((n * n, 1), stride))
    return np.concatenate(cells).astype(np.float32), np.concatenate(strides).astype(np.float32)


def _people(img, net) -> list[tuple]:
    """YOLOX-S on the picture fitted into 640 x 640, as the OpenCV Zoo demo feeds it."""
    import cv2
    import numpy as np

    scale = min(640 / img.width, 640 / img.height)
    small = cv2.resize(np.asarray(img), (max(1, int(img.width * scale)),
                                         max(1, int(img.height * scale))))
    canvas = np.full((640, 640, 3), 114.0, np.float32)
    canvas[:small.shape[0], :small.shape[1]] = small
    net.setInput(canvas.transpose(2, 0, 1)[np.newaxis])
    rows = net.forward()[0]
    cells, strides = _yolox_grid()
    centres = (rows[:, :2] + cells) * strides
    sizes = np.exp(rows[:, 2:4]) * strides
    scores = rows[:, 4] * rows[:, 5]  # "there is something" x "it is a person"
    keep = scores >= PERSON_SCORE
    boxes = (np.concatenate([centres[keep] - sizes[keep] / 2, sizes[keep]], axis=1) / scale)
    scores = scores[keep]
    if not len(scores):
        return []
    best = cv2.dnn.NMSBoxes(boxes.tolist(), scores.tolist(), PERSON_SCORE, 0.5)
    return [(*boxes[i].tolist(), float(scores[i])) for i in np.array(best).flatten()]


def subjects(found: dict) -> list[tuple]:
    """Who to keep: (head, body, weight) per person, boxes (left, top, right, bottom) as
    fractions of the picture. A face is a head with hair and chin; someone whose face
    isn't found has the top of their body as head, as when they turn their back."""
    ratio = found["ratio"]  # width / height
    faces = [(x, y, x + w, y + h, s) for x, y, w, h, s in found["faces"]]
    people = [(x, y, x + w, y + h, s) for x, y, w, h, s in found["people"]]
    result, matched = [], set()
    for x0, y0, x1, y1, score in faces:
        fx, fy = (x0 + x1) / 2, (y0 + y1) / 2
        around = [i for i, (px0, py0, px1, py1, _) in enumerate(people)
                  if px0 <= fx <= px1 and py0 <= fy <= py0 + 0.6 * (py1 - py0)]
        head = _box(x0 - 0.25 * (x1 - x0), y0 - 0.5 * (y1 - y0),
                    x1 + 0.25 * (x1 - x0), y1 + 0.2 * (y1 - y0))
        body = head
        if around:  # the smallest person around the face is its body
            i = min(around, key=lambda i: (people[i][2] - people[i][0]) * (people[i][3] - people[i][1]))
            matched.add(i)
            body = _box(*people[i][:4])
        result.append((head, body, _weight(head, score, ratio)))
    for i, (x0, y0, x1, y1, score) in enumerate(people):
        if i not in matched:
            head = _box(x0, y0, x1, y0 + min(0.4 * (y1 - y0), 0.8 * (x1 - x0) * ratio))
            result.append((head, _box(x0, y0, x1, y1), _weight(head, score, ratio)))
    return result


def _box(left, top, right, bottom) -> tuple:
    return tuple(min(1.0, max(0.0, v)) for v in (left, top, right, bottom))


def _weight(head, score, ratio) -> float:
    """How much someone counts: the size of their head (in picture heights) times how
    sure the detector is."""
    return math.sqrt((head[2] - head[0]) * ratio * (head[3] - head[1])) * score


def subjects_in(path: Path, cache_dir: Path) -> list[tuple]:
    return subjects(find(path, cache_dir))


# --- the crop --------------------------------------------------------------------------

def window(size: tuple[int, int], aspect: float, people=()) -> tuple[tuple, float]:
    """The biggest crop with this width/height ratio, placed to keep people whole.

    Someone counts for the crop when their head is in it, and against it when their
    head is cut, or when their body shows without the head (the more of it, the
    worse). Returns the crop as fractions of the picture (left, top, right, bottom)
    and how well it keeps the people: the balance as a share of everyone (1.0 when
    there is nobody). Without people it is the middle. Heads kept are centred across,
    or put in the upper third down.
    """
    width, height = size
    across = width / height > aspect
    length = min(1.0, height * aspect / width if across else width / aspect / height)
    slack = 1.0 - length
    a, b = (0, 2) if across else (1, 3)
    spans = [(head[a], head[b], body[a], body[b], weight) for head, body, weight in people]
    total = sum(span[4] for span in spans)
    best, best_key = slack / 2, None
    for step in range(STEPS + 1):
        start = slack * step / STEPS
        end = start + length
        score, kept = 0.0, []
        for low, high, body_low, body_high, weight in spans:
            if low >= start - 1e-9 and high <= end + 1e-9:
                score += weight
                kept.append((low, high))
            elif low < end and high > start:
                score -= weight
            elif body_high > body_low:
                shown = max(0.0, min(body_high, end) - max(body_low, start))
                score -= weight * shown / (body_high - body_low)
        group = kept or [(span[0], span[1]) for span in spans]
        if group:
            low, high = min(g[0] for g in group), max(g[1] for g in group)
            target = (low + high - length) / 2 if across else (low + high) / 2 - length / 3
        else:
            target = slack / 2
        key = (round(score, 9), -abs(start - target))
        if best_key is None or key > best_key:
            best, best_key = start, key
    box = (best, 0.0, best + length, 1.0) if across else (0.0, best, 1.0, best + length)
    return box, (best_key[0] / total if total else 1.0)
