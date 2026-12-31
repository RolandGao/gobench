# Full-pool Elo for Track 1

Give every eligible opponent equal weight. A player that drops games to
one particular weak bot can still do well against a stronger one. The
question is what rating that player would earn over the entire roster.

## Target

Freeze the eligible roster, historical opponent ratings, no-color baseline
ratings and Black advantage curve before the first pair. For each opponent
take the player's expected points per game as Black and as White. A win
earns one point and a draw earns half a point. Average over both colors and
then over all opponents.

The target is the player's GoBench rating fitted to those **expected
results for one million games per opponent**, split evenly by color. Only
the tested player's rating is fitted. This is a deterministic target for a
given roster and behavior profile. A literal million-game experiment would
still have a small amount of sampling noise.

For fixed opponents, GoBench's logistic fit depends on the player's total
points and its schedule. At equal exposure the total points are determined
by the single average above. [Ladder](../gobench/pool_elo.py) inverts that
relationship numerically in two steps. It fits a no-color baseline, evaluates
the Black advantage at the average baseline of each pairing, then fits the
color-adjusted Elo. The usual prior has negligible weight at this scale but
keeps perfect records finite. No assumption about the ordering of actual
win probabilities is needed to define the target.

## Choosing the next pair

1. Start with the generic configured strength prior over the entire ladder.
   The scheduler receives no rating for the new LLM.
2. Consider eleven possible response curves at each strength. They allow
   different sensitivities to opponent strength, occasional wins over very
   strong opponents, occasional losses to weak ones, and a band of
   unexpectedly good or bad matchups. Each opponent also has a persistent
   score probability with a beta prior centered on its curve. The mixture
   weights and shapes are design choices tested in simulation.
3. After each color-swapped pair, update the weights on those hypotheses
   and the local probability for the opponent just played. Repeated games
   refine that probability. The opponent still receives only one share of
   the full-pool score.
4. For each possible next opponent, predict the probability of scoring
   zero, one or two points in the pair. Estimate the resulting change in
   the full-pool rating for each outcome. Pick the largest probability-
   weighted squared change, which estimates the reduction in squared
   rating error from that pair.
5. Report the posterior-weighted average of the ratings of the smoothed
   profiles. The expected score in the report averages the scores of those
   profiles. Converting this one number to Elo can give a different answer
   because the conversion is nonlinear.

The scheduler looks ahead one pair. It approximates the change due to a
single opponent by a local linear fit and treats the two colors as trials
at their average probability. Draws update the model with half points.
The reported rating uses smoothed opponent probabilities within each
hypothesis. These approximations matter most for very small rosters or
near-perfect records.

Thirty games can cover at most 15 of the 124 eligible opponents. Two
players can behave identically in those games and differently against all
109 others. No such schedule can guarantee the best estimate for every
possible player. The model also assumes the player stays stable over the
run. A change in the backend or playing policy could violate that assumption.

## Using it

With a fresh LLM configuration, run `python arena.py --pool-elo -n 30` or
set `llm_pool_elo=True` in `ArenaConfig`. This keeps the 30-game budget and
updates after every pair, disabling the optional final batch of sampled
games. It is exclusive with `--diverse-opponents`. Use `--resume` alone to
restore the saved policy and reference. Existing runs retain their original
policy.

For version 2, use `python arena.py --pool-elo-v2 -n 30` on a new run.
It assigns 53% of its initial weight to the near-standard curve, up from
25% in V1. It widens the configured placement prior by 35% and tapers
the weight outside the opponent range on a 220 Elo scale. It keeps the
same equal-exposure target. After four games it divides the predicted
gain by `1 + 0.05 × previous pairs against that opponent`. After eight
games it also multiplies the gain by `max(4p(1−p), 0.001)^0.2`, where
`p` is the predicted score. These adjustments favor competitive games
while still allowing a difficult matchup to be explored. Resume restores
the saved version.

