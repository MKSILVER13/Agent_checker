# Current design: background Active Recall

A frozen HistGradientBoostingRegressor predicts the normalized indicator of any customer request during the next H days. There are separate H=7 and H=14 models, with 50 trees, max depth 3, max 7 leaves, learning rate 0.05, L2 regularization 1, minimum leaf size 30, squared-error loss and random seed 42. Fourteen numeric history features are shared with the validated incremental implementation. The H=14 training labels were purged at time-split boundaries. Model metadata is saved with the fitted objects in models/priority/.

The replacement experiment has two independent paths:

1. The caller retrieves records from the active FIFO/LRU/LFU cache; real misses read local JSON and are admitted according to that base policy.
2. A spawned worker incrementally consumes only committed history, extracts read-only forecast features, forecasts priorities, selects top K, and loads staging records. A publisher reconciles writes and changes the active reference. The previous cache remains available until publication succeeds.

AR7 combines H=7 with weekly refresh; AR14 combines H=14 with fortnightly refresh. These are joint configurations. The background build, foreground service, publication critical section and resource use are separately measured. No total-refresh penalty is added to the caller path. CPU/I/O contention and any actual lock wait are naturally included in measured caller latency.

The benchmark uses a synthetic paced arrival schedule derived from day-level loan events. Caller latency includes backlog and OS wakeups; service latency isolates the retrieval operation. A compressed deadline can be missed even though a real weekly schedule would have ample physical time. Lead time and load are configurable, late builds are reported, and no result implies zero-cost refresh.

Historical development snapshots are kept only in a local, Git-ignored archive; they are not part of the public runnable interface. Current comparison outputs are in reports/background_recall/. See README.md for commands, metrics, data limitations and the complete implementation layout.
