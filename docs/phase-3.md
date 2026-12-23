# Phase 3 — Backtesting and strategy research foundation

Simulation and research only. Nothing in this phase can place, cancel or
route a real order, and nothing in it needs an exchange account.

Baseline: Phase 2 accepted at commit
`9c8720c1f32b3bde637841660050157813ff2c21` (711 PASS / 0 FAIL / 0 BLOCKED).
Phase 3 was first submitted at `fb2cf2f`, reviewed **FAIL** with four
reproducible defects (P3-01..P3-04), and remediated; §11 records what each
defect was and what changed. The sections below describe the **current**
design, with the fixes folded in.
Phase 1 and Phase 2 behaviour is unchanged by this phase; the only edits to
existing files are additive (new settings fields, new models, new migration).

---

## 1. Engine choice: Atlas-native simulator, Freqtrade behind an adapter seam

The brief asked for a documented choice between **(A)** adopting Freqtrade as
the backtesting engine and **(B)** an Atlas-native deterministic simulator
with a future Freqtrade adapter. **We chose (B).** Four reasons, in order of
weight:

**1. The security boundary makes (A) a contradiction.** §13 of the Phase 3
brief requires that "the system must not have a path capable of executing a
real financial transaction". Freqtrade is a live trading bot: its package
contains exchange authentication, `create_order`, `cancel_order`, wallet and
(in recent versions) leverage handling. Installing it puts that code in the
image and in the import graph, where the only thing standing between Atlas
and a live order is configuration. Phase 1 established the opposite
principle — that a credential must not be able to *enter* the system rather
than being filtered later — and the same reasoning applies here. An engine
whose safety depends on a `dry_run: true` flag is weaker than an engine with
no order-routing code at all.

**2. Exactness.** Phase 2's accepted contract is that every price is an
exact `Decimal` (`NUMERIC(38, 18)`), enforced by `ExactDecimal` on both
engines, and P2-07/P2F-01 were both defects in that contract. Freqtrade
computes in `float` through pandas/numpy. Routing our exact candles through
a float engine reintroduces precisely the error class Phase 2 spent three QA
rounds removing, and it would do so invisibly — a 1e-16 discrepancy in a
backtest looks like a plausible result, not a bug.

**3. Data provenance.** Freqtrade owns its own data layer (JSON/feather
files under `user_data/`), its own configuration and its own database. Using
it as the engine means exporting validated candles out of the research
database into its format, at which point the data-quality policy, the
`DataQualityIssue` trail and the dataset fingerprint stop applying to what
the backtest actually read. The dataset identity in §7 below would become
unverifiable.

**4. Determinism and scope.** Phase 3 needs spot-only, long-only,
one-position-per-symbol simulation at candle granularity. That is a few
hundred lines of pure, ordered `Decimal` arithmetic with no I/O — trivially
reproducible, and testable to the standard §10 demands. Freqtrade brings a
large transitive dependency tree (pandas, numpy, technical indicator
libraries, its own ccxt pin) whose upgrades would have to be re-qualified
against our lock file for no benefit at this stage.

**What (A) would have bought us**, and what we give up by choosing (B):
Freqtrade is battle-tested, has a large strategy ecosystem, models exchange
minutiae (stop orders, trailing stops, partial fills, funding) we do not,
and would eventually give a second, independent implementation to
cross-check our numbers against. That last point is real, so **the seam is
built now even though the adapter is not**: `BacktestEngine` in
`app/backtest/engine.py` is a `Protocol`, the simulator is one
implementation of it (`engine_id = "atlas-native-v1"`), and every result
records the engine that produced it. A Freqtrade adapter can be added later
as a second implementation, isolated in its own module, without Atlas domain
logic importing anything from Freqtrade. Cross-engine agreement then becomes
a test rather than an assumption.

---

## 2. Module layout

