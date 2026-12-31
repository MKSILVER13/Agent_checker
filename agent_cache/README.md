# Background Active Recall cache

Predict which customer records will be requested, prepare them in a background worker, and compare the resulting cache with FIFO, LRU and LFU.

| Item | Current implementation |
| --- | --- |
| Predictor | Two frozen histogram gradient-boosted tree regressors; H=7 and H=14 days |
| Training population | Original 1,000-customer pilot; weekly historical snapshots |
| Evaluation | Separate 1,000/4,000-customer cohorts; no training-customer overlap |
| Storage | Per-customer JSON files; in-memory active and staging caches |
| Runtime | Caller thread, one spawned builder process, publisher thread |
| Integration | Independent experiment; not connected to the [live voice agent](../calling_agent/README.md) |

## Architecture and replacement policy

![Active Recall cache architecture](../docs/assets/cache-architecture.png)

| Stage | Action |
| --- | --- |
| Lookup | Check the active entry and its committed version |
| Hit | Return the resident record; update base-policy access metadata |
| Miss | Read/decode/parse customer JSON, expose the committed prefix, admit using the base policy |
| Commit | After retrieval, update in-memory versions and any resident history; append to the AR change journal |
| Build | Consume the captured committed prefix; update features; score eligible customers; select top K; load staging |
| Publish | Under a measured lock, replay intervening writes, validate versions and swap the active reference |
| Rejected/late build | Keep serving the existing cache; reject invalid staging or publish a valid late build when ready |

| Policy | Victim / refresh behavior |
| --- | --- |
| No cache | Every request reads a customer file |
| FIFO | Evict the oldest admitted resident |
| LRU | Evict the least recently accessed resident |
| LFU | Evict the resident with the lowest access count; oldest access breaks ties |
| Base policy + AR7 | Base admission/eviction between swaps; H=7 model; seven-day refresh |
| Base policy + AR14 | Base admission/eviction between swaps; H=14 model; fourteen-day refresh |

- **K counts records, not bytes.** AR additionally uses staging, features, models, process memory and serialization copies.
- Model selection uses a bounded min-heap: O(N log K) selection, deterministic customer-ID tie-breaking. IDs are not predictor features.
- Existing selected residents retain base-policy metadata; newly prefetched entries start with frequency one.
- Foreground LFU eviction scans O(K) residents. Publication costs O(K + relevant intervening writes).
- This implementation periodically replaces membership; it is not selective learned admission on each miss.

## Data

