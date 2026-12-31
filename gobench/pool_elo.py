"""Estimate Elo against an equally weighted, fixed pool with a small game budget.

A global hypothesis describes a response curve. Each opponent also gets its
own persistent beta-distributed score probability around that curve. Neither
the likelihood nor the target requires the realised probabilities to be ordered.
"""

from __future__ import annotations

import math

import numpy as np

SCALE = math.log(10) / 400
GAMES_PER_OPPONENT = 1_000_000


def logistic(elo):
    return 1 / (1 + np.exp(np.clip(-SCALE * elo, -700, 700)))


class Ladder:
    """Invert GoBench's two-stage, fixed-opponent score equation once per pool."""

    def __init__(self, ratings, baselines, nodes, coefficients, prior):
        self.ratings = np.asarray(ratings, dtype=float)
        self.baselines = np.asarray(baselines, dtype=float)
        self.nodes = np.asarray(nodes, dtype=float)
        self.coefficients = np.asarray(coefficients, dtype=float)
        self.prior = tuple(prior)
        mu, sd = self.prior
        if (
            self.ratings.ndim != 1
            or not self.ratings.size
            or self.baselines.shape != self.ratings.shape
            or self.nodes.ndim != 1
            or not self.nodes.size
            or self.nodes.shape != self.coefficients.shape
            or np.any(np.diff(self.nodes) <= 0)
            or sd <= 0
            or not all(
                np.isfinite(x).all()
                for x in (
                    self.ratings,
                    self.baselines,
                    self.nodes,
                    self.coefficients,
                    self.prior,
                )
            )
        ):
            raise ValueError("invalid pool Elo reference")
        # The tiny prior term gives finite answers even for all wins or losses.
        self.penalty = 1 / (sd**2 * SCALE * GAMES_PER_OPPONENT * len(ratings))
        lo, hi = min(self.baselines.min(), mu), max(self.baselines.max(), mu)
        grid = np.arange(lo - 6000, hi + 6002, 2.0)
        scores = logistic(grid[:, None] - self.baselines).mean(1)
        scores += (grid - mu) * self.penalty
        self.score_grid = np.r_[0.0, scores[(scores > 0) & (scores < 1)], 1.0]
        self.base_grid = np.interp(self.score_grid, scores, grid)
        # Hold the color function at the no-color solution, as fit_free_ratings
        # does. Then solve the color-adjusted equation for the same total score.
        adv = self.advantage(self.base_grid[:, None])
        lower = np.full_like(self.base_grid, grid[0])
        upper = np.full_like(self.base_grid, grid[-1])
        for _ in range(26):
            middle = (lower + upper) / 2
            value = self.expected(middle[:, None], adv).mean(1)
            below = value + (middle - mu) * self.penalty < self.score_grid
            lower = np.where(below, middle, lower)
            upper = np.where(below, upper, middle)
        self.elo_grid = (lower + upper) / 2
        self.derivative = np.gradient(self.elo_grid, self.score_grid)

    def advantage(self, baseline):
        return np.interp((baseline + self.baselines) / 2, self.nodes, self.coefficients)

    def expected(self, rating, advantage):
        delta = rating - self.ratings
        return (logistic(delta + advantage) + logistic(delta - advantage)) / 2

    def elo(self, mean_score):
        """Mean score is over opponents, with half the games in each color."""
        return np.interp(mean_score, self.score_grid, self.elo_grid)


# Design prior, not fitted ratings of any particular model. Each row is
# (probability, slope, upset floor, loss floor, beta concentration, band). A lower
# concentration permits larger and more frequent opponent-specific reversals.
_CURVES = (
    (0.25, 1.00, 0.00, 0.00, 100.0, 0),
    (0.14, 1.00, 0.00, 0.00, 4.0, 0),
    (0.15, 0.75, 0.00, 0.00, 12.0, 0),
    (0.10, 0.50, 0.00, 0.00, 8.0, 0),
    (0.03, 0.30, 0.00, 0.00, 5.0, 0),
    (0.04, 1.30, 0.00, 0.00, 14.0, 0),
    (0.07, 0.90, 0.00, 0.08, 8.0, 0),
    (0.04, 0.90, 0.06, 0.00, 8.0, 0),
    (0.06, 0.85, 0.05, 0.05, 6.0, 0),
    (0.06, 1.00, 0.00, 0.00, 9.0, 1),
    (0.06, 1.00, 0.00, 0.00, 9.0, -1),
)

