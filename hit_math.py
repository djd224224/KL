"""hit_math.py -- closed-form touch probabilities for the Pyth "hit" family (hit_fair.py).

A price X = log(S) is a Brownian motion in VARIANCE time: total variance V over the horizon
(sigma_daily^2 x the trading days left) and total log drift m over it (the price drift less
V/2). Two shapes:

  one_touch(x, V, m)        P(X reaches x above its start within V): the when-hit ladders
                            ("any one-minute close at least $90 before May 1"). Exact for a
                            drift proportional to the variance clock:
                              N((m - x)/sqrt V) + exp(2 nu x) N((-x - m)/sqrt V),  nu = m / V
  race_first(a, b, V, m)    P(X falls a below its start BEFORE it rises b above it, within V):
                            the "which price is hit first" races. Neither hit = No, so this
                            is exactly the YES probability of "hit the LOWER price first".
                            Girsanov on the driftless exit-at-the-bottom density of an
                            interval [0, w], w = a + b, started at a:
                              e^(-nu a) (pi / w^2) sum_n n sin(n pi a / w) (1 - e^(-l_n V)) / l_n
                            with l_n = nu^2/2 + n^2 pi^2 / (2 w^2); written as the infinite
                            horizon's closed form less the series' e^(-l_n V) tail, which
                            converges fast once V is a few % of w^2.

With no price drift (the martingale, m = -V/2) the infinite-horizon race is (U - S)/(U - L)
exactly, whatever the vol: the races hang on the spot, not the vol.

Monitoring is continuous here; the contracts look at one-minute closes, a barrier shift of
~0.58 sigma_1min (Broadie-Glasserman) -- 0.02% on gold, inside the rounding of the strikes.
"""
from __future__ import annotations

import math
from typing import Optional

import numpy as np

SQRT2 = math.sqrt(2.0)


def ncdf(z: float) -> float:
    return 0.5 * math.erfc(-z / SQRT2)


def one_touch(x: float, V: float, m: float = 0.0) -> float:
    """P(sup_{v<=V} X_v >= x) for X_0 = 0, unit variance per variance-unit, total drift m
    over the total variance V (drift per unit variance nu = m / V). x <= 0: 1."""
    if x <= 0.0:
        return 1.0
    if V <= 0.0:
        return 0.0
    s = math.sqrt(V)
    nu = m / V
    e = 2.0 * nu * x
    t1 = ncdf((m - x) / s)
    # e^(2 nu x) N((-x - m)/s): the exp can overflow where the normal is ~0; do it in logs
    z2 = (-x - m) / s
    if z2 < -37.0:
        t2 = 0.0
    else:
        lt = e + math.log(max(ncdf(z2), 1e-300))
        t2 = math.exp(lt) if lt < 700 else float("inf")
    return float(min(1.0, max(0.0, t1 + t2)))


_GL_X, _GL_W = np.polynomial.legendre.leggauss(64)


def one_touch_step(x: float, V1: float, m1: float, c: float, V2: float, m2: float) -> float:
    """P(X reaches x above its start) when X is a Brownian motion over variance V1 (drift m1),
    then steps by a KNOWN c at once, then runs on over V2 (drift m2): an index that rolls into
    the next futures contract on a date known in advance (c = log(next / current), negative in
    backwardation). Exact: the first leg's touch, plus the density of ending the leg at y
    untouched, n((y - m1)/s1)/s1 x (1 - e^(-2 x (x - y) / V1)), times the second leg's touch
    from y + c. Gauss-Legendre, split at y = x - c (from where the step itself touches)."""
    if x <= 0.0:
        return 1.0
    if V1 <= 0.0:
        return one_touch(x - c, V2, m2)
    s1 = math.sqrt(V1)
    tot = one_touch(x, V1, m1)
    lo, hi = min(m1 - 8.0 * s1, x - 1e-12), x
    cuts = [lo, hi] if not lo < x - c < hi else [lo, x - c, hi]
    k = 1.0 / (s1 * math.sqrt(2.0 * math.pi))
    for a, b in zip(cuts, cuts[1:]):
        h, mid = (b - a) / 2.0, (a + b) / 2.0
        for u, w in zip(_GL_X, _GL_W):
            y = mid + h * float(u)
            z = (y - m1) / s1
            f = k * math.exp(-0.5 * z * z) * -math.expm1(-2.0 * x * (x - y) / V1)
            if f > 1e-14:
                tot += h * float(w) * f * one_touch(x - y - c, V2, m2)
    return float(min(1.0, max(0.0, tot)))


def race_first_inf(a: float, b: float, nu: float) -> float:
    """Infinite-horizon P(hit -a before +b) for a BM with drift nu per unit variance."""
    if a <= 0.0:
        return 1.0
    if b <= 0.0:
        return 0.0
    if abs(nu) < 1e-12:
        return b / (a + b)
    k = 2.0 * nu
    # (1 - e^{-k b}) / (e^{k a} - e^{-k b}), stably
    num = -math.expm1(-k * b)
    den = math.expm1(k * a) - math.expm1(-k * b)
    if den == 0.0:
        return b / (a + b)
    return float(min(1.0, max(0.0, num / den)))


def race_first(a: float, b: float, V: float, m: float = 0.0, n_terms: int = 2000) -> float:
    """P(X hits -a before +b within total variance V), X_0 = 0, total drift m (nu = m / V).
    a, b > 0 are the log distances to the lower / upper prices."""
    if a <= 0.0:
        return 1.0
    if b <= 0.0 or V <= 0.0:
        return 0.0
    nu = m / V
    w = a + b
    p_inf = race_first_inf(a, b, nu)
    n = np.arange(1, n_terms + 1, dtype=float)
    lam = nu * nu / 2.0 + (n * n * math.pi * math.pi) / (2.0 * w * w)
    decay = np.exp(-lam * V)
    if decay[0] < 1e-14:
        return p_inf
    terms = n * np.sin(n * math.pi * a / w) * decay / lam
    tail = math.exp(-nu * a) * (math.pi / (w * w)) * float(terms.sum())
    return float(min(1.0, max(0.0, p_inf - tail)))


def race_neither(a: float, b: float, V: float, m: float = 0.0) -> float:
    """P(neither price within V) = 1 - P(lower first) - P(upper first) (the upper's by
    reflection: X -> -X swaps the barriers and the drift's sign)."""
    if a <= 0.0 or b <= 0.0:
        return 0.0
    return max(0.0, 1.0 - race_first(a, b, V, m) - race_first(b, a, V, -m))


def horizon_var(sig_now: float, sig_lr: Optional[float], days: float, tau_days: float) -> float:
    """Total variance over `days` trading days when the daily vol mean-reverts from sig_now
    toward sig_lr with time constant tau_days (an exponential variance term structure):
    V = days * (lr^2 + (now^2 - lr^2) * (1 - e^{-T/tau}) / (T/tau)). No sig_lr or tau <= 0:
    flat at sig_now."""
    if days <= 0.0:
        return 0.0
    if sig_lr is None or tau_days <= 0.0:
        return sig_now * sig_now * days
    r = days / tau_days
    f = (1.0 - math.exp(-r)) / r if r > 1e-9 else 1.0
    return days * (sig_lr * sig_lr + (sig_now * sig_now - sig_lr * sig_lr) * f)