Source: user-provided [Home Credit Default Risk competition data](https://www.kaggle.com/c/home-credit-default-risk/data). Loan/payment events are **proxy record requests**, not recorded telephone calls.

### Source tables and preparation

| Source table | Used information |
| --- | --- |
| `application_train.csv`, `application_test.csv` | Customer linkage, occupation, declared income and application loan amount |
| `previous_application.csv` | Previous loan principal, date offsets and installment count |
| `installments_payments.csv` | Actual payment dates/amounts and scheduled payment dates |

| Step | Transformation |
| --- | --- |
| Filter | Keep installment-backed loans with usable positive principal and borrowing-date information |
| Parent sample | Stratified 60,000-customer source population; seed 42 |
| Compact subset | 6,000 customers; preserve every selected customer's event row; seed 42 |
| Stable IDs | Replace source IDs with project-generated customer/loan/event IDs |
| Dates | Translate relative day offsets with synthetic application anchor `2025-09-01` |
| Borrow date | Prefer first drawing; otherwise first due date minus one calendar month, then decision date |
| Payment fallback | Use first actual payment minus one calendar month when the borrowing estimate is absent or not before that payment |
| Payment delay | `actual payment day − scheduled installment day`; positive means late |
| Ordering | Sort by date, customer, borrowing-before-payment order, loan and source-row tie-breaker |
| Balance proxy | Add principal on borrowing; subtract each payment up to that loan's remaining principal; overlapping loans accumulate |

The balance is a derived principal proxy, not a complete financial ledger. Profile fields are retained for reference and excluded from historical prediction inputs.

### Retained populations

| Population | Customers | Historical events | Purpose |
| --- | ---: | ---: | --- |
| Compact source | 6,000 | 295,841 | Rebuild smaller cohorts |
| Pilot | 1,000 | 48,904 | Feature snapshots and model fitting |
| Holdout | 1,000 | 50,067 | Separate-customer replay |
| Larger holdout | 4,000 | 199,090 | Separate-customer replay at K=100/400 |

Pilot strata: **500** customers with >3 loans, **250** with one, **192** with two, **58** with three. All matching event histories are retained. Evaluation IDs exclude the pilot; committed membership manifests preserve the selected IDs.

### Local data schema

| File / field | Meaning |
| --- | --- |
| `customer_profiles.csv` | `customer_id`, occupation, declared income, application loan amount, prior loan count/group, anchor date |
| `event_id`, `customer_id`, `loan_id` | Stable event/customer/loan identifiers |
| `event_date` | Synthetic absolute date preserving the source offset |
| `event_type` | `loan_borrowed` or `loan_debited` (an actual installment-payment row) |
| `previous_loans` | Borrowings already observed; excludes the current new loan on a borrowing row |
| `current_loan_amount` | Aggregate derived outstanding principal after the event |
| `tenure_months` | Loan installment-count/tenure metadata; may be missing |
| `transaction_amount` | Borrowed principal or original payment amount |
| `delay_days` | Payment delay; blank for borrowing rows |
| `customer_records/<id>.json` | Profile and complete offline history for one selected customer |
| `customer_index.json` | Record paths and offline counts; used for storage access, not prediction |

## Preprocessing: histories → fixed-length features

| Rule | Implementation |
| --- | --- |
| Snapshot frequency | Weekly; 26 original snapshot dates from `2025-03-03` through `2025-08-25` |
| Observation end | `2025-09-01` |
| Eligibility | At least 30 days since the customer's first observed event |
| History boundary | Only events dated on/before snapshot date t |
| Rolling window | For w days: `t − w < event date ≤ t` |
| Variable histories | Summarize each history into the same ordered 14-number vector |
| Dates | Convert to elapsed-day differences; raw dates do not enter the model |
| Missing statistics | Preserve `NaN`; the tree model handles missing numerical values |
| Scaling/encoding | No standardization, one-hot encoding or sequence padding |
| Excluded inputs | Customer IDs, profiles, income/occupation, future events/counts/labels, complete-history loan counts and balance |

### Exact feature vector

| # | Feature | Meaning |
| ---: | --- | --- |
| 1 | `days_since_last_event` | Snapshot day minus latest observed event day |
| 2 | `events_last_7_days` | All observed event rows in the trailing 7-day window |
| 3 | `events_last_30_days` | Same, 30 days |
| 4 | `events_last_90_days` | Same, 90 days |
| 5 | `borrowings_last_90_days` | Borrowing rows in that 90-day window |
| 6 | `payments_last_90_days` | Payment rows in that 90-day window |
| 7 | `history_length_days` | Snapshot day minus first observed event day |
| 8 | `mean_payment_gap_days` | Mean interval between distinct observed payment dates |
| 9 | `std_payment_gap_days` | Population standard deviation of those intervals |
| 10 | `mean_delay_days` | Mean of all observed, non-missing payment delays |
| 11 | `std_delay_days` | Population standard deviation of those delays |
| 12 | `last_event_was_payment` | 1 if the latest event is a payment, otherwise 0 |
| 13 | `days_until_expected_payment` | Mean payment gap minus days since latest payment; can be negative |
| 14 | `has_payment_gap_history` | 1 when at least one distinct-date gap exists, otherwise 0 |

- Same-day payment rows count toward event frequency; payment gaps use distinct dates.
- Gap/delay moments use all committed history, not only the trailing 90 days.
- Expected-payment distance is a historical estimate, not a booked appointment or known due date.
- [Reference features](cache_model/features.py) and [incremental features](cache_model/incremental.py) are checked against each other.

## Model, target and training

### Objective

For customer i at snapshot t, the label is **1 if any proxy request occurs in `(t, t + H]`; otherwise 0**.

- Train `f_H(features at t)` with squared-error loss on these binary labels.
- Validation MSE is `mean((label − predicted score)²)`.
- Use the raw prediction as a relative demand score; take the highest K scores.
- No request-count weighting, cost subtraction or record-size division is applied in this current runtime.
- This is supervised regression. Scores are not calibrated probabilities and are not explicitly clipped to `[0,1]`.

### Saved estimator settings

Both artifacts use `sklearn.ensemble.HistGradientBoostingRegressor` with the same settings.

| Hyperparameter | Value | Purpose |
| --- | --- | --- |
| `loss` | `squared_error` | Penalize prediction error |
| `max_iter` | 50 | Boosting iterations; one regression tree each |
| `learning_rate` | 0.05 | Scale each tree's update |
| `max_depth` | 3 | Limit tree depth |
| `max_leaf_nodes` | 7 | Limit tree size |
| `min_samples_leaf` | 30 | Avoid very small leaves |
| `l2_regularization` | 1.0 | Regularize leaf values |
| `max_bins` | 255 | Histogram resolution |
| `max_features` | 1.0 | All features eligible at a split |
| `early_stopping` | `False` | Fit all 50 iterations |
| `warm_start` | `False` | Fit from a fresh estimator |
| `random_state` | 42 | Reproducible estimator randomness |
| Constraints | None | No monotonic or interaction constraints |
| Categorical inputs | None | Input vector is numerical |
| Execution | CPU, one numerical-library thread | Saved training/worker setup |

Early-stopping options such as `validation_fraction` and `n_iter_no_change` remain estimator defaults but are inactive. Parameters are fixed for replay; no current automated tuning/search command is provided.

### Chronology and fitting procedure

1. Build point-in-time vectors from the pilot's weekly snapshots.
2. Recompute the future-request label separately for H=7 and H=14.
3. Assign chronological train/validation windows; never randomly mix future snapshots into training.
4. Drop any training row whose label ends after validation starts; apply the same rule at the validation/test boundary.
5. Fit on training rows only; calculate validation mean squared error (MSE).
6. Save the estimator, feature order, horizon, parameters, row counts and timing metadata with joblib.
7. Freeze the artifacts; runtime replay performs prediction only.

| Saved artifact | Training snapshots | Training rows | Validation snapshots | Validation rows | Validation MSE | Historical fit time* |
| --- | --- | ---: | --- | ---: | ---: | ---: |
| `h7.joblib` | Mar 3–Jun 16, 2025 | 15,919 | Jun 23–Jul 21, 2025 | 5,000 | 0.079281 | 69.62 ms |
| `h14.joblib` | Mar 3–Jun 9, 2025 | 14,919 | Jun 23–Jul 14, 2025 | 4,000 | 0.094603 | 75.16 ms |

- Latest training label end: **2025-06-23**. Validation starts that day and labels end no later than **2025-07-28**.
- H=14 loses one weekly snapshot at each boundary because its label extends farther ahead.
- The original H=7 feature table has 25,919 rows: 15,919 train, 5,000 validation, 5,000 test. H=14 fitting relabels and purges that table.
- Training/validation share pilot identities at different times. Replay evaluates separate customer identities during `(2025-07-28, 2025-09-01]`.
- MSE describes the saved validation labels; it is not a cache hit rate or voice accuracy score.
- *Fit time is the original timed `fit()` call only, on the original machine; it excludes preprocessing/loading and is not a speed guarantee.*

**Training provenance:** these values were read from the shipped joblib bundles and the historical `train_horizons` fitter. That fitter is retained only in a local, Git-ignored development archive. The maintained scripts rebuild features, predict and replay; they do **not** provide an end-to-end retraining CLI. Load joblib files only from trusted sources.

## Incremental features and background execution

| Component | Stored / updated state |
| --- | --- |
| Per customer | First/latest event dates, latest payment, last-event type and version |
| Moments | Online count/mean/M2 for gaps and delays; population variance |
| Rolling queues | Event-day/type metadata for rolling counts; expire on updates |
| Forecast extraction | Filter queues at the requested date without advancing the live ingestion clock |
| Incoming events | Apply once, in chronological order; earlier/out-of-order events are rejected |
| Refresh | Forecast and score **all eligible customers**, not only dirty customers; time alone changes features |
| Model loading | H=7/H=14 models loaded once in the worker, with numerical threads limited to one |
| Checkpoints | Save/load helpers exist; current replay keeps state in memory and does not write a checkpoint each refresh |

The feature store does not hold complete customer JSON records. It updates changed customers incrementally, but read-only forecasts still inspect eligible customer states. The authoritative fixture retains full histories; the replay adapter exposes only the committed prefix and withholds application-time profile data before its anchor.

On a miss, the backend parses the full offline JSON fixture before projecting the committed prefix. It is not a physically point-in-time database.

## Retained results

![Cache hit rates](reports/background_recall/cache_hit_rates.png)

![Absolute hit-rate gains](reports/background_recall/cache_hit_improvement.png)

| Customers / K | Requests per trial | LRU hits | LRU + AR7 | LRU + AR14 | Caller mean ms: LRU / AR7 / AR14 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1,000 / 100 | 629 | 26.39% | 47.11% | 35.03% | 0.927 / 0.818 / 0.885 |
| 4,000 / 100 | 2,601 | 22.22% | 23.44% | 22.94% | 0.920 / 1.261 / 1.027 |
| 4,000 / 400 | 2,601 | 26.87% | 45.82% | 35.05% | 0.800 / 2.619 / 1.803 |

- LRU's largest AR7 hit-rate gain: **+20.72 percentage points** at 1,000/K=100.
- Higher hit rate did not consistently reduce latency; small-cache LFU also has negative hit-rate gains in the graphs.
- [All policies/metrics](reports/background_recall/grand_comparison.csv) · [Methodology](reports/background_recall/benchmark.md) · [Sortable table](reports/background_recall/comparison.html).

### Experiment and metric definitions

| Setting / metric | Definition |
| --- | --- |
| Trial count | Three per policy/workload; policy order rotates |
| Workload | 35 synthetic days, approximately 3.5 seconds of arrivals at 100 ms/day |
| Build lead | 250 physical ms before a scheduled publication boundary |
| Warmup | Pre-test cache history only; OS filesystem warmed equally |
| Hit rate | Hits / all served requests; average of trial hit rates |
| Gain | AR hit rate minus that base policy's hit rate, in percentage points |
| Caller latency | Scheduled arrival → retrieved record; includes queue/wakeup delay and actual contention |
| Service latency | Retrieval function entry → return |
| Miss time | Lookup plus file open/read/UTF-8 decoding, JSON parse, committed-prefix/profile checks and admission |
| Background cost | Feature work, inference, heap, staging reads, measured worker/publisher CPU and submission-to-ready elapsed time |
| Startup | Historical reconstruction/model/fixture preparation reported separately from caller retrieval |
| Swap | Measured reconciliation/validation/reference-swap critical section |
| Percentiles | Mean of per-trial percentiles, not pooled-request percentiles |

- Full refresh duration is **not added** to caller latency. Real CPU/I/O contention and lock waits still affect callers.
- Transport-thread serialization CPU is not separately instrumented; transfer elapsed time and caller impact are measured.
- Larger workloads have more requests within the same compressed calendar, so cross-workload latency is not a population-only scaling experiment.
- Equal K does not equal equal total RAM. Physical peak process memory is not established by logical record-slot counts.

## Setup and commands

Use **Python 3.11** from this directory. Dependencies are pinned in [requirements.txt](requirements.txt).

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts\render_hit_rates.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

| Command | Requirements / effect |
| --- | --- |
| `scripts/render_hit_rates.py` | Reads aggregate CSV; generates hit-rate PNG/SVG and summary CSV; no replay |
| `scripts/benchmark_background.py --case 1000_k100 --repeats 3 --day-ms 100 --lead-ms 250` | Needs local cohorts; overwrites current benchmark outputs |
| Same command with `--case 4000_k100` or `4000_k400` | Select one larger workload; omit `--case` for all three |
| `scripts/render_background_report.py` | Re-render full report; needs local detailed raw traces |
| `scripts/predict_customer.py <id> --as-of 2025-08-01` | H=7 prediction for a pilot customer with ≥30 days of history; may be an in-training identity |
| `scripts/preprocess_data.py` | Build H=7 snapshot vectors/labels from local pilot records; does not train |

### Data and reproduction

Raw/derived financial records and detailed request traces are Git-ignored. Only aggregate evidence, model artifacts and `fixtures/*_membership.json` are distributed. Membership files contain synthetic selection IDs, not profiles, histories or labels.

Optional preparation commands can require substantial disk/RAM; they are **not installation steps** and were not rerun for this documentation:

```powershell
.\.venv\Scripts\python.exe scripts\build_home_credit_sample.py --home-credit-dir C:\path\to\home-credit
.\.venv\Scripts\python.exe scripts\build_training_subset.py
.\.venv\Scripts\python.exe scripts\build_customer_records.py --customers 1000 --include-index fixtures\pilot_membership.json --output-dir data\pilot
.\.venv\Scripts\python.exe scripts\build_customer_records.py --customers 1000 --include-index fixtures\customer_holdout_membership.json --exclude-index data\pilot\customer_index.json --output-dir data\customer_holdout
.\.venv\Scripts\python.exe scripts\build_customer_records.py --customers 4000 --include-index fixtures\customer_holdout_4000_membership.json --exclude-index data\pilot\customer_index.json --output-dir data\customer_holdout_4000
.\.venv\Scripts\python.exe scripts\preprocess_data.py
```

- Source files must match the original tables/order for synthetic IDs and membership manifests to reproduce selection.
- Source data has its own access/usage terms; the project's MIT license does not redistribute those rights.
- Synthetic date anchor, inferred borrow dates, complete-history stratification and same-day bursts limit generalization.
- A clean checkout can regenerate showcase graphs and run pure unit tests; six dataset/trace-dependent checks skip without local fixtures.

## Tests, files and limits

| Location | Purpose |
| --- | --- |
| `cache_model/features.py`, `incremental.py` | Reference features, streaming summaries and checkpoint helpers |
| `cache_model/record_cache.py` | Versioned customer-file adapter and top-K heap |
| `cache_model/background_refresh.py` | Base caches, staged publication and worker |
| `scripts/` | Data builders, preprocessing, prediction, replay and visualization |
| `models/priority/` | Frozen estimators and embedded training metadata |
| `fixtures/` | Original pilot/evaluation membership IDs |
| `reports/background_recall/` | Aggregate JSON/CSV, charts and methodology; detailed raw traces stay local |
| `tests/` | 26 checks: chronology, feature parity, future-data isolation, versions, cache policy, publication, reports and graph calculations |

**Limits:** proxy requests, curated cohorts, only three timing repetitions, no calibrated demand probabilities/confidence intervals, extra AR memory, local-file backend, and no maintained retraining CLI. These are exploratory local results, not production or telephone latency estimates. See [model design](MODEL_DESIGN.md) and the [project overview](../README.md).
