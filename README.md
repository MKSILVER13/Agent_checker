# Verified Voice Forms & Active Recall

Two Python prototypes exploring reliable voice workflows and predictive customer-record caching.

The voice assistant collects a form over a real phone call and verifies local storage before its tools report success. The cache experiment asks whether periodically anticipating customer demand can improve the records available in memory while requests continue to run.

| Component | What it does | Start here |
| --- | --- | --- |
| **Verified voice forms** | Vonage ↔ Gemini Live audio, caller confirmation, field validation, JSON readback, corrections, deferred fields and date suggestions | [Calling agent](calling_agent/README.md) |
| **Background Active Recall** | FIFO/LRU/LFU plus learned background selection, incremental history features and version-checked cache publication | [Cache experiment](agent_cache/README.md) |

These components run independently. The live voice assistant does not yet use the experimental cache. This is an independent portfolio project inspired by voice-agent reliability; it has no Telli service integration.

## What the project demonstrates

**Closed-loop verification.** A successful write response is followed by a readback. Completion checks compare required fields with the values verified during the call. Malformed data, failed saves, unreadable records and later mismatches produce incomplete results.

**Caller-controlled collection.** The caller can defer a field, return to it, correct an answer, or reject date suggestions. Deterministic helpers track the workflow and provide fresh groups of three weekday suggestions. They do not check availability or book appointments.

**Background memory preparation.** A separate worker updates history features, predicts demand, selects records with a bounded top-K heap and builds a staging cache. The existing cache continues serving requests. Publication reconciles intervening writes and verifies versions before swapping the active reference.

“Active Recall” is the project's name for this cache-refresh policy. The contribution here is the implementation and measured comparison; the project does not establish that predictive caching is a new research idea.

## Cache hit-rate results

![Cache hit rates for FIFO, LRU and LFU with and without Active Recall](agent_cache/reports/background_recall/cache_hit_rates.png)

![Absolute cache hit-rate gains over each replacement baseline](agent_cache/reports/background_recall/cache_hit_improvement.png)

The graphs include every retained workload and FIFO/LRU/LFU baseline. Gains are **percentage points**, calculated as `AR hit rate − baseline hit rate`. For example, LRU increased from 26.39% to 47.11% at 1,000 customers/K=100: **+20.72 percentage points**.

| Customers / cache slots | LRU hit rate | LRU + AR7 | Gain | Mean local caller latency: LRU → AR7 |
| --- | ---: | ---: | ---: | ---: |
| 1,000 / 100 | 26.39% | 47.11% | +20.72 pp | 0.927 → 0.818 ms |
| 4,000 / 100 | 22.22% | 23.44% | +1.22 pp | 0.920 → 1.261 ms |
| 4,000 / 400 | 26.87% | 45.82% | +18.94 pp | 0.800 → 2.619 ms |

**A higher hit rate did not consistently lower caller latency.** Background resource contention, publication waits and queueing remain visible in the timings. Full background build time is reported separately and is never added as an artificial caller penalty.

These are means of three local replays on loan/payment events used as proxy requests. Each replay covers 35 calendar days compressed at 100 ms/day, with 250 ms preparation lead and a warm filesystem. The larger workloads contain more requests in that interval, so cross-workload latency is not a controlled population-only scaling test. AR7 uses both a seven-day prediction horizon and a seven-day refresh cadence; AR14 changes both to fourteen days. These measurements are exploratory, with no confidence intervals or production latency claim.

[All metrics (CSV)](agent_cache/reports/background_recall/grand_comparison.csv) · [Full methodology](agent_cache/reports/background_recall/benchmark.md) · [Sortable local table](agent_cache/reports/background_recall/comparison.html)

## Run locally

Use **Python 3.11**, the version checked for both components. Each component has its own environment and requirements.

### Cache charts and tests — no API account required

From the repository root, in PowerShell:

