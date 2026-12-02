"""Phase 1 checkpoint: Budget.check() refuses overspend and oversized requests."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from civic_ears.ember import Budget, BudgetExceeded, cost_usd


def test_oversized_request_refused(tmp_path):
    b = Budget.load(8.0, tmp_path / "trace.jsonl")
    try:
        b.check(190_001, 100)
    except BudgetExceeded as e:
        assert "split" in str(e)
    else:
        raise AssertionError("oversized request was not refused")


def test_spend_near_cap_refused(tmp_path):
    p = tmp_path / "trace.jsonl"
    # Fake spend of $7.99 already in the trace; a $0.012 worst-case call must fail.
    p.write_text(json.dumps({"mock": False, "cost_usd": 7.99, "input_tokens": 1000,
                             "output_tokens": 1000, "audio_seconds": None}) + "\n")
    b = Budget.load(8.0, p)
    assert abs(b.spent_usd - 7.99) < 1e-9
    try:
        b.check(100_000, 4000)  # worst case $0.01 input + $0.002 output = $0.012, over cap
    except BudgetExceeded:
        pass
    else:
        raise AssertionError("call over cap was not refused")


def test_mock_records_ignored_on_load(tmp_path):
    p = tmp_path / "trace.jsonl"
    p.write_text(json.dumps({"mock": True, "cost_usd": 999.0, "input_tokens": 1,
                             "output_tokens": 1, "audio_seconds": None}) + "\n")
    b = Budget.load(8.0, p)
    assert b.spent_usd == 0.0 and b.calls == 0


def test_cost_math():
    assert abs(cost_usd(1_000_000, 0) - 0.10) < 1e-9
    assert abs(cost_usd(0, 1_000_000) - 0.50) < 1e-9


if __name__ == "__main__":
    import tempfile
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            with tempfile.TemporaryDirectory() as td:
                if "tmp_path" in fn.__code__.co_varnames:
                    fn(Path(td))
                else:
                    fn()
            print(f"PASS {name}")
    print("all budget tests passed")
