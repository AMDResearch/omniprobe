"""Uncertainty and validation for counter_fit.py's least-squares fit.

The fit solves Y = A.X over SPM windows. Windows close in time are correlated
(an SPM sample is spread over the windows its interval overlaps, and a counter
can lag the instruction that causes it), so the statistics below work on
contiguous *blocks* of windows rather than single windows:

* Block bootstrap: resample blocks with replacement, refit, and take the
  2.5th/97.5th percentiles of each X as its 95% interval.
* Blocked cross-validation: split the blocks into contiguous folds, fit
  on all folds but one and predict Y in the held-out fold. The held-out
  unexplained share shows whether the per-line values *predict* counter
  activity they were not fitted to, rather than just absorbing noise.
* Non-negative fit: Lawson-Hanson, for counters that cannot be negative.
* Lag search: shift the counter series by whole windows against the markers
  and keep the shift with the lowest residual (an event can be counted later
  than the instruction that causes it, and counters sampled in different
  parts of the GPU can be stamped with different delays).

Everything works on per-block sufficient statistics (A^T A, A^T y, y^T y), so
a resample or a fold costs a few small matrix sums, not a pass over the data.
Pure Python: the number of columns is small.
"""

from __future__ import annotations

import random


class Blocks:
    """Per-block sums for the normal equations of rows (A) and y."""

    def __init__(self, rows: list[list[float]], y: list[float], block: int):
        p = len(rows[0]) if rows else 0
        self.p = p
        self.gram: list[list[float]] = []  # flattened p*p A^T A per block
        self.aty: list[list[float]] = []  # A^T y per block
        self.yty: list[float] = []  # y^T y per block
        for start in range(0, len(rows), block):
            g = [0.0] * (p * p)
            h = [0.0] * p
            q = 0.0
            for row, value in zip(rows[start : start + block], y[start : start + block]):
                nz = [(i, a) for i, a in enumerate(row) if a]
                for i, a in nz:
                    h[i] += a * value
                    base = i * p
                    for j, b in nz:
                        g[base + j] += a * b
                q += value * value
            self.gram.append(g)
            self.aty.append(h)
            self.yty.append(q)

    def __len__(self) -> int:
        return len(self.gram)

    def total(self, picks) -> tuple[list[float], list[float], float]:
        p = self.p
        g = [0.0] * (p * p)
        h = [0.0] * p
        q = 0.0
        for b in picks:
            gb, hb = self.gram[b], self.aty[b]
            for i in range(p * p):
                g[i] += gb[i]
            for i in range(p):
                h[i] += hb[i]
            q += self.yty[b]
        return g, h, q


def solve(g: list[float], h: list[float], p: int, active=None) -> list[float] | None:
    """Solve (A^T A) x = A^T y restricted to the columns in `active` (all by default).
    Returns None when the system is singular."""
    cols = list(range(p)) if active is None else sorted(active)
    k = len(cols)
    m = [[g[cols[i] * p + cols[j]] for j in range(k)] + [h[cols[i]]] for i in range(k)]
    for c in range(k):
        pivot = max(range(c, k), key=lambda i: abs(m[i][c]))
        if abs(m[pivot][c]) < 1e-12 * max(1.0, abs(m[c][c])):
            return None
        m[c], m[pivot] = m[pivot], m[c]
        for i in range(k):
            if i != c and m[i][c]:
                factor = m[i][c] / m[c][c]
                row_i, row_c = m[i], m[c]
                for j in range(c, k + 1):
                    row_i[j] -= factor * row_c[j]
    x = [0.0] * p
    for i, c in enumerate(cols):
        x[c] = m[i][k] / m[i][i]
    return x


