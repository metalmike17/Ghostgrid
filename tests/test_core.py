"""Fast checks for the pure parts of GHOSTGRID (no models, no network).
Run:  uv run --with pytest --python ~/geolocate/.venv/bin/python pytest tests   (or: python -m pytest tests)
"""
import io
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import forensics  # noqa: E402
import ghunt_bridge  # noqa: E402
import timeline  # noqa: E402
import weather  # noqa: E402


# ---------------------------------------------------------------- timeline
def test_parse_forms():
    assert str(timeline.parse("2024:05:01 14:03:22")) == "2024-05-01 14:03:22"
    assert timeline.parse("2024:05:01 14:03:22-04:00").utcoffset().total_seconds() == -4 * 3600
    assert str(timeline.parse("2024-05-01T18:03:22.000000Z")) == "2024-05-01 18:03:22+00:00"
    assert timeline.parse("0000:00:00 00:00:00") is None
    assert timeline.parse("") is None


def _case(images, sun_time=""):
    return {"created": 1734550000, "updated": 1734560000,
            "state": {"images": images, "sun": {"inputs": {"time": sun_time}}}}


def test_timeline_orders_and_reads_time_zone():
    r = timeline.build(_case([{"name": "a.jpg", "results": {"exif": {"time": {
        "local": "2024:05:01 14:03:22", "utc": "2024-05-01 18:03:22"}}}}]))
    labels = [e["label"] for e in r["events"]]
    assert labels[:2] == ["Photo taken (camera clock)", "Photo taken (true UTC)"]
    assert any("UTC-4" in f for f in r["flags"])


def test_timeline_flags_wrong_camera_clock():
    r = timeline.build(_case([{"name": "a.jpg", "results": {"exif": {"time": {
        "local": "2024:05:01 14:40:00", "utc": "2024-05-01 18:03:22"}}}}]))
    assert any("more than a time zone" in f for f in r["flags"])


def test_timeline_flags_assumed_time_far_from_photo():
    r = timeline.build(_case([{"name": "a.jpg", "results": {"exif": {"time": {"local": "2024:05:01 14:00:00"}}}}],
                             sun_time="2024-06-01T12:00"))
    assert any("Check the time you entered" in f for f in r["flags"])


def test_timeline_empty_case_has_only_case_events():
    r = timeline.build(_case([]))
    assert {e["kind"] for e in r["events"]} == {"case"} and r["flags"] == []


# ---------------------------------------------------------------- weather
def _hours(**v):
    return {k: [x] for k, x in v.items()}


def test_weather_sunny_under_full_cloud_is_bad():
    st, why = weather.judge(_hours(cloud_cover=98, precipitation=0, snowfall=0), 0, ["sunny"])
    assert st == "bad" and "cloud" in why[0]


def test_weather_consistent():
    assert weather.judge(_hours(cloud_cover=10, precipitation=0, snowfall=0, is_day=1), 0, ["sunny", "dry"])[0] == "ok"


def test_weather_night_in_daytime_is_bad():
    assert weather.judge(_hours(is_day=1, precipitation=0, snowfall=0), 0, ["night"])[0] == "bad"


def test_weather_nothing_observed_is_info():
    assert weather.judge(_hours(cloud_cover=50), 0, [])[0] == "info"


# ---------------------------------------------------------------- forensics
@pytest.mark.parametrize("q", [50, 75, 90, 95])
def test_jpeg_quality_estimate(q):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (120, 80, 40)).save(buf, "JPEG", quality=q)
    est = forensics.jpeg_quality(Image.open(io.BytesIO(buf.getvalue())))
    assert abs(est - q) <= 2


def test_jpeg_quality_none_for_png():
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, "PNG")
    assert forensics.jpeg_quality(Image.open(io.BytesIO(buf.getvalue()))) is None


def test_provenance_finds_generator_trace():
    out = forensics.provenance(b"....parameters: a cat, Steps: 20, Sampler: Euler a, stable-diffusion....", {})
    assert any(f["severity"] in ("high", "medium") for f in out)


def test_provenance_camera_photo_is_quiet():
    out = forensics.provenance(b"\xff\xd8 plain bytes", {"Make": "Canon", "DateTimeOriginal": "2024:01:01 10:00:00"})
    assert out == []


# ---------------------------------------------------------------- GHunt helpers
def test_mask_hides_tokens():
    s = ghunt_bridge.mask("tok oauth2_4/0AeanS0abcdefghijk and ya29.a0AfH6SMBxyz123456 end")
    assert "abcdefghijk" not in s and "SMBxyz" not in s and s.startswith("tok oauth2_4/")


def test_summarize_places_skip_zero_coordinates():
    j = {"PROFILE_CONTAINER": {
        "profile": {"personId": "123", "names": {"PROFILE": {"fullname": "Test Person"}}},
        "maps": {"reviews": [
            {"location": {"name": "Cafe", "position": {"latitude": 34.2, "longitude": -77.9}}, "date": "2024-01-02"},
            {"location": {"name": "Nowhere", "position": {"latitude": 0, "longitude": 0}}, "date": "2024-01-03"}]}}}
    s = ghunt_bridge.summarize(j)
    assert s["person_id"] == "123" and s["names"] == ["Test Person"]
    assert [p["name"] for p in s["places"]] == ["Cafe"]
