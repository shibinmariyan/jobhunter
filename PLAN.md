# First sprint acceptance plan

1. Keep fixture jobs separate from real sources. Simulate four qualified roles, an alias, a closed role, exclusions, history, an unknown entity and a blocked page. Expect four new, gap six, then four reserves.
2. Exercise the prepare entry point with network access denied. No remote destinations, credentials, browser, application actions or cron.
3. Preview a local source without writing records. Bind commit to bytes and tracker revision, atomically reject conflicts, retain prior events and encrypt source data. Fail closed for unfamiliar Markdown layouts.
4. Render an engineering fixture from exact evidence. Fail changed claims, PDF text loss or overflow. Keep draft status and reuse intact artifacts.
5. Inspect the dashboard, document and audit manually. Before production, arrange independent security, reliability and claim review, confirm tracker format, recovery, providers, budget and host.


## Parallel implementation workstreams

The Python CLI and encrypted SQLite archive are the shared foundation. Independent modules can be developed in parallel, with the CLI used to integrate and verify the interfaces.

| Stage | Owned capability | Integration dependency |
| --- | --- | --- |
| P0 | Required résumé onboarding, archive integrity diagnostics, candidate configuration and history export | Archive foundation |
| P1 | Résumé-derived local discovery, verification signals, lookup budget, assessment and source coverage | P0 profile and history |
| P2 | Deterministic résumé drafts, evidence validation, local PDF/DOCX and packet audit | P0 registry, selected job snapshot |
| P3 | Durable run lease, checkpoint/resume, private run reports and backup verification | P1 search report and P2 packet preparation |
| P4 | Offline field/attachment preview, explicit packet-bound approval and revocation | P2 packet validation |
| P5 | Aggregate discovery outcomes, latency and lookup measurements | P1 run records |

P1, P2 and P3 were implemented concurrently and integrated through the CLI. P4 is initially a local synthetic review capability; live assisted forms require provider-specific approval and verification. P3 deployment remains opt-in after testing several scheduled dry runs. P5 optimization follows measured behavior.
