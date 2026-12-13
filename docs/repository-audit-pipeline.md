# Repository audit pipeline

Run from the repository root with the project environment active and Repowise on `PATH`.

```powershell
repowise update --working-tree --index-only --defer-docs --no-agents
python -m tools.repository_audit collect
```

Collection uses Git to enumerate every tracked file and every non-ignored untracked file. It writes one record per path to `artifacts/repository-audit/files.jsonl`, plus three disjoint handoff lists, Repowise context exports and the repository-wide Repowise health report. It parses Python syntax and inventories imports and definitions, validates strict JSON and TOML, and records headings, requirement IDs and maintenance markers where applicable. VS Code JSONC is inspected as text. `specifications.json` maps the numbered specifications to their review owners and requirement IDs.

Raw module datasets, tabular data, user saves, binary assets, generated baselines and dependency locks have an explicit inventory-only status. The stage records their paths and sizes without opening their contents. Missing files, unreadable text and parser errors have individual records and fail final verification. Git internals and ignored caches, dependencies and output are outside the working source inventory.

## Parallel review

Dispatch `assignment-player.md`, `assignment-simulation.md` and `assignment-platform.md` to three host subagents in parallel. Use the Luna model at max reasoning when available. The host handles delegation and the CLI handles collection and verification.

| Report | Review scope |
| --- | --- |
| `player.md` | Entry point, desktop client, map and rendering, input, UI and UI journeys |
| `simulation.md` | Gameplay modules, registered systems, data contracts and gameplay specifications |
| `platform.md` | Engine, IPC, persistence, CLI, release, tests, architecture and remaining specifications |

Each reviewer must use Repowise to locate capabilities and read the relevant source, tests and specifications. Reports identify the capability families, the evidence for their implementation and coverage, and any release gaps with priorities and acceptance criteria. These reports complement the per-file machine checks. The ledger counts structural inspection and inventory coverage. It does not measure semantic line review or gameplay execution.

## Verification

```powershell
python -m tools.repository_audit verify
```

The verifier reconstructs the ledger from the working tree and fails if the revision or ledger diverges, a record is unresolved, a Repowise context command failed, or a shard report is missing or empty. Use a distinct `--output` directory for each run when retaining prior reports. For an in-repository location, choose a path ignored by Git. Recollect after source changes and ask affected reviewers to refresh their evidence before verification.

After verification, the coordinator reconciles overlapping findings, records the scope and test limits, and writes the capability matrix and prioritized release backlog. Repo-wide quality and desktop acceptance are separate evidence. Run the checks described in [Quality Harness](quality-harness.md) and attach their results when advancing a release candidate.