```powershell
cd agent_cache
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\render_hit_rates.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The chart command reads the committed aggregate CSV; it does not run a benchmark or rebuild data. Tests requiring local datasets or detailed traces skip when those files are absent. See the [cache guide](agent_cache/README.md) for optional data preparation and benchmark commands.

### Live voice assistant

From the repository root:

```powershell
cd calling_agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Fill .env using your own credentials, then:
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe main.py
```

Live calls require a Vonage Voice application/private key/number, Gemini Live access, and a public HTTPS tunnel forwarding to the server. Calling and model use can incur charges. Tests run offline and do not place calls. Follow the [voice setup guide](calling_agent/README.md) before using the outbound-call command.

## Architecture

The project has two independent execution paths. The voice runtime handles real conversations; the cache runtime evaluates record retrieval against replayed requests.

### 01 · Live voice and verified form storage

The live voice agent follows this workflow: load the form schema, collect or defer fields, clarify answers, offer fresh dates, validate, save and read back, then confirm completion or offer handoff.

<p align="center">
  <a href="calling_agent/voice_form_state_diagram_by_agent.png">
    <img src="calling_agent/voice_form_state_diagram_by_agent.png" alt="Live voice agent workflow: field collection, deferral, date suggestions, clarification, validation, JSON readback, completion and handoff" width="760">
  </a>
</p>

**Completion gate:** all required fields must still match their verified values in the current JSON record. Tool failures return clarification, bounded retry or handoff guidance. Date suggestions do not reserve calendar availability; handoff is guidance rather than an automated transfer.

### 02 · Active Recall and cache publication

Foreground retrieval and background preparation run concurrently. The active cache keeps serving while the worker builds its replacement; publication catches up intervening writes before checking versions and swapping references.

![Active Recall architecture: foreground retrieval, background preparation and version-checked publication](docs/assets/cache-architecture.png)

[Open scalable architecture diagram](docs/assets/cache-architecture.svg)

<details>
<summary>View editable Mermaid schematic</summary>

```mermaid
%%{init: {"theme": "base", "themeVariables": {"fontFamily": "Segoe UI, Arial, sans-serif", "fontSize": "14px", "lineColor": "#64748b", "primaryTextColor": "#0f172a"}, "flowchart": {"curve": "linear", "nodeSpacing": 28, "rankSpacing": 45}}}%%
flowchart LR
    subgraph FOREGROUND["FOREGROUND · request path"]
        direction TB
        REQUEST(["Proxy record request"])
        ACTIVE["Active cache<br/>FIFO / LRU / LFU"]
        FILES[("Customer JSON files")]
        RESPONSE(["Return record"])
        REQUEST --> ACTIVE
        ACTIVE -->|"Hit"| RESPONSE
        ACTIVE -->|"Miss · read + admit"| FILES
        FILES --> RESPONSE
    end

    subgraph BACKGROUND["BACKGROUND · separate worker process"]
        direction TB
        HISTORY["Committed event prefix"]
        FEATURES["Incremental feature store<br/>Read-only forecast snapshot"]
        MODEL["Frozen demand model<br/>H = 7 or 14 days"]
        TOPK["Bounded top-K heap"]
        STAGING[("Staging records")]
        HISTORY --> FEATURES --> MODEL --> TOPK --> STAGING
    end

    subgraph PUBLICATION["PUBLICATION · measured critical section"]
        direction TB
        CATCHUP["Replay writes since<br/>the build snapshot"]
        VERSIONS{"Versions match?"}
        SWAP["Swap active reference"]
        KEEP["Retain current cache"]
        CATCHUP --> VERSIONS
        VERSIONS -->|"Yes"| SWAP
        VERSIONS -->|"No"| KEEP
    end

    RESPONSE -.->|"Commit event after retrieval"| HISTORY
    STAGING --> CATCHUP
    SWAP -->|"Publish ready snapshot"| ACTIVE

    classDef request fill:#f1f5f9,stroke:#64748b,color:#0f172a,stroke-width:1.5px
    classDef active fill:#dbeafe,stroke:#2563eb,color:#1e3a8a,stroke-width:2px
    classDef worker fill:#ecfdf5,stroke:#059669,color:#064e3b,stroke-width:1.5px
    classDef model fill:#ede9fe,stroke:#7c3aed,color:#4c1d95,stroke-width:1.5px
    classDef data fill:#eff6ff,stroke:#0284c7,color:#0c4a6e,stroke-width:1.5px
    classDef check fill:#fffbeb,stroke:#d97706,color:#78350f,stroke-width:1.5px
    class REQUEST,RESPONSE request
    class ACTIVE active
    class HISTORY,FEATURES,TOPK worker
    class MODEL model
    class FILES,STAGING data
    class CATCHUP,VERSIONS,SWAP,KEEP check
    style FOREGROUND fill:#f8fafc,stroke:#cbd5e1,stroke-width:1px
    style BACKGROUND fill:#f0fdf4,stroke:#bbf7d0,stroke-width:1px
    style PUBLICATION fill:#fffdf5,stroke:#fde68a,stroke-width:1px
```

</details>

**Measurement boundary:** caller latency includes retrieval, queueing and actual contention. Background CPU, I/O and construction time are reported separately. The two prototypes are not yet connected through a shared customer-memory service.

<details>
<summary>Regenerate the cache architecture artwork</summary>

From the repository root, using the cache component's environment:

```powershell
.\agent_cache\.venv\Scripts\python.exe docs\render_architecture.py
```

The generator writes the cache architecture PNG/SVG pair. The live voice agent uses the supplied workflow image, which is kept unchanged.

</details>

## Repository layout

```text
Agent_checker/
  README.md                  # Project overview and measured results
  LICENSE                    # MIT license for project code
  docs/                      # Architecture artwork and its renderer
  calling_agent/
    main.py, live/            # Voice bridge, deterministic helpers and form store
    tests/                   # Offline workflow/storage checks
    .env.example             # Placeholder configuration
  agent_cache/
    cache_model/, scripts/   # Features, background refresh and report tools
    tests/, fixtures/        # Unit checks and synthetic cohort membership
    models/priority/         # Frozen H=7/H=14 model artifacts
    reports/background_recall/ # Aggregate evidence and images
```

Datasets, detailed request traces, call records, transcripts, logs, credentials, private keys, virtual environments and historical archives stay local and are excluded from Git. Source datasets are not redistributed; see the [data instructions](agent_cache/README.md#data-and-reproduction). Model artifacts are Python/joblib files; load only trusted artifacts.

## Limits and next steps

- The voice gatherer is an LLM; tool checks constrain returned results, but spoken compliance with instructions still needs live evaluation.
- The validator is synchronous deterministic Python, not a second autonomous LLM. It cannot independently recover a caller's true intention from a mishearing.
- Handoff is a tool result and spoken instruction; automated human transfer is not implemented.
- The voice and cache prototypes are not integrated. There is no shared customer identity or cross-call memory service yet.
- Cache capacity is measured in records. Active Recall also uses staging, model, feature and process memory, so equal slots do not mean equal total RAM.
- The fitted cache models use 14 history features and are frozen for evaluation. Current scripts support prediction, preprocessing and replay; a complete retraining CLI is not provided.

Project code is [MIT licensed](LICENSE). External datasets and services retain their own terms.
