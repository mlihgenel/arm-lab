"""CPU sampler (armlab/sysload.py) with a fake /proc/stat and fake clocks."""

from __future__ import annotations

from types import SimpleNamespace

from armlab import sysload


def _use(monkeypatch, clock):
    """Only the sampler reads this clock: a thread of another test would use up its values."""
    monkeypatch.setattr(sysload, "time", SimpleNamespace(monotonic=lambda: next(clock)))


def test_device_and_agent_percentages(monkeypatch, tmp_path):
    stat = tmp_path / "stat"
    monkeypatch.setattr(sysload, "PROC_STAT", stat)
    clock = iter([100.0, 102.0])  # 2 s between the samples
    cpu = iter([10.0, 10.5])  # agent used 0.5 s of CPU -> 25 % of one core
    _use(monkeypatch, clock)
    monkeypatch.setattr(sysload, "_proc_cpu_s", lambda: next(cpu))
    #  user nice system idle iowait irq softirq steal
    stat.write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n")
    s = sysload.CpuSampler()
    stat.write_text("cpu  130 0 130 830 110 0 0 0 0 0\n")  # +60 busy of +200 total
    agent, total, cores = s.read()
    assert (agent, total) == (25.0, 30.0) and cores >= 1


def test_no_proc_stat_gives_device_none(monkeypatch, tmp_path):
    monkeypatch.setattr(sysload, "PROC_STAT", tmp_path / "missing")
    clock = iter([0.0, 5.0])
    _use(monkeypatch, clock)
    agent, total, _ = sysload.CpuSampler().read()
    assert agent is not None and total is None
