"""Smart cropping: who counts, where the crop goes, the cache, and the model files."""

import hashlib
import io
import json

import pytest
from PIL import Image

from hitstar_extended import framing
from tests.conftest import PROJECT

APOLLO = PROJECT / "tests" / "photos" / "apollo11-crew.jpg"  # see tests/photos/README.md


def person(head, body=None, weight=1.0):
    return head, body or head, weight


def inside(box, crop) -> bool:
    return (crop[0] - 1e-9 <= box[0] and box[2] <= crop[2] + 1e-9
            and crop[1] - 1e-9 <= box[1] and box[3] <= crop[3] + 1e-9)


def apart(box, crop) -> bool:
    """Nothing of box is in crop."""
    return (box[2] <= crop[0] + 1e-9 or box[0] >= crop[2] - 1e-9
            or box[3] <= crop[1] + 1e-9 or box[1] >= crop[3] - 1e-9)


# --- where the crop goes ---------------------------------------------------------------

def test_without_people_the_crop_is_the_middle():
    assert framing.window((4000, 3000), 1.0) == ((0.125, 0.0, 0.875, 1.0), 1.0)
    assert framing.window((3000, 4000), 1.5) == ((0.0, 0.25, 1.0, 0.75), 1.0)


def test_a_face_near_the_bottom_is_kept():
    head = (0.4, 0.8, 0.6, 0.95)
    crop, kept = framing.window((3000, 4000), 1.5, [person(head)])
    assert inside(head, crop) and kept == 1.0


def test_someone_is_left_out_rather_than_cut():
    heads = [(0.05, 0.3, 0.2, 0.5), (0.42, 0.3, 0.58, 0.5), (0.8, 0.3, 0.95, 0.5)]
    people = [person(heads[0]), person(heads[1], weight=1.2), person(heads[2])]
    crop, kept = framing.window((4000, 2000), 1.0, people)  # half the width: not all three
    assert all(inside(head, crop) or apart(head, crop) for head in heads)
    assert inside(heads[1], crop) and kept == pytest.approx(1.2 / 3.2)


def test_the_bigger_face_wins():
    small, big = (0.1, 0.3, 0.2, 0.45), (0.7, 0.2, 0.95, 0.6)
    crop, _ = framing.window((4000, 2000), 1.0, [person(small, weight=0.5), person(big)])
    assert inside(big, crop) and apart(small, crop)


def test_a_body_without_its_head_counts_against_the_crop():
    # The two heads don't fit together, and centring the kept head would show a strip
    # of the other person's body.
    kept_head = (0.45, 0.2, 0.55, 0.4)
    other = person((0.9, 0.2, 0.98, 0.35), body=(0.7, 0.2, 1.0, 1.0))
    crop, _ = framing.window((4000, 2000), 1.0, [person(kept_head), other])
    assert inside(kept_head, crop) and crop[2] == pytest.approx(0.7, abs=0.01)


# --- who counts ------------------------------------------------------------------------

def test_faces_find_their_bodies_and_people_seen_from_behind_count_by_the_head():
    found = {"ratio": 1.5,
             "faces": [[0.2, 0.2, 0.1, 0.15, 0.9]],
             "people": [[0.1, 0.1, 0.3, 0.8, 0.8],    # around the face
                        [0.6, 0.2, 0.2, 0.7, 0.7]]}   # no face: turned away
    (head, body, weight), (back_head, back_body, back_weight) = framing.subjects(found)
    assert head == pytest.approx((0.175, 0.125, 0.325, 0.38))  # the face with hair and chin
    assert body == pytest.approx((0.1, 0.1, 0.4, 0.9))
    assert back_head == pytest.approx((0.6, 0.2, 0.8, 0.44))  # the top of the body
    assert back_body == pytest.approx((0.6, 0.2, 0.8, 0.9))
    assert weight > 0 and back_weight > 0


# --- what was found is kept --------------------------------------------------------------

def test_what_was_found_is_kept_and_reused(tmp_path, monkeypatch):
    picture = tmp_path / "picture.jpg"
    Image.new("RGB", (400, 300), "gray").save(picture)
    calls = []
    monkeypatch.setattr(framing, "_detectors", lambda cache_dir: ("faces", "people"))
    monkeypatch.setattr(framing, "_faces",
                        lambda img, net: calls.append(net) or [(40, 30, 40, 60, 0.9)])
    monkeypatch.setattr(framing, "_people", lambda img, net: calls.append(net) or [])
    found = framing.find(picture, tmp_path / "cache")
    assert found["faces"] == [[0.1, 0.1, 0.1, 0.2, 0.9]] and found["people"] == []
    digest = hashlib.sha256(picture.read_bytes()).hexdigest()
    assert json.loads((tmp_path / "cache" / "people" / f"{digest}.json").read_text()) == found
    renamed = picture.rename(tmp_path / "renamed.jpg")
    assert framing.find(renamed, tmp_path / "cache") == found
    assert calls == ["faces", "people"]  # looked at once


def test_model_files_are_checked(tmp_path, monkeypatch):
    data = b"model"
    monkeypatch.setitem(framing.MODELS, framing.FACES, hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(framing.urllib.request, "urlopen",
                        lambda request, timeout: io.BytesIO(data))
    path = framing.model_file(framing.FACES, tmp_path)
    assert path.read_bytes() == data
    assert framing.missing_models(tmp_path) == [framing.PEOPLE]

    path.write_bytes(b"damaged")
    framing._checked.cache_clear()
    with pytest.raises(framing.FramingError, match="damaged"):
        framing.model_file(framing.FACES, tmp_path)

    path.unlink()
    monkeypatch.setitem(framing.MODELS, framing.FACES, "0" * 64)
    with pytest.raises(framing.FramingError, match="wrong SHA-256"):
        framing.model_file(framing.FACES, tmp_path)
    assert list(framing.model_folder(tmp_path).iterdir()) == []  # nothing half-downloaded


# --- the real detectors ----------------------------------------------------------------

def test_the_apollo_11_crew_stays_whole(people_cache):
    found = framing.find(APOLLO, people_cache)
    assert len(found["faces"]) == 3 and len(found["people"]) == 3
    people = framing.subjects(found)
    heads = [head for head, _, _ in people]
    assert len(people) == 3  # each face found its body

    crop, kept = framing.window((900, 707), 1.0, people)
    assert all(inside(head, crop) for head in heads) and kept == pytest.approx(1.0)

    crop, _ = framing.window((900, 707), 0.5, people)  # room for two of them
    assert all(inside(head, crop) or apart(head, crop) for head in heads)
    assert sum(inside(head, crop) for head in heads) == 2
    middle, _ = framing.window((900, 707), 0.5)  # what the centre crop does
    assert not all(inside(head, middle) or apart(head, middle) for head in heads)
