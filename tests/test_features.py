import numpy as np

from scripts.preprocessing.build_features import rolling_past_mean, same_slot_history, shift


def test_shift_past_and_future():
    m = np.arange(10, dtype=np.float32).reshape(5, 2)
    past = shift(m, 2)
    fut = shift(m, -2)
    assert np.isnan(past[:2]).all() and np.array_equal(past[2:], m[:3])
    assert np.isnan(fut[-2:]).all() and np.array_equal(fut[:3], m[2:])


def test_rolling_mean_is_causal_and_nan_aware():
    m = np.array([[1.0], [np.nan], [3.0], [100.0]], dtype=np.float32)
    r = rolling_past_mean(m, 2)
    assert r[0, 0] == 1.0          # only t
    assert r[1, 0] == 1.0          # t-1 (t missing)
    assert r[2, 0] == 3.0          # t (t-1 missing)
    assert r[3, 0] == 51.5         # t-1, t
    # changing a future value never changes past features
    m2 = m.copy()
    m2[3, 0] = -5
    assert np.array_equal(rolling_past_mean(m2, 2)[:3], r[:3])


def test_same_slot_history_uses_only_earlier_days_of_same_type():
    ipd = 3
    days = np.array([[1, 1, 1], [2, 2, 2], [10, 10, 10], [4, 4, 4]], dtype=np.float32).reshape(-1, 1)
    weekend = np.array([False, False, True, False])
    h = same_slot_history(days, ipd, weekend).reshape(4, 3)
    assert np.isnan(h[0]).all()          # no earlier weekday
    assert (h[1] == 1).all()             # mean of day 0
    assert np.isnan(h[2]).all()          # first weekend day
    assert (h[3] == 1.5).all()           # mean of weekdays 0 and 1 only (weekend excluded, no future)
