"""Adaptive placement on a calibrated Elo ladder, with no subject-specific prior."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from gobench.pool_elo import SCALE, logistic


@dataclass(frozen=True)
class Policy:
    prior: str
    discrimination: float
    rematch: float


def local_responses(ratings, advantage, totals, scores):
    """Regularized local intercept and slope corrections for each opponent.

    Each matrix row is a Black player and each column a White player.
    Combine games in both colors from the perspective of each opponent's
    challengers. A positive slope correction means sharper discrimination.
    """
    gap = ratings[:, None] - ratings
    x = SCALE * gap
    p = logistic(gap + advantage)
    # One penalized logistic regression step around the historical Elo fit.
    # Distant games tell us less about the local shape near even odds.
    kernel = np.exp(-0.5 * (gap / 330.0) ** 2)
    residual = (scores - totals * p) * kernel
    weight = totals * p * (1 - p) * kernel
    residual = residual - residual.T
    weight = weight + weight.T
    a = weight.sum(0) + 100.0
    b = (weight * x).sum(0)
    c = (weight * x * x).sum(0) + 100.0
    u = residual.sum(0)
    v = (residual * x).sum(0)
    denom = a * c - b * b
    return np.clip((c * u - b * v) / denom, -0.30, 0.30), np.clip(
        (a * v - b * u) / denom, -0.30, 0.30
    )


class Placement:
    """A discrete likelihood over strength, shared across possible schedules."""

    def __init__(self, ratings, color, offsets, slopes, population, prior):
        self.ratings = np.asarray(ratings)
        self.color = np.asarray(color)
        self.offsets = np.asarray(offsets)
        self.slopes = np.asarray(slopes)
        mu, sd = prior
        population = np.asarray(population)
        low, high = min(0.0, population.min()), max(0.0, population.max())
        self.levels = (
            np.arange(
                math.floor((min(mu, low) - 1000) / 25),
                math.ceil((max(mu, high) + 1000) / 25) + 1,
            )
            * 25.0
        )
        level = self.levels
        outside = level - np.clip(level, low, high)
        self.priors = {
            "normal": -0.5 * ((level - mu) / sd) ** 2,
            "broad": -0.5 * (outside / 160.0) ** 2,
            "density": np.log(
                np.exp(-0.5 * ((level[:, None] - population) / 225.0) ** 2).mean(1)
            ),
        }
        self.logprob = self._likelihood(0)
        self.adjusted = self._likelihood(1)

    def _likelihood(self, correction):
        # A color-swapped pair is summarized by its total points when the
        # color offset is fixed. Terms independent of strength cancel.
        x = (self.levels - self.ratings[:, None]) * SCALE
        x = (
            x * (1 + correction * self.slopes[:, None])
            + correction * self.offsets[:, None]
        )
        color = self.color[:, None] * SCALE
        norm = np.logaddexp(0, x + color) + np.logaddexp(0, x - color)
        return np.arange(5)[:, None, None] * 0.5 * x - norm

    def mean(self, logp):
        weights = np.exp(logp - logp.max(-1, keepdims=True))
        return (weights @ self.levels) / weights.sum(-1)

    def gains(self, centers, visits, discrimination, rematch):
        # Maximize local paired Fisher information. Vary how much to trust
        # each opponent's historical slope, with diminishing returns on repeats.
        x = centers[:, None] - self.ratings
        b, w = logistic(x + self.color), logistic(x - self.color)
        information = b * (1 - b) + w * (1 - w)
        return (
            information * (1 + self.slopes) ** discrimination / (1 + rematch * visits)
        )