The run's `report.txt` begins with **Full-pool Elo**. The `pool_elo_reference`
field in `run.json` stores the calibration. The `pool_elo` field gives each
active player's estimate, game count and predicted score against every
opponent, including unplayed opponents. The usual joint ratings and the
published leaderboard remain available separately. Their confidence intervals
apply only to the conventional fit. Compare full-pool estimates using the
same roster and calibration.

## Offline evaluation of V1

The [study](../analysis/pool_elo.py) calibrates 124 eligible opponents using
320,000 archived KataGo games. Live runs freeze their configured history,
which can also contain past LLMs. The conventional scheduler uses historical
rating and color uncertainty to choose games. All simulated estimates use
the same frozen ladder. The conventional estimate fits the encounters
actually played with GoBench's two-stage fit. This isolates matchmaking
from shifts caused by a joint leaderboard refit.

Each scenario has 128 synthetic players with underlying strength parameters
spaced from 200 to 4100. Each player has a fixed table of expected scores
against every opponent in each color. A player's target comes from this
table, so it can differ from the generating strength. The scheduler sees
only its game outcomes. Each player is evaluated 32 times with fresh random
outcomes. Schedulers use the same random draws for each game position.
The tests use a fresh seed after pilot experiments on the same scenario
families. Equal weighting of these scenarios is a stress test. Actual
frequencies among LLMs are unknown.

### Results at 30 games

RMSE is the square root of mean squared error against the million-game
target. Repeat SD is the square root of the average within-player variance
across runs. Both use Elo units. A fixed answer could have zero repeat SD
and very large RMSE. The signed error column shows the average amount by
which each estimate overshoots or undershoots the target.

| Schedule | Estimate | RMSE | Repeat SD | Signed error | Error of at least 150 Elo |
|---|---|---:|---:|---:|---:|
| Current | Conventional | 176.4 | 130.7 | −35.3 | 30.4% |
| Rematch discount | Conventional | 163.4 | 124.1 | −35.6 | 25.7% |
| Current | Full pool | 164.6 | 122.2 | −13.8 | 28.4% |
| Full pool | Conventional | 141.1 | 111.8 | −15.8 | 21.6% |
| Full pool | Full pool | **133.8** | **109.1** | −3.2 | **21.3%** |
| Stratified random | Full pool | 202.6 | 196.7 | +0.9 | 43.0% |

Most of the improvement comes from changing whom the player faces. The
estimator helps further, particularly when the conventional fit misses
systematic losses or upsets far from the player's apparent strength.

| Simulated behavior | Current SD | Full-pool SD | Current RMSE | Rematch discount RMSE | Full-pool RMSE |
|---|---:|---:|---:|---:|---:|
| Standard Elo | 72.7 | 80.1 | 73.5 | 72.2 | 84.2 |
| Mildly flatter curve, 0.85× slope | 85.7 | 90.7 | 86.9 | 83.5 | 95.7 |
| Flatter curve, 0.4–0.7× slope | 141.1 | 126.5 | 154.3 | 150.7 | 130.6 |
| Stable opponent effects, 185 Elo SD | 104.0 | 91.8 | 116.7 | 95.9 | 98.6 |
| Three cyclic styles, ±300 Elo | 112.2 | 93.6 | 136.3 | 92.7 | 102.4 |
| One-sided lapse or upset rates of 4–13% | 126.8 | 101.2 | 234.2 | 234.9 | 203.8 |
| Mixed effects | 183.6 | 146.2 | 237.9 | 221.5 | 170.6 |
| Hard band of opponents, 650 Elo penalty | 175.7 | 125.9 | 261.6 | 238.1 | 138.4 |

The mixed case combines a shallow curve with smaller opponent, style and
lapse effects. The hard band spans 450 Elo with a random center up to
750 Elo below the generating strength. The prior includes smooth
weaknesses, so this test favors a scheduler designed to seek them out.
Excluding this scenario changes the RMSE comparison to 160.5 versus 133.2.
With just the standard and mildly flatter curves, the current method wins
80.5 to 90.1. If cyclic styles are the main concern, the simpler
`--diverse-opponents` approach had the lowest RMSE and repeat SD for that case.