def nnls(g: list[float], h: list[float], p: int) -> list[float] | None:
    """Lawson-Hanson non-negative least squares on the normal equations."""
    x = [0.0] * p
    active: set[int] = set()  # columns free to be positive
    for _ in range(3 * p + 10):
        # Gradient of -|Ax - y|^2 / 2: w = A^T y - A^T A x.
        w = [h[i] - sum(g[i * p + j] * x[j] for j in range(p)) for i in range(p)]
        candidates = [i for i in range(p) if i not in active and w[i] > 1e-9 * (abs(h[i]) + 1)]
        if not candidates:
            return x
        active.add(max(candidates, key=lambda i: w[i]))
        while True:
            z = solve(g, h, p, active)
            if z is None:
                return None
            if all(z[i] > 0 for i in active):
                x = z
                break
            # Step from x towards z until the first active value reaches zero.
            alpha = min(
                x[i] / (x[i] - z[i]) for i in active if z[i] <= 0 and x[i] - z[i] != 0
            ) if any(z[i] <= 0 and x[i] != z[i] for i in active) else 0.0
            x = [x[i] + alpha * (z[i] - x[i]) for i in range(p)]
            active = {i for i in active if x[i] > 1e-12}
            if not active:
                break
    return x


def residual_sq(g, h, q, x, p) -> float:
    """|A x - y|^2 from the sufficient statistics."""
    xgx = sum(x[i] * g[i * p + j] * x[j] for i in range(p) if x[i] for j in range(p) if x[j])
    return max(0.0, q - 2 * sum(a * b for a, b in zip(x, h)) + xgx)


def fit(blocks: Blocks, picks, nonneg: bool) -> list[float] | None:
    g, h, _ = blocks.total(picks)
    return nnls(g, h, blocks.p) if nonneg else solve(g, h, blocks.p)


def bootstrap(blocks: Blocks, resamples: int, nonneg: bool, seed: int = 1):
    """95% intervals per column from a block bootstrap; None where the refit failed."""
    rng = random.Random(seed)
    n = len(blocks)
    draws = []
    for _ in range(resamples):
        x = fit(blocks, [rng.randrange(n) for _ in range(n)], nonneg)
        if x is not None:
            draws.append(x)
    if len(draws) < max(10, resamples // 2):
        return None
    intervals = []
    for i in range(blocks.p):
        values = sorted(d[i] for d in draws)
        lo = values[int(0.025 * (len(values) - 1))]
        hi = values[int(0.975 * (len(values) - 1))]
        intervals.append((lo, hi))
    return intervals


def cross_validate(blocks: Blocks, folds: int, nonneg: bool) -> float | None:
    """Held-out unexplained share |y - A x| / |y| over contiguous folds."""
    n = len(blocks)
    if n < 2 * folds:
        return None
    err = norm = 0.0
    for f in range(folds):
        held = range(f * n // folds, (f + 1) * n // folds)
        held_set = set(held)
        x = fit(blocks, [b for b in range(n) if b not in held_set], nonneg)
        if x is None:
            return None
        g, h, q = blocks.total(held)
        err += residual_sq(g, h, q, x, blocks.p)
        norm += q
    return (err / norm) ** 0.5 if norm else None


def inflation(blocks: Blocks) -> list[float] | None:
    """Variance inflation factor per column: 1 / (1 - R^2) of regressing the
    column on all the others (uncentred). Large values mean the column is close
    to a combination of other columns (e.g. dispatcher code that runs once per
    task body), so its value cannot be told apart from theirs."""
    p = blocks.p
    g, _, _ = blocks.total(range(len(blocks)))
    out = []
    for j in range(p):
        e = [0.0] * p
        e[j] = 1.0
        col = solve(g, e, p)  # column j of (A^T A)^-1
        if col is None:
            return None
        out.append(col[j] * g[j * p + j])
    return out


def best_lag(rows, Y_full, used, max_lag: int, nonneg: bool):
    """Shift of the counter series (in windows) with the lowest residual.

    Row k of the fit is window used[k]; with lag L it is matched with counter
    window used[k] + L (L > 0: the counter records events after the marker)."""
    best = None
    p = len(rows[0])
    windows = len(Y_full)
    for lag in range(-max_lag, max_lag + 1):
        y = [Y_full[k + lag] if 0 <= k + lag < windows else 0.0 for k in used]
        blocks = Blocks(rows, y, len(rows))
        g, h, q = blocks.total([0])
        x = nnls(g, h, p) if nonneg else solve(g, h, p)
        if x is None or not q:
            continue
        r = (residual_sq(g, h, q, x, p) / q) ** 0.5
        if best is None or r < best[0]:
            best = (r, lag)
    return best[1] if best else 0