# V2 puts more probability on smooth, close-to-Elo response curves while
# retaining asymmetric upsets, persistent style effects and local reversals.
_CURVES_V2 = (
    (0.53, 1.00, 0.00, 0.00, 90.0, 0),
    (0.15, 0.96, 0.00, 0.00, 3.0, 0),
    (0.12, 0.79, 0.00, 0.00, 19.0, 0),
    (0.05, 0.52, 0.00, 0.00, 13.0, 0),
    (0.01, 0.32, 0.00, 0.00, 6.0, 0),
    (0.01, 1.24, 0.00, 0.00, 22.0, 0),
    (0.022, 1.00, 0.00, 0.08, 10.0, 0),
    (0.018, 1.00, 0.06, 0.00, 10.0, 0),
    (0.02, 0.58, 0.03, 0.03, 5.0, 0),
    (0.06, 1.00, 0.00, 0.00, 15.0, 1),
    (0.01, 1.00, 0.00, 0.00, 10.0, -1),
)


def _pair_prediction(mean, precision):
    """P(0, 1, 2 points) and the associated change in each local mean."""
    both = mean * (mean * precision + 1) / (precision + 1)
    split = 2 * (mean - both)
    mass = np.stack([1 - split - both, split, both], axis=-1)
    delta = (np.arange(3) - 2 * mean[..., None]) / (precision[..., None] + 2)
    return mass, mass * delta


class ProfileModel:
    """Precompute response hypotheses for a ladder shared by many simulations."""

    def __init__(self, ladder, *, version=1):
        if version not in (1, 2):
            raise ValueError("unknown pool Elo version")
        self.version = version
        self.ladder = ladder
        ratings = ladder.ratings
        mu, sd = ladder.prior
        # The grid encloses the whole ladder. Only the generic configured prior
        # enters here. No rating of the tested player is required.
        low = math.floor((ratings.min() - 500 - mu) / 50)
        high = math.ceil((ratings.max() + 500 - mu) / 50)
        levels = mu + 50 * np.unique(np.append(np.arange(low, high + 1), 0))
        if version == 2:
            # Broaden the placement prior inside the calibrated range. Beyond
            # the endpoints, evidence about strength becomes sparse.
            outside = levels - np.clip(levels, ratings.min(), ratings.max())
            penalty = ((levels - mu) / (sd * 1.35)) ** 2 + (outside / 220) ** 2
        else:
            penalty = ((levels - mu) / sd) ** 2
        density = np.exp(-0.5 * penalty)
        density /= density.sum()
        curves = _CURVES if version == 1 else _CURVES_V2
        mix, slope, floor, loss, concentration, band = np.asarray(curves).T
        self.weights = np.outer(mix, density).ravel()
        self.precision = np.repeat(concentration, len(levels))
        level = np.tile(levels, len(mix))[:, None]
        delta = (level - ratings) * np.repeat(slope, len(levels))[:, None]
        # Some policies have a persistent weakness or advantage across an
        # entire band of opponents. Allow a local reversal in either direction.
        direction = np.repeat(band, len(levels))[:, None]
        delta -= direction * 650 * np.exp(-0.5 * ((delta - direction * 450) / 180) ** 2)
        adv = ladder.advantage(level)
        raw = (logistic(delta + adv) + logistic(delta - adv)) / 2
        self.means = np.clip(
            np.repeat(floor, len(levels))[:, None]
            + np.repeat(1 - floor - loss, len(levels))[:, None] * raw,
            1e-8,
            1 - 1e-8,
        )
        self.start_score = self.means.mean(1)
        mass, correction = _pair_prediction(self.means, self.precision[:, None])
        self.predictions = mass.reshape(len(level), -1)
        self.corrections = correction.reshape(len(level), -1)

    def start(self, batch=1):
        return Posterior(self, batch)


