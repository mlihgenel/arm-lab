"""Host temperature reader (armlab/sysload.py) on a fake sysfs tree."""

from __future__ import annotations

from types import SimpleNamespace

from armlab import sysload


def _zone(root, n, text, kind="cpu-thermal"):
    d = root / "class/thermal" / f"thermal_zone{n}"
    d.mkdir(parents=True)
    (d / "temp").write_text(text)
    if kind is not None:
        (d / "type").write_text(kind + "\n")


def _chip(root, n, name, text):
    d = root / "class/hwmon" / f"hwmon{n}"
    d.mkdir(parents=True)
    (d / "name").write_text(name)
    (d / "temp1_input").write_text(text)


def test_hottest_processor_zone_wins(tmp_path):
    _zone(tmp_path, 0, "41000\n", "CPU-therm")
    _zone(tmp_path, 1, "55500\n", "tj-thermal")
    _zone(tmp_path, 2, "38000\n", "GPU-therm")
    assert sysload.hottest_temp_c(tmp_path) == 55.5


def test_a_hotter_disk_or_wifi_sensor_is_not_the_computers_temperature(tmp_path):
    _zone(tmp_path, 0, "45000", "cpu-thermal")
    _zone(tmp_path, 1, "80000", "iwlwifi_1")
    _zone(tmp_path, 2, "75000", None)  # no type file: unknown sensor
    _chip(tmp_path, 0, "nvme", "70000")
    assert sysload.hottest_temp_c(tmp_path) == 45.0


def test_garbage_zero_and_absurd_are_skipped(tmp_path):
    for n, text in enumerate(["garbage", "0", "200000", "-50000", ""]):
        _zone(tmp_path, n, text)
    _zone(tmp_path, 9, "47000")
    assert sysload.hottest_temp_c(tmp_path) == 47.0


def test_unreadable_zone_is_skipped(tmp_path):
    _zone(tmp_path, 0, "40000")
    (tmp_path / "class/thermal/thermal_zone1").mkdir()  # nothing inside
    (tmp_path / "class/thermal/thermal_zone2/temp").mkdir(parents=True)  # a directory
    (tmp_path / "class/thermal/thermal_zone2/type").write_text("cpu")
    assert sysload.hottest_temp_c(tmp_path) == 40.0


def test_processor_hwmon_chip_is_included(tmp_path):
    _zone(tmp_path, 0, "40000")
    _chip(tmp_path, 0, "coretemp\n", "62000")
    assert sysload.hottest_temp_c(tmp_path) == 62.0


def test_none_when_empty_or_missing(tmp_path):
    assert sysload.hottest_temp_c(tmp_path) is None
    assert sysload.hottest_temp_c(tmp_path / "nope") is None
    assert sysload.TempSampler(tmp_path / "nope").read() is None


def test_cache_is_respected(monkeypatch, tmp_path):
    _zone(tmp_path, 0, "40000")
    clock = iter([100.0, 102.0, 106.0])
    # Only the sampler reads this clock: a thread of another test would use up its values.
    monkeypatch.setattr(sysload, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    s = sysload.TempSampler(tmp_path)
    assert s.read() == 40.0
    (tmp_path / "class/thermal/thermal_zone0/temp").write_text("50000")
    assert s.read() == 40.0  # 2 s later: cached
    assert s.read() == 50.0  # 6 s after the first read: refreshed


def test_one_broken_sensor_file_does_not_hide_the_others(tmp_path):
    _zone(tmp_path, 0, "45000", "cpu-thermal")
    _zone(tmp_path, 1, "50000", None)
    (tmp_path / "class/thermal/thermal_zone1/type").write_bytes(b"\xff\xfe\x80")  # not text
    _zone(tmp_path, 2, "garbage", "cpu-thermal")
    (tmp_path / "class/thermal/thermal_zone3").mkdir()
    (tmp_path / "class/thermal/thermal_zone3/type").write_text("cpu-thermal")
    (tmp_path / "class/thermal/thermal_zone3/temp").write_bytes(b"\xff\xfe")  # not a number
    assert sysload.hottest_temp_c(tmp_path) == 45.0