```
app/backtest/
  bars.py        Bar, BarHistory (the look-ahead boundary), PositionView
  dataset.py     canonical dataset loading + data-quality policy + identity
  splits.py      train/validation/test and rolling walk-forward windows
  config.py      BacktestConfig: capital, fees, slippage, sizing, convention
  portfolio.py   cash and position accounting, in Decimal
  execution.py   order intent -> fill (fees, slippage, min size, sizing)
  engine.py      BacktestEngine protocol + the deterministic simulator
  repository.py  immutable experiment persistence
  service.py     orchestration: dataset -> run -> benchmark -> persist
app/strategies/
  base.py        Signal, Strategy protocol
  baselines.py   BuyAndHold, MovingAverageCrossover, NoTrade
app/evaluation/
  metrics.py     metric definitions and computation
scripts/
  backtest_smoke.py   deployment check: two identical runs, inside the image
```

One addition outside these packages: `SignedExactDecimal` in
`app/database/base.py`. A realised PnL is signed, and `ExactDecimal`
deliberately refuses negatives because its zero-padded SQLite text only
orders non-negative values (that was P2F-01). Rather than storing a
magnitude plus a direction column - a sign convention waiting to be misread
- the signed type keeps the sign and fixes the ordering: on SQLite the value
is stored offset by 10^20 and zero-padded, so the stored text is always
non-negative and lexicographic order still equals numeric order through
zero. PostgreSQL stores the real signed `NUMERIC(38, 18)`.

Dependency direction is one-way: `strategies` depends on `backtest.bars`
only; `engine` depends on `strategies`, `execution`, `portfolio`; `service`
depends on everything and is the only module that touches a `Session`. No
strategy receives a session, an engine or an exchange client, so a strategy
cannot read the database, reach the network, or mutate market data.

---

## 3. Execution model

Stated precisely, because everything else depends on it:

* A **bar** is one closed candle from Phase 2 storage. The forming candle is
  never stored (Phase 2 invariant) and `load_dataset` re-checks it:
  any bar whose `close_time` is later than the evaluation instant is
  rejected, not truncated.
* A bar's **duration must match its timeframe**. Every supported timeframe is
  a fixed span (calendar months and years are excluded precisely because they
  are not), so `close_time - open_time` has exactly one correct value, and a
  stored row that disagrees is refused as `inconsistent_candle_duration`.
  Without this a "1h" candle closing two hours later still satisfied
  `close_time > open_time` and produced a fill an hour before it had closed
  (P3-03).
* **A fill is refused if the execution bar opens before the signal bar
  closed** - checked at execution time, for both ENTER and EXIT, as
  `REJECTED_SIGNAL_NOT_CLOSED`, and again by the database:
  `simulated_orders` stores `signal_bar_close_time` with a
  `execution_bar_open_time >= signal_bar_close_time` constraint. Comparing
  the two *open* times cannot establish this, which is why there are now
  three layers rather than one.
* At bar *i* the strategy sees bars `0..i` **inclusive** — bar *i* is closed,
  so its OHLC is final and usable. It cannot see bar *i+1* in any way; the
  boundary is structural (see §5).
* A decision taken at bar *i* becomes an order that executes at the **open
  of bar i+1**. This is the `next_bar_open` convention, and it is the only
  one implemented. It is what makes same-candle leakage impossible: no
  decision is ever filled at a price the decision itself could see.
* If bar *i* is the last bar, the order **expires unfilled**
  (`EXPIRED_NO_NEXT_BAR`) and is recorded as such. No fill is invented at an
  unknown price.
* **Warm-up is enforced by the engine, not trusted to the strategy.** A
  strategy declaring `warmup_bars = N` is held to HOLD until more than `N`
  bars are visible, so a strategy that ignores its own declaration still
  cannot trade on a half-formed indicator.
* **Every dataset that reaches the engine is checked for length**, including
  one handed in directly - which is how a walk-forward window arrives. The
  parent series passing says nothing about a six-bar window given to a
  strategy needing eight bars of warm-up; such a window is INVALID
  (`insufficient_warmup`) and is not simulated (P3-02).
* Slippage is applied adversely to the execution price: buys fill at
  `open × (1 + slippage)`, sells at `open × (1 − slippage)`.
* Fees are charged on the filled notional in quote currency, deducted from
  cash on both sides.