class Posterior:
    """One row per independent run. Observations are always color-swapped pairs."""

    def __init__(self, model, batch):
        self.model = model
        self.batch = batch
        self.size = model.means.shape[1]
        self.rows = np.arange(batch)
        self.weights = np.tile(model.weights, (batch, 1))
        self.score = np.tile(model.start_score, (batch, 1))
        self.games = np.zeros((batch, self.size), dtype=int)
        self.points = np.zeros((batch, self.size))

    def _local(self, rows, opponents):
        precision = self.model.precision
        total = precision + self.games[rows, opponents, None]
        prior = self.model.means[:, opponents].T
        mean = (precision * prior + self.points[rows, opponents, None]) / total
        return mean, total

    def observe(self, opponents, points):
        """Update from 0 to 2 points, with draws contributing half a win."""
        idx = np.broadcast_to(np.asarray(opponents), (self.batch,))
        y = np.broadcast_to(np.asarray(points, dtype=float), (self.batch,))
        if (
            idx.dtype.kind not in "iu"
            or np.any((idx < 0) | (idx >= self.size))
            or not np.isin(y, [0, 0.5, 1, 1.5, 2]).all()
        ):
            raise ValueError("expected an opponent index and a valid pair score")
        mean, total = self._local(self.rows, idx)
        alpha, beta = mean * total, (1 - mean) * total
        # Ratio of beta functions. The binomial coefficient cancels across
        # hypotheses. Use fractional counts for draws, just like GoBench Elo.
        yy = y[:, None]
        likelihood = np.where(
            yy == 2,
            alpha * (alpha + 1),
            np.where(yy == 0, beta * (beta + 1), alpha * beta),
        ) / (total * (total + 1))
        fractional = (y % 1) != 0
        if fractional.any():
            a, b, s = alpha[fractional], beta[fractional], yy[fractional]
            lg = np.vectorize(math.lgamma, otypes=[float])
            likelihood[fractional] = np.exp(
                lg(a + s) - lg(a) + lg(b + 2 - s) - lg(b)
            ) / (total[fractional] * (total[fractional] + 1))
        self.weights *= likelihood
        self.weights /= self.weights.sum(axis=1, keepdims=True)
        self.score += (yy - 2 * mean) / ((total + 2) * self.size)
        self.games[self.rows, idx] += 2
        self.points[self.rows, idx] += y

    def estimate(self):
        """Posterior mean of the full-pool Elo of each smoothed score profile."""
        return (self.weights * self.model.ladder.elo(self.score)).sum(1)

    def expected_scores(self):
        """Predict points per game against each opponent, averaged over colors."""
        result = self.weights @ self.model.means
        rows, opp = np.nonzero(self.games)
        if rows.size:
            mean, _ = self._local(rows, opp)
            result[rows, opp] = (self.weights[rows] * mean).sum(1)
        return result

    def gains(self):
        """Select by one-step reduction in expected squared full-pool Elo error.

        For outcome y, gain is P(y) times the squared shift in expected Elo.
        Integrate over the global hypotheses and the opponent's latent score.
        Linearize only the change in a single opponent's 1/M contribution.
        V2 also discounts repeat and increasingly one-sided matches.
        """
        model = self.model
        ladder = model.ladder
        elo = ladder.elo(self.score)
        centered = self.weights * (elo - (self.weights * elo).sum(1, keepdims=True))
        gradient = np.interp(self.score, ladder.score_grid, ladder.derivative)
        local = self.weights * gradient / self.size
        prob = self.weights @ model.predictions
        shift = centered @ model.predictions + local @ model.corrections
        prob = prob.reshape(self.batch, self.size, 3)
        shift = shift.reshape(self.batch, self.size, 3)
        # Only previously visited opponents have a different local posterior.
        rows, opp = np.nonzero(self.games)
        if rows.size:
            mean, total = self._local(rows, opp)
            mass, correction = _pair_prediction(mean, total)
            prob[rows, opp] = np.einsum("ig,igy->iy", self.weights[rows], mass)
            shift[rows, opp] = np.einsum(
                "ig,igy->iy", centered[rows], mass
            ) + np.einsum("ig,igy->iy", local[rows], correction)
        gain = (shift**2 / np.maximum(prob, 1e-20)).sum(2)
        if model.version == 2:
            elapsed = self.games.sum(1, keepdims=True)
            # Leave the opening probes alone. Once placed, keep collecting
            # evidence near the transition between wins and losses.
            gain /= np.where(elapsed >= 4, 1 + 0.025 * self.games, 1.0)
            p = self.expected_scores()
            balance = np.maximum(4 * p * (1 - p), 1e-3) ** 0.2
            gain *= np.where(elapsed >= 8, balance, 1.0)
        return gain

    def next_opponent(self):
        return self.gains().argmax(axis=1)
