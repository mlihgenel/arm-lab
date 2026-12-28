"""What the chat of the panel costs, and that it ends at the limit of the person."""

import json
from datetime import datetime

import pytest

from armlab.assistant.spending import PRICES, Ledger, UnknownModel, cost, price

USAGE = {"input": 1_000_000, "cache_read": 1_000_000, "cache_write": 1_000_000, "output": 1_000_000}


class Clock:
    def __init__(self, text="2026-12-28 20:00"):
        self.set(text)

    def set(self, text):
        self.now = datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()

    def __call__(self):
        return self.now


@pytest.fixture
def file(tmp_path):
    return tmp_path / "assistant" / "spending.jsonl"


def test_every_kind_of_token_has_its_price():
    assert cost("claude-opus-5-6", USAGE) == pytest.approx(4 + 0.2 + 5 + 20)
    assert cost("claude-sonnet-5-6", USAGE) == pytest.approx(2 + 0.1 + 2.5 + 10)


def test_a_model_without_a_price_is_refused():
    with pytest.raises(UnknownModel):
        price("claude-next")
    assert "claude-opus-5-6" in PRICES


def test_what_was_put_aside_counts_until_the_true_sum_is_known(file):
    ledger = Ledger(file, Clock())
    ledger.allow("t1/1", 0.20, 100)
    assert ledger.month() == pytest.approx(0.20)
    ledger.settle("t1/1", 0.03)
    assert ledger.month() == pytest.approx(0.03)


def test_an_answer_that_never_came_stays_spent_also_after_a_restart(file):
    Ledger(file, Clock()).allow("t1/1", 0.20, 100)
    again = Ledger(file, Clock())
    assert again.month() == pytest.approx(0.20)
    again.settle("t1/1", 0.05)
    assert Ledger(file, Clock()).month() == pytest.approx(0.05)


def test_a_new_month_begins_at_nothing(file):
    clock = Clock("2026-12-31 23:59")
    ledger = Ledger(file, clock)
    ledger.allow("t1/1", 1.0, 100)
    clock.set("2027-01-01 00:01")
    assert ledger.month() == 0
    ledger.settle("t1/1", 0.5)  # it belongs to the month in which it was asked
    assert ledger.month() == 0
    ledger.allow("t2/1", 0.1, 100)
    assert ledger.month() == pytest.approx(0.1)


def test_a_damaged_line_is_skipped_and_the_next_one_is_whole(file):
    Ledger(file, Clock()).allow("t1/1", 0.20, 100)
    with file.open("a", encoding="utf-8") as stream:
        stream.write('{"t": 17')  # the computer went off while it was written
    ledger = Ledger(file, Clock())
    ledger.allow("t2/1", 0.30, 100)
    assert Ledger(file, Clock()).month() == pytest.approx(0.50)


@pytest.mark.parametrize("usd", [-1, float("nan"), float("inf")])
def test_only_a_real_sum_is_kept(file, usd):
    with pytest.raises(ValueError):
        Ledger(file, Clock()).allow("t1/1", usd, 100)
    assert not file.exists()


def test_a_line_with_a_sum_that_is_no_sum_does_not_open_the_limit(file):
    file.parent.mkdir(parents=True)
    now = Clock()()
    rows = [{"t": now, "id": "a", "usd": -50}, {"t": now, "id": "b", "usd": 0.4}, [], {"t": "x"}]
    file.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    assert Ledger(file, Clock()).month() == pytest.approx(0.4)


def test_a_sum_that_cannot_be_written_is_an_error_not_a_free_answer(tmp_path):
    (tmp_path / "assistant").write_text("a file where the folder should be")
    with pytest.raises(OSError):
        Ledger(tmp_path / "assistant" / "spending.jsonl", Clock()).allow("t1/1", 0.1, 100)


def test_a_request_is_allowed_only_within_the_month(file):
    ledger = Ledger(file, Clock())
    assert ledger.allow("t1/1", 0.6, limit=1.0)
    assert not ledger.allow("t1/2", 0.5, limit=1.0)
    assert ledger.month() == pytest.approx(0.6)
    ledger.settle("t1/1", 0.1)
    assert ledger.allow("t1/2", 0.5, limit=1.0)


def test_two_agents_of_a_computer_share_the_limit(file):
    first, second = Ledger(file, Clock()), Ledger(file, Clock())
    assert first.allow("a", 0.9, limit=1.0)
    assert not second.allow("b", 0.9, limit=1.0)
    first.settle("a", 0.2)
    assert second.allow("b", 0.7, limit=1.0)
    assert not first.allow("c", 0.2, limit=1.0)


def test_a_sum_that_cannot_be_written_is_not_allowed(file, monkeypatch):
    ledger = Ledger(file, Clock())

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("armlab.assistant.spending.append_line", full)
    with pytest.raises(OSError):
        ledger.allow("a", 0.1, limit=1.0)
    assert ledger.month() == 0


def test_a_sum_that_no_computer_can_hold_is_no_sum(file):
    with pytest.raises(ValueError):
        Ledger(file, Clock()).allow("a", 10**400, limit=1.0)


def test_small_sums_do_not_slip_under_the_limit(file):
    assert Ledger(file, Clock()).allow("a", 0.9999994, limit=1.0)
    for again in (Ledger(file, Clock()), Ledger(file, Clock())):
        assert not again.allow("b", 0.0000009, limit=1.0)


def test_a_true_sum_that_cannot_be_written_counts_when_it_is_the_larger_one(file, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")

    ledger = Ledger(file, Clock())
    ledger.allow("a", 0.5, limit=1.0)
    ledger.allow("b", 0.1, limit=1.0)
    with monkeypatch.context() as patch:
        patch.setattr("armlab.assistant.spending.append_line", full)
        for name, usd in (("a", 0.2), ("b", 0.4)):
            with pytest.raises(OSError):
                ledger.settle(name, usd)
    assert ledger.month() == pytest.approx(0.9)
    assert not ledger.allow("c", 0.2, limit=1.0)


@pytest.mark.parametrize("what", ["_file_lock", "Ledger._catch_up"])
def test_a_true_sum_counts_also_when_the_file_cannot_even_be_read(file, monkeypatch, what):
    def broken(*args):
        raise OSError(5, "Input/output error")

    ledger = Ledger(file, Clock())
    ledger.allow("a", 0.1, limit=1.0)
    with monkeypatch.context() as patch:
        patch.setattr(f"armlab.assistant.spending.{what}", broken)
        with pytest.raises(OSError):
            ledger.settle("a", 0.9)
    assert not ledger.allow("b", 0.2, limit=1.0)
    assert ledger.month() == pytest.approx(0.9)