* An open position at the end of the dataset is **not** force-closed. It is
  marked to market at the final bar's close for equity and reported as
  `open_at_end`; its unrealised result is excluded from win/loss counts.
  Forcing an exit fill would be a fabricated trade at a price no order
  could have reached.

### Decimal determinism

One context, declared in `app/backtest/config.py` as
`DETERMINISTIC_CONTEXT` and entered through `deterministic()`, wraps **all**
Phase 3 arithmetic: strategy indicators, sizing, fills, portfolio
accounting, metrics, and the annualisation factor.

`localcontext()` with no argument copies the *caller's* context and
overrides only what you set, so raising `prec` still inherits the caller's
rounding and limits. That made identical inputs produce different results:
an SMA under a caller's `prec=28` erased a difference in the 18th decimal
that `prec=60` kept - ENTER under one ambient context, HOLD under the other -
and the annualisation factor, computed outside any managed context, moved
volatility and Sharpe (P3-01). Nothing in the money or metric path may read
`decimal.getcontext()`.

The documented final rounding is unchanged, because every quantisation
names its own rounding explicitly: ROUND_HALF_UP for quote amounts and
metrics, ROUND_DOWN (floor) for quantities.

Arithmetic was only half of it. Three further paths derived an **identity or
a policy verdict** from a Decimal and still read the caller's context:

* **The gap verdict** divided `missing / expected` and compared the result,
  so one missing interval in three came out as `0.333333` under `prec=6` and
  slipped past a tolerance of `0.3333333` (P3R-01). It is now an **exact
  integer comparison** - `missing * den > num * expected`, with `(num, den)`
  from `Decimal.as_integer_ratio()` - so no context can reach it. The
  percentage in the error message is computed separately, inside the
  declared context, because a number that rounds must never be the thing a
  policy compares.
* **The dataset fingerprint** quantised inside `localcontext()`, inheriting
  `Emax`, `Emin` and traps, so a valid stored price of 1e10 raised
  `InvalidOperation` under a caller's `Emax=9` and made valid data
  unloadable (P3R-02). It uses the complete declared context.
* **The config hash** spelled its decimals with `str()`, whose exponent
  marker follows the context's `capitals` flag, so one configuration had two
  `config_hash` values (P3R-03). All Decimals entering an identity now go
  through `canonical_decimal_text()`. The stored metrics payload uses the
  same spelling.

### Canonical decimal text

`canonical_decimal_text()` performs **no Decimal arithmetic**. The first
attempt at it used `normalize()`, which is arithmetic: it rounds to the
context's precision first, and at 60 digits an accepted `min_order_quote` of
`10 + 10^-60` became `10`. Two configurations that make the simulator decide
differently collapsed to one `config_hash`, and a stored configuration
replayed as FILLED where the original was SKIPPED_MIN_NOTIONAL (P3A-01).
Canonicalisation must never change the number it describes.

The form is built from `Decimal.as_tuple()` - a property of the value, not
of any context - by string manipulation only:

| Element | Rule |
|---|---|
| sign | `-` only for a negative **non-zero** value |
| coefficient | the tuple's digits, verbatim |
| trailing zeros | dropped by raising the exponent one per digit (exact: `d0 × 10^e` is `d × 10^(e+1)`), so `10`, `10.0` and `1E+1` are one string |
| leading zeros | none, except the single `0` before the point when `|value| < 1` |
| signed zero | every spelling of zero is `"0"` - zero has no sign as a number |
| notation | always fixed-point, never scientific: there is no exponent marker to inherit a `capitals` flag |

The result is lossless (`Decimal(canonical_decimal_text(v)) == v` for every
accepted value), identical on Python 3.11 and 3.12, JSON-safe, and reads and
writes nothing in the ambient context - so no flag is raised and no trap can
fire as a side effect.

---

## 4. Data-quality policy for a backtest

The policy is enforced in one place (`app/backtest/dataset.py`) and a
backtest that violates it is marked **INVALID** with a reason, never
silently repaired. Nothing is ever fabricated: a gap stays a gap.

