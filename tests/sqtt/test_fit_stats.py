#!/usr/bin/env python3
"""Unit tests for omniprobe/sqtt/fit_stats.py (no GPU, no decoder).

Synthetic windows with known per-line costs: the bootstrap interval should
contain the truth, the non-negative fit should clamp a line at zero, the
inflation check should flag a line that is a combination of others, the lag
search should find a known shift, and cross-validation should predict held-out
windows of clean data.

Run: python3 tests/sqtt/test_fit_stats.py
"""

import math
import os
import random
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "omniprobe", "sqtt"))
import fit_stats  # noqa: E402


def synthetic(costs, windows=600, noise=0.0, seed=7):
    """Rows whose mix drifts on a different profile per line, and y = A.costs + noise."""
    rng = random.Random(seed)
    rows, y = [], []
    for k in range(windows):
        x = k / windows
        row = [
            max(0.0, 50 * (1 + 0.9 * math.sin(2 * math.pi * ((0.5 + 0.7 * j) * x + 0.3 * j))))
            + rng.random() * 5
            for j in range(len(costs))
        ]
        rows.append(row)
        y.append(sum(a * c for a, c in zip(row, costs)) * (1 + noise * rng.gauss(0, 1)))
    return rows, y


class FitStatsTest(unittest.TestCase):
    def test_bootstrap_interval_contains_truth(self):
        costs = [0.0, 16.0, 240.0]
        rows, y = synthetic(costs, noise=0.05)
        blocks = fit_stats.Blocks(rows, y, 16)
        intervals = fit_stats.bootstrap(blocks, 200, nonneg=False)
        self.assertIsNotNone(intervals)
        for (lo, hi), truth in zip(intervals, costs):
            self.assertLessEqual(lo, truth + 1e-6)
            self.assertGreaterEqual(hi, truth - 1e-6)

    def test_nonneg_fit_clamps_at_zero(self):
        # A line with true cost 0 can come out negative by noise; NNLS keeps it >= 0.
        costs = [0.0, 30.0, 5.0]
        rows, y = synthetic(costs, noise=0.2, seed=3)
        g, h, _ = fit_stats.Blocks(rows, y, len(rows)).total([0])
        x = fit_stats.nnls(g, h, 3)
        self.assertTrue(all(v >= 0 for v in x))
        self.assertAlmostEqual(x[1], 30.0, delta=3.0)

    def test_nnls_matches_least_squares_when_positive(self):
        costs = [2.0, 30.0, 5.0]
        rows, y = synthetic(costs)
        g, h, _ = fit_stats.Blocks(rows, y, len(rows)).total([0])
        for got, truth in zip(fit_stats.nnls(g, h, 3), costs):
            self.assertAlmostEqual(got, truth, places=6)

    def test_inflation_flags_a_combination_of_lines(self):
        # Line 3 runs once per execution of line 0 or 1 (dispatcher code).
        rows, y = synthetic([1.0, 2.0, 3.0])
        rows = [row + [row[0] + row[1] + 0.01 * (k % 3)] for k, row in enumerate(rows)]
        vif = fit_stats.inflation(fit_stats.Blocks(rows, y, 16))
        self.assertGreater(vif[3], 50)
        self.assertLess(vif[2], 50)

    def test_lag_search_finds_shift(self):
        costs = [0.0, 31.0]
        rows, y = synthetic(costs, windows=400)
        shift = 3
        full = [0.0] * (len(rows) + shift)
        for k, value in enumerate(y):
            full[k + shift] = value  # the counter records events 3 windows later
        lag = fit_stats.best_lag(rows, full, list(range(len(rows))), 8, nonneg=False)
        self.assertEqual(lag, shift)

    def test_cross_validation_predicts_clean_data(self):
        rows, y = synthetic([0.0, 16.0, 240.0], noise=0.01)
        held_out = fit_stats.cross_validate(fit_stats.Blocks(rows, y, 16), 5, nonneg=False)
        self.assertLess(held_out, 0.05)


if __name__ == "__main__":
    unittest.main(verbosity=2)
