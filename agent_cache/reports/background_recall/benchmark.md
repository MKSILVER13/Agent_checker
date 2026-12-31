# Background Active Recall comparison

Caller latency and background resource costs are separate. These are newly measured concurrent results; previous calculations are archived.

3 paced replays per configuration; synthetic day = 100.0 ms; refresh lead = 250.0 ms. AR7 uses H=7 with seven-day refresh; AR14 uses H=14 with fourteen-day refresh. Both model parameters and the chosen configurations are fixed for this exploratory comparison.

![Grand comparison](grand_comparison.png)

## 1,000 customers, 100 active cache slots

| Method | Caller mean ms | p95 ms | p99 ms | Hit rate | BG elapsed ms | BG measured CPU ms | BG reads | Swap p95 ms | Late builds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No cache | 1.022 | 1.574 | 1.955 | 0.0% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO | 0.912 | 1.528 | 2.045 | 26.1% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO+AR7 | 0.804 | 1.517 | 2.377 | 50.6% | 262.2 | 182.3 | 500.0 | 0.3949 | 0.0 |
| FIFO+AR14 | 0.873 | 1.557 | 2.149 | 36.8% | 193.6 | 140.6 | 300.0 | 0.4120 | 0.0 |
| LRU | 0.927 | 1.565 | 2.083 | 26.4% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LRU+AR7 | 0.818 | 1.474 | 2.206 | 47.1% | 264.8 | 187.5 | 500.0 | 0.3761 | 0.0 |
| LRU+AR14 | 0.885 | 1.518 | 1.998 | 35.0% | 185.3 | 135.4 | 300.0 | 0.3006 | 0.0 |
| LFU | 0.913 | 1.583 | 1.914 | 29.7% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LFU+AR7 | 0.834 | 1.509 | 2.472 | 46.7% | 275.1 | 208.3 | 500.0 | 0.4528 | 0.0 |
| LFU+AR14 | 0.934 | 1.625 | 2.359 | 36.6% | 210.7 | 140.6 | 300.0 | 0.3789 | 0.0 |

## 4,000 customers, 100 active cache slots

| Method | Caller mean ms | p95 ms | p99 ms | Hit rate | BG elapsed ms | BG measured CPU ms | BG reads | Swap p95 ms | Late builds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No cache | 3.234 | 24.302 | 31.116 | 0.0% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO | 2.086 | 11.259 | 13.068 | 22.3% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO+AR7 | 1.267 | 2.181 | 16.004 | 23.7% | 693.1 | 552.1 | 500.0 | 0.3969 | 0.0 |
| FIFO+AR14 | 1.037 | 1.906 | 5.253 | 23.0% | 437.2 | 364.6 | 300.0 | 0.5219 | 0.0 |
| LRU | 0.920 | 1.726 | 2.552 | 22.2% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LRU+AR7 | 1.261 | 2.172 | 14.703 | 23.4% | 688.4 | 552.1 | 500.0 | 0.5897 | 0.0 |
| LRU+AR14 | 1.027 | 1.640 | 8.890 | 22.9% | 388.9 | 307.3 | 300.0 | 0.4936 | 0.0 |
| LFU | 0.847 | 1.523 | 1.990 | 23.7% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LFU+AR7 | 1.273 | 2.206 | 14.598 | 23.6% | 679.5 | 546.9 | 500.0 | 0.5297 | 0.0 |
| LFU+AR14 | 1.123 | 1.782 | 10.857 | 23.3% | 442.7 | 333.3 | 300.0 | 0.4401 | 0.0 |

## 4,000 customers, 400 active cache slots

| Method | Caller mean ms | p95 ms | p99 ms | Hit rate | BG elapsed ms | BG measured CPU ms | BG reads | Swap p95 ms | Late builds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| No cache | 9.697 | 43.558 | 47.388 | 0.0% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO | 1.118 | 2.634 | 8.725 | 26.5% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| FIFO+AR7 | 2.385 | 12.318 | 41.719 | 47.8% | 1592.0 | 1109.4 | 2000.0 | 1.2513 | 4.0 |
| FIFO+AR14 | 2.071 | 1.909 | 50.710 | 35.5% | 1055.2 | 708.3 | 1200.0 | 1.1126 | 2.0 |
| LRU | 0.800 | 1.477 | 1.897 | 26.9% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LRU+AR7 | 2.619 | 13.820 | 46.113 | 45.8% | 1730.1 | 1171.9 | 2000.0 | 1.4916 | 4.0 |
| LRU+AR14 | 1.803 | 2.024 | 38.160 | 35.1% | 1126.0 | 760.4 | 1200.0 | 1.3095 | 2.0 |
| LFU | 0.846 | 1.582 | 2.083 | 30.1% | 0.0 | 0.0 | 0.0 | 0.0000 | 0.0 |
| LFU+AR7 | 2.525 | 14.937 | 41.819 | 44.8% | 1553.4 | 1057.3 | 2000.0 | 1.0668 | 4.0 |
| LFU+AR14 | 4.949 | 23.690 | 55.006 | 35.9% | 1281.6 | 812.5 | 1200.0 | 1.3933 | 2.0 |

