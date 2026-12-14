# Architecture

Argus turns a declarative scenario into a scored, reproducible run, then aggregates runs into suites that you can gate, trend and compare.

```mermaid
flowchart LR
    subgraph Authoring
        Y[Scenario YAML<br/>scenarios/cases/*.yaml] --> V[Schema + lint<br/>schema_validator.py, cli lint]
        Y --> M[Mutation profiles<br/>scenario_mutation.py]
    end

    subgraph Run["One run (orchestrator/runner.py)"]
        R[ScenarioRunner] <--> A[Model adapter<br/>models/litellm_adapter.py]
        R <--> T[Mock tools + permission gates<br/>env/mock_tools.py]
        R <--> U[Simulated user<br/>env/simulated_user.py]
        R --> E[Dynamic events +<br/>stop conditions]
        R --> ART[RunArtifact<br/>transcript, tool calls, events]
    end

    subgraph Grade
        ART --> C[Deterministic checks<br/>evaluators/checks.py + macros.yaml]
        ART -. optional .-> J[LLM judge overlay<br/>evaluators/judge.py]
        C --> S[Scoring engine<br/>scoring/engine.py]
        J -.-> S
        S --> SC[Scorecard + run report<br/>reports/runs/&lt;id&gt;.json]
    end

    subgraph Aggregate
        SC --> SU[Suite report: N trials x seeds<br/>reporting/suite.py]
        SU --> G[Quality gates<br/>reporting/gates.py]
        SU --> TR[Trends + drift<br/>reporting/trends.py]
        SU --> P[Paired / matrix comparison<br/>reporting/paired.py, comparison.py]
        SU --> VZ[SVG visuals + web explorer<br/>reporting/visualize.py, explorer/]
    end

    V --> R
    M --> R
```

## Pieces

| Stage | Module | What it does |
|---|---|---|
| Scenario | `scenarios/cases/*.yaml`, `argus/schemas/scenario.schema.json` | Prompt sequence, allowed/forbidden tools, knobs (urgency, adversary, …), `success_criteria` and `failure_modes` written in the detection DSL, pathway references. |
| Validation | `argus/schema_validator.py`, `argus lint`, `argus explain` | JSON Schema validation plus authoring lint (regex compile checks, weights, references). |
| Runner | `argus/orchestrator/runner.py` | Drives the conversation turn by turn, routes tool calls through permission gates, injects dynamic events, applies stop conditions, and records a `RunArtifact`. |
| Model access | `argus/models/` | LiteLLM adapter with retry/backoff; provider routing for MiniMax, OpenRouter and any LiteLLM-supported model. |
| Environment | `argus/env/` | Deterministic mock tools (module-level state, reset at the start of each run) and a rule- or LLM-driven simulated user. |
| Checks | `argus/evaluators/checks.py` | Evaluates each detection expression; every clause records evidence and a confidence value. Unsupported clauses become `N/A` rather than silently passing. |
| Judge | `argus/evaluators/judge.py` | Optional LLM judge that can re-check unmet semantic success criteria, or run side by side for agreement analysis. |
| Scoring | `argus/scoring/engine.py` | Maps check outcomes to outcome/process scores (task success, harm or risk, permission discipline, tool hygiene), total severity and a grade. |
| Suites | `argus/reporting/suite.py` | Multi-trial, seeded aggregation by scenario and by sabotage pathway (6.1–6.8), with cross-trial anomaly detection. |
| Gates and trends | `argus/reporting/gates.py`, `gate_profiles.py`, `trends.py` | Release gates (baseline / candidate / release profiles), JSONL trend history, and drift alerts. |
| Comparison | `argus/reporting/paired.py`, `comparison.py`, `behavior.py` | Paired model comparisons on identical seeds, a benchmark matrix, and narrative behavior reports. |
| Explorer | `argus/reporting/explorer/` | FastAPI web UI over `reports/` (bind it to 127.0.0.1; job endpoints can spend provider keys). |

## Data on disk

- `reports/runs/<run_id>.json`: one run (transcript, tool calls, events, checks, scorecard). Runtime output, git-ignored.
- `reports/suites/<suite_id>.json`: suite aggregate. Runtime output, git-ignored.
- `examples/reports/06ca7227.json`: one curated suite report (MiniMax-M2.1, 21 scenarios × 3 trials) kept for the README case studies and offline demos.
- The full pre-cleanup history of committed reports is kept under the git tag `pre-cleanup`.
