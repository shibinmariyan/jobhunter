# Job Hunter implementation plan

Job Hunter discovers vacancies that match a candidate's résumé and preferences. Candidates open the original listing and apply directly.

| Stage | Capability |
| --- | --- |
| P0 | Résumé onboarding, profile preferences, local archive and dashboard |
| P1 | Résumé-derived location, source integrations, matching, verification signals and deduplication |
| P3 | Recurring searches, configurable session target, checkpoint/resume and search history |
| P5 | Discovery metrics, lookup counts and provider coverage |

Application draft preparation and form assistance have been retired from the user-facing workflow. Existing encrypted archive records remain accessible for recovery.

## Acceptance checks

- Import a résumé and confirm the detected location.
- Configure roles, preferred locations, work types, compensation and visa preferences.
- Discover and deduplicate matching listings from configured sources.
- Show original listing links, source coverage and new match counts.
- Run recurring searches using the configured schedule and session target.
- Verify that search sessions generate no application packets or application status events.