## Reading these results

Caller latency runs from scheduled arrival to retrieved record, so it includes request backlog, OS wakeup delays, file reads, lock waits and real contention. Service latency starts when get() is entered and is available separately in the CSV. Actual swap critical sections are included only through their effect on concurrent calls; the full background build duration is never added to a caller response.

Background elapsed totals sum submission-to-ready build intervals, including IPC/queueing. Measured CPU covers worker function and publisher thread; executor transport-thread serialization/deserialization CPU is not separately instrumented. Its elapsed time and effect on callers are still measured. Initial prebuilt snapshots count as background work; historical reconstruction and foreground cache warming are separate CSV fields. There is no checkpoint write per refresh: the live feature state can be reconstructed from the authoritative journal after restart.

The 35-day trace is compressed to seconds. File loads take physical time, so builds can miss a compressed deadline; the old cache keeps serving and late readiness is reported. Change --day-ms and --lead-ms to test a different load/lead-time regime. Results average per-run means/percentiles; raw runs retain variability and concurrent-build call subsets. Latency chart panels use a labeled log scale when needed to show widely separated values.

A larger hit rate need not improve p95 if background I/O or CPU causes contention. AR also requires extra memory for staging, incremental features and the model/process. Reported logical record slots do not measure full physical RAM or serialization copies.

Methodology:

- Actual caller thread, separate spawned builder process, and publisher thread run concurrently. No refresh duration is added to caller latency.
- Caller latency is scheduled arrival to record retrieval, including queue/wakeup time, lock waits, file I/O and actual contention. Service latency separately measures get() start to completion. Transaction updates occur after the response boundary and can affect later requests.
- A declared synthetic within-day arrival schedule preserves source order because real call timestamps do not exist. Compressed-day pace is configurable; these are local retrieval microbenchmarks, not telephone round trips.
- All methods warm the active cache using only pre-test requests. Initial AR construction occurs before request arrivals and is counted as background work; its publication still uses the measured swap path. Regular builds start before scheduled noon, and late-ready snapshots publish when ready while the old cache continues serving.
- AR7 means H=7 days with seven-day refresh cadence; AR14 means H=14 with fourteen-day cadence. These are joint configurations, not an isolated horizon experiment. Top-K selection uses the frozen original models, no parameter tuning on evaluation customers.
- Each base method admits real misses. AR periodically replaces its active membership with model-selected records; the base FIFO/LRU/LFU policy operates between swaps. LFU uses resident access counts, reset to one for newly admitted/prefetched entries; ties use oldest access order.
- Builder consumes only the committed event prefix captured at submission. Feature maintenance and read-only forecast extraction, inference, bounded-heap selection, selected-file loads and worker CPU are background costs. Parent turnaround also includes IPC/queueing. Forecast extraction does not advance the ingestion clock. Background feature state is kept in memory and can be reconstructed from the source journal; no per-refresh checkpoint writes are performed.
- Writes arriving during a build are replayed into staging under a measured publication lock, versions are validated, and active reference is swapped. Lock reconciliation is O(K + deltas), not literally zero. Failed validation leaves the old active cache intact.
- Caller file reads and speculative background reads are reported separately. Background startup/history reconstruction and foreground warm initialization are separate from caller latency. Equal active capacity allows extra staging/feature/model/process memory; logical record-slot counts are not physical RAM measurements.
- OS filesystem is warmed equally. Repeated timing runs rotate method order; readiness and hits can vary with scheduling. Percentile summaries average per-trial percentiles. No future-request labels are used by the runtime builder.
- Source loan events are proxy requests with inferred dates and customer-grouped same-day rows. The cohorts and dates have been examined previously; this comparison is exploratory and not independent production evidence.