### Reducing the game budget

| Method | Games | RMSE | Repeat SD | Error of at least 150 Elo |
|---|---:|---:|---:|---:|
| Current | 30 | 176.4 | 130.7 | 30.4% |
| Full pool | 20 | 158.1 | 134.7 | 29.7% |
| Full pool | 24 | 146.5 | 122.1 | 25.7% |
| Full pool | 30 | 133.8 | 109.1 | 21.3% |

The 24-game option uses 20% fewer games and improves both measures on
this mix. That tradeoff depends on the kind of LLM being evaluated. For
the mildly flatter curve, 24 full-pool games gave 107.3 RMSE versus 86.9
for 30 current games. Actual cost also depends on game lengths and tokens
per move.

### Check against archived LLM outcomes

Using the same fixed KataGo ladder and generic 2000 ± 1000 prior, predict
each next pair before observing its results. For 43 Track 1 API runs with
at least 14 games, excluding Astra 6.3 High, the 910 games gave mixed
results. Average log loss per game improved from 0.7112 to 0.6915.
Mean squared error of the pair's average score increased from 0.1333 to
0.1378. Both use predictions averaged over colors. The logs contain no
outcomes for the unplayed opponents, so these checks cannot measure the
full-pool error or validate the new schedule on real LLMs.

| Astra 6.3 High | Conventional on frozen ladder | Full-pool estimate on same games |
|---|---:|---:|
| Run 1 | 2674 | 2676 |
| Run 2 | 2371 | 2448 |
| Run 3 | 2662 | 2677 |

These retrospective scores differ from the published joint ratings because
they use the same KataGo-only calibration for all three runs. The second
run remains substantially lower. Its cause is unresolved.

Run 2 faced five distinct opponents. One took 14 of the 30 games, with
Astra scoring 5/14. Against another nearby opponent it scored 7/8. The model
predicts 42.7% and 71.6% against these two opponents, respectively. Each
gets the same 1/124 weight in the final score. The predictions for the 119
unplayed opponents still depend on the assumptions in the model.

## Comparing the two full-pool versions

V2 trades some protection against unusual play for better performance
when opponents follow a smoother rating curve. On the same eight scenarios
and random draws as the V1 study, repeat SD decreased from 109.1 to 108.3,
while overall RMSE increased from 133.8 to 138.5. Mean signed error moved
from −3.2 to −12.7 Elo. More consistent ratings can still be less accurate.

| Synthetic behavior | V1 RMSE | V2 RMSE |
|---|---:|---:|
| Standard Elo | 84.2 | 78.3 |
| Mildly flatter curve | 95.7 | 89.2 |
| Flatter curve | 130.6 | 130.7 |
| Stable opponent effects | 98.6 | 89.4 |
| Three cyclic styles | 102.4 | 92.5 |
| Lapses or upsets | 203.8 | 220.3 |
| Mixed effects | 170.6 | 189.9 |
| Hard band of opponents | 138.4 | 145.0 |

## KataGo holdouts

The [placement search](katago-placement.md) tests a separate strategy
optimized specifically for historical KataGo Elo.

We chose the V2 settings on synthetic runs, then tested each of the 132
rated KataGo players once as an unknown player. The random player anchors
the Elo scale at zero and stays in the calibration. There are 123 rated
players on the normal Track 1 roster and nine additional players, including
eight multi-playout variants. For each subject we removed every game
involving that player and refitted the ladder and color curve from scratch.
The algorithm sees no starting rating specific to that subject.

The [replay](../analysis/pool_holdout.py) gives each policy the same
shuffled sequence of results per opponent and color. No game is used
twice in one run. Only opponents with an archived game in each color
are eligible. The median Track 1 subject has 104 such opponents, ranging
from 49 to 120. Each opponent stops being available when one color runs
out. The roster itself reflects where the original archive has coverage.

### Thirty-game replay

