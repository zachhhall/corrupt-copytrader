"""
Quant math for 0DTE options: Black-Scholes-Merton pricing, greeks, implied-vol
solver, delta->strike inversion, realized-volatility estimators, put-call parity
forward, and fractional-Kelly position sizing.

Time convention: T is in years of TRADING time, 1 year = 252 days x 390 minutes.
A 0DTE option with m minutes left has T = m / MIN_PER_YEAR.
"""

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import ndtr, ndtri

MIN_PER_YEAR = 252 * 390
SQRT_2PI = math.sqrt(2 * math.pi)


def _pdf(x):
    return math.exp(-0.5 * x * x) / SQRT_2PI


def _d1d2(S, K, T, r, q, sigma):
    vt = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / vt
    return d1, d1 - vt


def bs_price(S, K, T, sigma, cp, r=0.0, q=0.0):
    """Black-Scholes-Merton price. cp = 'C' or 'P'."""
    if T <= 0 or sigma <= 0:
        return max(0.0, S - K) if cp == "C" else max(0.0, K - S)
    d1, d2 = _d1d2(S, K, T, r, q, sigma)
    df_r, df_q = math.exp(-r * T), math.exp(-q * T)
    if cp == "C":
        return S * df_q * ndtr(d1) - K * df_r * ndtr(d2)
    return K * df_r * ndtr(-d2) - S * df_q * ndtr(-d1)


@dataclass
class Greeks:
    price: float
    delta: float
    gamma: float
    theta_min: float  # $ per share per trading minute (negative for long)
    vega: float       # $ per share per 1.00 (100 vol pts) change in sigma


def bs_greeks(S, K, T, sigma, cp, r=0.0, q=0.0) -> Greeks:
    T = max(T, 1e-9)
    d1, d2 = _d1d2(S, K, T, r, q, sigma)
    df_r, df_q = math.exp(-r * T), math.exp(-q * T)
    sqT = math.sqrt(T)
    pdf = _pdf(d1)
    price = bs_price(S, K, T, sigma, cp, r, q)
    gamma = df_q * pdf / (S * sigma * sqT)
    vega = S * df_q * pdf * sqT
    if cp == "C":
        delta = df_q * ndtr(d1)
        theta = (-S * df_q * pdf * sigma / (2 * sqT)
                 - r * K * df_r * ndtr(d2) + q * S * df_q * ndtr(d1))
    else:
        delta = -df_q * ndtr(-d1)
        theta = (-S * df_q * pdf * sigma / (2 * sqT)
                 + r * K * df_r * ndtr(-d2) - q * S * df_q * ndtr(-d1))
    return Greeks(price, delta, gamma, theta / MIN_PER_YEAR, vega)


def implied_vol(price, S, K, T, cp, r=0.0, q=0.0, lo=1e-4, hi=5.0, tol=1e-7):
    """Implied vol by safeguarded Newton (falls back to bisection). None if no solution."""
    intrinsic = max(0.0, S - K) if cp == "C" else max(0.0, K - S)
    if T <= 0 or price <= intrinsic + 1e-10:
        return None
    if price >= (S if cp == "C" else K):
        return None
    sigma = 0.2
    for _ in range(100):
        p = bs_price(S, K, T, sigma, cp, r, q)
        diff = p - price
        if abs(diff) < tol:
            return sigma
        if diff > 0:
            hi = sigma
        else:
            lo = sigma
        d1, _ = _d1d2(S, K, T, r, q, sigma)
        vega = S * math.exp(-q * T) * _pdf(d1) * math.sqrt(T)
        step = diff / vega if vega > 1e-12 else None
        new = sigma - step if step is not None else None
        sigma = new if new is not None and lo < new < hi else 0.5 * (lo + hi)
    return sigma


def strike_for_delta(S, T, sigma, target_delta, cp, r=0.0, q=0.0):
    """Analytic inverse of BS delta -> strike. target_delta is positive for both."""
    T = max(T, 1e-9)
    a = target_delta * math.exp(q * T)
    a = min(max(a, 1e-6), 1 - 1e-6)
    d1 = ndtri(a) if cp == "C" else -ndtri(a)
    return S * math.exp(-d1 * sigma * math.sqrt(T) + (r - q + 0.5 * sigma ** 2) * T)


def parity_forward(call_mid, put_mid, K, T, r=0.0):
    """Implied forward/underlying from put-call parity: F = K + (C - P) * e^{rT}."""
    return K + (call_mid - put_mid) * math.exp(r * T)


# ---------------------------------------------------------------------------
# Realized volatility estimators (annualized, trading-minute basis)
# ---------------------------------------------------------------------------
def rv_close_to_close(closes: np.ndarray) -> float:
    r = np.diff(np.log(closes))
    return float(np.sqrt(np.mean(r ** 2) * MIN_PER_YEAR)) if len(r) else float("nan")


def rv_parkinson(high: np.ndarray, low: np.ndarray) -> float:
    hl = np.log(high / low) ** 2
    return float(np.sqrt(hl.mean() / (4 * math.log(2)) * MIN_PER_YEAR))


def rv_garman_klass(o, h, l, c) -> float:
    """Garman-Klass: ~7x more efficient than close-to-close."""
    hl = np.log(h / l) ** 2
    co = np.log(c / o) ** 2
    var = 0.5 * hl - (2 * math.log(2) - 1) * co
    return float(np.sqrt(max(var.mean(), 0.0) * MIN_PER_YEAR))


def ewma_vol(closes: np.ndarray, lam=0.97) -> float:
    """RiskMetrics-style EWMA volatility of 1-minute returns, annualized."""
    r = np.diff(np.log(closes))
    if len(r) == 0:
        return float("nan")
    w = lam ** np.arange(len(r))[::-1]
    return float(np.sqrt((w * r ** 2).sum() / w.sum() * MIN_PER_YEAR))


# ---------------------------------------------------------------------------
# Edge & sizing
# ---------------------------------------------------------------------------
def expected_option_pnl(g: Greeks, move: float, minutes: float, sign: int) -> float:
    """2nd-order Taylor P&L of the option for an underlying move of sign*move
    over `minutes`: delta*dS + 0.5*gamma*dS^2 + theta*dt (per share)."""
    dS = sign * move
    return g.delta * dS + 0.5 * g.gamma * dS * dS + g.theta_min * minutes


def kelly_fraction(win_rate, avg_win, avg_loss, fraction=0.25, cap=0.05):
    """Fractional Kelly: f* = p - (1-p)/b, b = avg_win/avg_loss. Scaled and capped."""
    if avg_loss <= 0 or avg_win <= 0:
        return 0.0
    b = avg_win / avg_loss
    f = win_rate - (1 - win_rate) / b
    return float(min(max(f * fraction, 0.0), cap))