| Condition | Default policy |
|---|---|
| Missing interval inside the requested range | reject if the missing fraction exceeds `max_missing_fraction` (default `0.0`) |
| A bar whose `close_time` is after the evaluation instant | always reject — an unclosed candle cannot be simulated |
| Duplicate `open_time` | always reject (storage cannot produce one; asserted anyway) |
| Non-monotonic order after canonical sorting | always reject |
| A `rejected`-severity `DataQualityIssue` inside the **requested** range | always reject |
| A `warning`-severity issue inside the requested range | recorded on the experiment, does not invalidate |
| Fewer bars than `warmup_bars + min_bars`, in the loaded series **or in any slice handed to the engine** | always reject (`insufficient_warmup`) |
| Newest bar older than `freshness_tolerance_intervals` when the range is open-ended | reject as stale |

**Which range.** Quality issues are queried over the **requested** range,
closed on both ends - `[start, end]` matched against the issue's
`open_time` - and over the actual span only where the caller left a bound
open. The two must not be conflated: when Phase 2 rejects a conflicting
candle at the first or last requested interval, that interval has no stored
row, so a range derived from surviving rows begins after (or ends before)
the very interval the defect was recorded against, and the evidence
disappears (P3-04). Gap detection and staleness continue to use the
*actual* span, so asking for more history than exists is still not an error.

---

## 5. Look-ahead protections

Three independent layers, because a single one is an invitation:

1. **Structural.** A strategy is handed a `BarHistory`, not the dataset.
   `BarHistory` holds the bars and a cursor; `len()` is `cursor + 1` and
   `__getitem__` raises `LookAheadError` for anything beyond the cursor,
   including via negative indices and slices. There is no method on it that
   returns a future bar.
2. **Temporal.** The decision/execution split in §3 means even a strategy
   that somehow learned bar *i+1*'s close could not be filled at it.
3. **Tested.** §10's mandatory cases include mutating a future candle and
   asserting that every earlier decision, order and fill is byte-identical.

As with `PublicMarketDataClient` in Phase 2, this is an allow-list boundary,
not a sandbox: Python has no real privacy, so code that deliberately reaches
for `history._bars` can defeat it. It stops mistakes, not sabotage.

---

## 6. Strategy contract

```python
class Signal(StrEnum):
    ENTER = "enter"
    EXIT = "exit"
    HOLD = "hold"

class Strategy(Protocol):
    name: str
    version: str
    warmup_bars: int
    def parameters(self) -> Mapping[str, object]: ...
    def decide(self, history: BarHistory, position: PositionView) -> Signal: ...
```

`decide` is pure: same history and position in, same signal out. It receives
no session, no clock and no configuration beyond its own parameters, which
are hashed into the experiment's configuration so a result can be
reproduced. `ENTER` while already in position and `EXIT` while flat are both
no-ops, recorded as such rather than treated as errors.

---

## 7. Experiment persistence and reproducibility

Three tables, added by one Alembic revision:

* **`experiments`** — one immutable row per backtest: `experiment_id`
  (UUID), strategy name/version/parameters, `engine`, the full config, its
  `config_hash`, `code_version`, exchange/symbol/timeframe, the requested
  and actual period, `dataset_fingerprint` + `dataset_rows`, capital, fees,
  slippage, `status`, `invalid_reason`, split role/index, metrics, and
  `executed_at`.
* **`simulated_orders`** — every order intent with the bar that produced it
  (open **and** close time), the bar it executed on, prices, quantity, fee,
  slippage and a status (`FILLED`, `EXPIRED_NO_NEXT_BAR`,
  `SKIPPED_MIN_NOTIONAL`, `SKIPPED_INSUFFICIENT_CASH`,
  `SKIPPED_NO_POSITION`, `SKIPPED_ALREADY_OPEN`,
  `REJECTED_SIGNAL_NOT_CLOSED`). Two CHECK constraints:
  `execution_bar_open_time > signal_bar_open_time` and the one that actually
  states the rule, `execution_bar_open_time >= signal_bar_close_time`.
* **`simulated_trades`** — matched entry/exit pairs with quantity, fees, net
  PnL and return, plus `open_at_end` for a position never exited.

