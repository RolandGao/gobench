# Optimizing 30-game placement on KataGo

The goal is to recover each unknown player's historical GoBench Elo using
15 pairs of games with colors reversed. Every player counts equally. For
each player, average the squared error over repeated placements. Then
average those values over players and take the square root. This rewards
both low bias and low variation between placements.

## Results

The reference was fitted to 320,000 KataGo games. Each of the 132 rated
players ran 256 placements per method. The random player stayed at zero
as the anchor. All methods received the same shuffled result streams per
opponent and color, without replacement within a placement.

| Method | RMSE | Repeat SD | Error ≥150 | Opponents | Players beating current |
|---|---:|---:|---:|---:|---:|
| Current | 69.05 | 65.10 | 3.28% | 8.57 | — |
| Rematch discount | 67.60 | 63.99 | 2.95% | 11.80 | 71 |
| Tune schedule with standard Elo fixed | 65.91 | 61.83 | 2.52% | 7.92 | 81 |
| Jointly selected schedule, rescore with standard Elo | 64.41 | 59.88 | 2.29% | 5.93 | 84 |
| Jointly tune schedule and rating | **63.70** | **59.30** | **2.07%** | 5.93 | **86** |

Repeat SD is the square root of the average within-player variance. Errors
are absolute differences from the historical Elo. Of the 132 players, 40
improved by more than 10 Elo RMSE and 12 got worse by more than 10. Among
current, the rematch discount and joint tuning, the lowest RMSE went to
current for 30 players, the discount for 25 and joint tuning for 77.

| Historical Elo | Players | Current RMSE | Joint RMSE | Improved |
|---|---:|---:|---:|---:|
| Below 1,000 | 15 | 87.4 | 72.0 | 11 |
| 1,000 to under 2,000 | 23 | 70.7 | 72.6 | 13 |
| 2,000 to under 3,000 | 25 | 60.1 | 59.5 | 11 |
| 3,000 to under 4,000 | 52 | 66.2 | 61.5 | 38 |
| 4,000 and higher | 17 | 69.4 | 55.2 | 13 |

These bands describe the results after the experiment. The scheduler has
no access to the true rating or the band. For the 123 rated players on
the usual Track 1 roster, RMSE fell from 69.26 to 64.34 and 81 improved.
Nine additional players are above the standard opponent ladder.

## Selecting and testing a rule

1. Split the 132 players into five groups. For each group, remove its
   players and every game involving them, including as opponents. Fit
   training reference ratings to the remaining archive.
2. Within the remaining 105 or 106 players, hold each one out in turn,
   refit the other ratings, color curve and opponent response estimates,
   then replay 40 placements. Choose the lowest aggregate RMSE among
   27 schedules paired with seven estimators. Also optimize the schedule
   while keeping the conventional estimator fixed.
3. Test each member of the excluded group separately. Refit calibration
   on the whole archive except that player's games. Use the rule chosen
   in step 2 and fresh shuffle seeds. Eligible opponents are members of
   the normal Track 1 pool with results in both colors. Each method sees
   only the results it requests and which opponents remain available.
4. Use the same search on all 132 players to select a candidate for future
   experiments. Only the five held-out selections contribute to the table.
   Choosing each player's best settings after seeing their results would
   overstate performance on a new player.

The [placement model](../gobench/placement.py) updates a probability
distribution over strength after each pair. It scores opponents near
the current estimate more highly if nearby challengers' win rates rise
sharply with their Elo. A regularized logistic fit estimates a local
offset and slope correction per opponent. It downweights games far from
even odds using a Gaussian with a 330 Elo width.

The search varies the starting distribution (arena prior, broad prior
over the ladder or other players' ratings smoothed by 225 Elo), the
exponent on the opponent's relative slope (0, 1 or 2) and the penalty
per previous pair (0, 0.05 or 0.15). It considers conventional GoBench
Elo and six posterior means from the three priors with or without the
local corrections. The all-player search chose the smoothed prior,
squared relative slopes, no rematch penalty and the locally adjusted
posterior mean. The five test groups chose different combinations.

## How well does the result transfer?

- Resampling whole players together across methods 5,000 times gave a
  central 95% range of 2.58 to 8.19 Elo for the reduction in RMSE from
  current. The additional gain from changing just the rating calculation
  was 0.71 Elo, with a range from −0.40 to 2.13. These ranges describe
  sensitivity to roster composition with fixed fits and selections.
- Repeating the search with reshuffled groups, 64 training replays and
  192 test replays per player gave 68.96 for current and 64.21 for joint
  tuning. The players and archive were the same.
- The main historical reference includes games available for replay.
  Reserving half the games per opponent and color before scheduling,
  then fitting a reference to those games on the frozen ladder, gave
  68.81 versus 64.95 across 128 replays. Joint tuning beat current on
  four more such splits with 96 replays each.
- With equal weight per supported opponent and color, RMSE went from
  80.69 to 81.50. On separate scoring games it went from 82.09 to 82.51.
  Missing matchups and finite sample sizes limit this approximation to
  [full-pool Elo](pool-elo.md).
- Across the eight simulated behavior families, the all-player candidate
  scored 188.2 RMSE versus 176.4 for current. With three cyclic styles,
  the figures were 181.5 versus 136.3. Repeated pairings can amplify an
  unusually favorable or unfavorable matchup. This experiment leaves the
  live Track 1 scheduler unchanged.

## Reproduction

Run the [search](../analysis/placement_search.py) locally with existing
logs. It requires no API games.

```bash
python -m analysis.placement_search --workers 5 --output untracked_log/elo-search --checks
```

`comparison.csv` lists each player and the difference in RMSE, positive
for improvement. `players.csv` includes the folds, selected rules, signed
bias and equal-weight results. `summary.csv` aggregates the methods.
`differences.csv` uses tuned minus baseline, so negative values favor tuning.
`reserved_` denotes separate scoring games. `tuning.csv` contains training
scores and `selection.json` records the all-player candidate. With
`--checks`, numeric subdirectories store additional scoring splits,
`refolded/` contains the reshuffled search and `synthetic.csv` compares the
candidate's two rating calculations on the same schedules. The current
simulation baseline comes from the [original study](pool-elo.md#reproduction).