Each method ran 128 times per player. The historical target is the
original joint Elo fitted to all 320,000 KataGo games. The equal target
gives every supported opponent the same weight, using its empirical mean
score in each color on the refitted ladder. Both include games available
for replay. Neither measures outcomes against opponents the subject never
faced. In the table, the large-error column uses historical Elo.

| Track 1 method | History RMSE | Equal RMSE | Repeat SD | Error ≥150 | Opponents per run |
|---|---:|---:|---:|---:|---:|
| Current | 68.6 | 81.3 | 65.8 | 3.17% | 8.8 |
| Rematch discount | 67.9 | 82.7 | 65.7 | 3.02% | 12.1 |
| Full pool V1 | 79.4 | 85.5 | 75.1 | 5.98% | 14.9 |
| Full pool V2 | 72.9 | 83.7 | 70.4 | 4.26% | 14.4 |

V2 reduced history RMSE for 101 of 123 players and repeat SD for 99.
Using the conventional estimate on the same schedules changed history
RMSE from 76.8 on V1's schedule to 71.8 on V2's. This attributes much
of the improvement to opponent selection. At 24 games V2 had 82.5
history RMSE, well above the current method's 68.6 at 30 games.

Across **all 132** subjects, history RMSE was 68.4 for current, 67.7
for the rematch discount, 78.9 for V1 and 72.9 for V2. For the nine
additional players alone, V2 had slightly higher history RMSE than V1
(73.3 versus 71.6). All nine are stronger than the strongest opponent on
the standard ladder, where the upper end of the placement prior matters.

### Separate scoring games

As a cross-check, reserve half the games in each color, rounded down,
before any scheduling. This requires at least two games per color, with
a median of 98 qualifying opponents per Track 1 player. Each method ran
64 times per player on the remaining games. Both reference scores use
only the reserved games and frozen opponents. The conventional reference
weights each recorded game equally. The equal reference weights each
qualifying opponent equally, approximating the desired full-pool target.

| Track 1 method | Conventional RMSE | Equal RMSE | Repeat SD |
|---|---:|---:|---:|
| Current | 69.9 | 83.8 | 65.8 |
| Rematch discount | 68.9 | 84.7 | 65.7 |
| Full pool V1 | 80.2 | 87.5 | 74.2 |
| Full pool V2 | 72.5 | 84.6 | 68.2 |

With equal weighting, V2 reduced RMSE for 83 of the 123 players compared
with V1. Its average difference relative to V1 was −2.9 Elo. Resampling
players together across methods 5,000 times gave a central 95% range of
−5.5 to −0.3 Elo for the RMSE difference. Relative to the current
method, V2 was +0.8 Elo with a range of −3.3 to +4.8. These ranges
describe sensitivity to the player mix. They do not include uncertainty
in the shared calibration or the single split of the game archive.

The archived LLM forecast check also gives a reason to keep V2 optional.
Its log loss was 0.6986 and pair-score mean squared error was 0.1409,
both slightly worse than V1. Neither check establishes which scheduler
will give the lowest full-pool error for a new LLM.

## Reproduction

Run these commands from the repository root. They use existing logs and
simulations without invoking an engine or an LLM. The V1 simulation CSV
includes all schedule and estimator combinations,
including intermediate game budgets. The `sample` estimator is the
conventional fit and `direct` converts the stratified sample's raw average
to Elo. The `all` rows give the equally weighted comparison.

```bash
python -m analysis.pool_elo --players 128 --repeats 32 --games 30 --seed 319027 --output untracked_log/pool-elo/study.csv
python -m analysis.pool_elo --archive-check
python -m analysis.pool_elo --version 2 --pool-only --players 128 --repeats 32 --games 30 --seed 319027 --output untracked_log/pool-holdout/v2-synthetic.csv
python -m analysis.pool_elo --version 2 --archive-check
python -m analysis.pool_holdout --workers 5 --repeats 128 --games 30 --seed 90217 --output untracked_log/pool-holdout/replay
python -m analysis.pool_holdout --workers 5 --repeats 64 --games 30 --seed 563703 --reserve --output untracked_log/pool-holdout/reserved
```
