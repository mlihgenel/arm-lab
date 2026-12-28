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
    ledger.reserve("t1/1", 0.20)
    assert ledger.month() == pytest.approx(0.20)
    ledger.settle("t1/1", 0.03)
    assert ledger.month() == pytest.approx(0.03)


def test_an_answer_that_never_came_stays_spent_also_after_a_restart(file):
    Ledger(file, Clock()).reserve("t1/1", 0.20)
    again = Ledger(file, Clock())
    assert again.month() == pytest.approx(0.20)
    again.settle("t1/1", 0.05)
    assert Ledger(file, Clock()).month() == pytest.approx(0.05)


def test_a_new_month_begins_at_nothing(file):
    clock = Clock("2026-12-31 23:59")
    ledger = Ledger(file, clock)
    ledger.reserve("t1/1", 1.0)
    clock.set("2027-01-01 00:01")
    assert ledger.month() == 0
    ledger.settle("t1/1", 0.5)  # it belongs to the month in which it was asked
    assert ledger.month() == 0
    ledger.reserve("t2/1", 0.1)
    assert ledger.month() == pytest.approx(0.1)


def test_a_damaged_line_is_skipped_and_the_next_one_is_whole(file):
    Ledger(file, Clock()).reserve("t1/1", 0.20)
    with file.open("a", encoding="utf-8") as stream:
        stream.write('{"t": 17')  # the computer went off while it was written
    ledger = Ledger(file, Clock())
    ledger.reserve("t2/1", 0.30)
    assert Ledger(file, Clock()).month() == pytest.approx(0.50)


@pytest.mark.parametrize("usd", [-1, float("nan"), float("inf")])
def test_only_a_real_sum_is_kept(file, usd):
    with pytest.raises(ValueError):
        Ledger(file, Clock()).reserve("t1/1", usd)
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
        Ledger(tmp_path / "assistant" / "spending.jsonl", Clock()).reserve("t1/1", 0.1)