**Immutability** is enforced at the database on PostgreSQL by a trigger that
rejects `UPDATE` and `DELETE` on all three tables once an experiment is
finalised, and in the ORM by a `before_update`/`before_delete` guard that
raises `ImmutableExperimentError`. The SQLite test database gets the ORM
guard only; the asymmetry is documented rather than hidden.

**Reproducibility.** `dataset_fingerprint` is a SHA-256 over the canonical
serialisation of every bar actually used (exchange, symbol, timeframe,
open-time in epoch milliseconds, and the exact decimal text of O/H/L/C/V).
`config_hash` is a SHA-256 over the canonical JSON of the config plus the
strategy name, version and parameters. Together they answer "was this the
same experiment?" without trusting a wall clock. Re-running the same config
creates a **new** row with the same two hashes — results are never
overwritten.

---

## 8. Metric definitions

All computed in `Decimal` with an explicit context, on the bar-close equity
curve. `bars_per_year` comes from the timeframe, over a **365-day** year: crypto spot markets do not close, so there is no weekend to exclude. The choice changes every annualised number by about 20%, so it is stated rather than implied.

| Metric | Definition |
|---|---|
| `total_return` | `final_equity / initial_capital − 1` |
| `benchmark_return` | the same number for `BuyAndHold` on the same dataset, run through the same engine with the same fees and slippage |
| `excess_return` | `total_return − benchmark_return` |
| `trades` | matched entry/exit pairs; an unexited position is not a trade |
| `wins` / `losses` | trades with net PnL `> 0` / `< 0` (exactly `0` is neither) |
| `win_rate` | `wins / trades`, `None` when `trades == 0` |
| `average_trade_return` | arithmetic mean of per-trade net return fractions |
| `max_drawdown` | largest peak-to-trough decline of the equity curve, as a non-negative fraction |
| `volatility` | sample standard deviation (n-1) of per-bar simple returns, × `sqrt(bars_per_year)`. **Zero** for a flat curve - that is a measurement - and `None` only when fewer than two returns exist |
| `sharpe_ratio` | `mean(per-bar return) / stdev(per-bar return) × sqrt(bars_per_year)`, risk-free rate 0. **`None`** when stdev is 0 or fewer than two returns exist: it is a division by zero, i.e. undefined, and reporting 0 there would read as "mediocre" rather than "not applicable" |
| `exposure` | fraction of bars holding a non-zero position |
| `turnover` | total filled notional / initial capital |
| `fees_paid` | sum of all fees charged |

These are **historical descriptions of a simulation**. They are not
predictions, and nothing in this phase treats them as one.

---

## 9. Walk-forward support

`app/backtest/splits.py` provides `three_way_split` (train / validation /
test, contiguous and chronological) and `walk_forward_windows` (rolling
train+validation+test windows with a configurable step). Both return
`DatasetSlice` objects that carry their parent's fingerprint plus their own
range, and a `Dataset.slice()` produces a real dataset whose fingerprint is
computed over just its own bars. Every experiment records `split_role` and
`split_index`, so a later phase can evaluate rolling windows without
re-shaping the schema. Phase 3 performs no optimisation and no parameter
search.

---

## 10. Known limitations

1. **Spot, long-only, one position per symbol.** No shorting, no leverage,
   no futures — deliberate, and enforced by the absence of the code.
2. **One symbol per experiment.** Multi-asset portfolios need a shared cash
   model across symbols; the schema allows it, the engine does not do it yet.
3. **Candle-granularity fills only.** Intrabar path is unknown, so
   stop/limit orders, partial fills and intrabar stops are not simulated.
   Only market orders at the next bar's open exist.
4. **Fees are a single taker rate.** No maker/taker split, no fee tiers, no
   fee-in-base-currency option.
5. **Slippage is a fixed proportional rate.** No volume- or spread-dependent
   model; `slippage_bps` is a modelling assumption, not a measurement.
6. **No funding, borrowing or interest.** Not applicable to spot.
7. **Benchmark is buy-and-hold on the same symbol**, not an index.
8. **No optimisation, no parameter search, no AI-generated strategies.**
   The baselines are engineering fixtures, not investment advice.
9. **Immutability is trigger-enforced on PostgreSQL only**; SQLite relies on
   the ORM guard.
10. **`code_version` is only as good as what it is given** — it records
    `ATLAS_CODE_VERSION` or the resolved git SHA when available, and `null`
    otherwise, rather than guessing.
11. **The duration check assumes fixed-length timeframes.** That is exactly
    the set this project supports; a calendar-month timeframe would need
    different arithmetic and is deliberately unsupported.
12. **Quality issues with no `open_time`** (series-level records) are not
    matched by the range query - it compares `open_time` - so a series-wide
    REJECTED issue does not by itself invalidate a range. Recorded here
    because it is a boundary of the P3-04 fix, not a claim that it is right
    for every future issue kind.
13. **The canonical form is fixed-point, so its length follows the
    exponent.** A configuration value such as `Decimal("1E+100000")` would
    render as a 100 001-character string. The fields that drive the
    simulation are bounded by `Settings` (capital, fees, position fraction);
    `min_order_quote` has only a non-negative bound, deliberately, because
    the reviewer's accepted value depends on it. Recorded rather than capped:
    inventing a precision limit here is exactly what P3A-01 punished.
14. **`ExactDecimal`/`SignedExactDecimal` still bind values through
    `localcontext()`** (Phase 1/2 code, accepted, and out of scope here).
    Reading is unaffected - the P3R-02 fix covers every Phase 3 path - but
    *writing* a candle while the caller has set an extreme `Emax` would
    raise from the type itself. Stated as a known boundary rather than
    changed, because it is accepted Phase 2 behaviour.

---

## 11. Review history

| Round | Commit | Outcome |
|---|---|---|
| Phase 3 submission | `fb2cf2f` | **FAIL** — four reproducible defects |
| Phase 3 remediation | `9b65f69` | **FAIL** — P3-02/03/04 accepted; P3-01 incomplete in three identity paths |
| Final determinism remediation | `761df00` | P3R-01..P3R-03 fixed; **FAIL** - the new canonicaliser rounded (P3A-01) |
| P3A-01 remediation | this commit | canonicalisation is lossless; 247 independent QA cases pass |

* **P3-01 (High)** — strategy decisions and metrics changed with the
  caller's ambient `Decimal` context. Fixed by one complete declared context
  used everywhere (see §3, *Decimal determinism*).
* **P3-02 (Medium)** — walk-forward windows bypassed warm-up validation
  because the parent dataset had already been validated. Fixed by checking
  every dataset that reaches the engine.
* **P3-03 (High)** — a stored candle claiming a longer span than its
  timeframe let ENTER and EXIT fill before the signal candle had closed.
  Fixed in three layers: dataset duration validation, a runtime execution
  guard, and a stored `signal_bar_close_time` with its own constraint.
* **P3-04 (High)** — a REJECTED quality issue at the first or last
  *requested* interval fell outside a range derived from the surviving
  rows. Fixed by querying the requested range, closed on both ends.

* **P3R-01 (High)** — the gap-tolerance verdict depended on ambient
  precision. Now exact integer arithmetic.
* **P3R-02 (Medium)** — the dataset fingerprint inherited the caller's
  exponent limits and traps. Now the complete declared context.
* **P3R-03 (Medium)** — the config hash inherited `capitals` through
  `str(Decimal)`. Now one canonical decimal spelling.
* **P3A-01 (High)** — that spelling used `normalize()`, which rounds, so an
  accepted 62-digit threshold was silently stored as `10`: colliding config
  hashes and a replay that changed the simulator's decision. The canonical
  form is now derived from `as_tuple()` with no arithmetic at all.

One non-defect cleanup found while reproducing: an **empty** `freqtrade/`
scaffold directory left over from the Phase 0 layout made
`importlib.util.find_spec("freqtrade")` return a namespace-package spec, so
"Freqtrade is not installed" could not be verified from inside the
repository. The empty directory was removed; nothing was installed or
uninstalled.
