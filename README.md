# Job Hunter

Job Hunter is a candidate-independent, local-first job search and application tracker. Set your own target roles, locations, skills and employer boards, find matching vacancies, review official job links and record application progress.

## Quick start

Install Python 3.10 or newer, clone or download the project, then open a terminal in the project directory. Place your PDF or DOCX résumé in the `resume/` folder first. Multiple résumé versions are supported. Git ignores personal files in `resume/` and `docs/`.

**Linux / macOS**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python job_hunter.py onboard
```

**Windows PowerShell**

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe job_hunter.py onboard
```

Use `.\.venv\Scripts\python.exe` in place of `python` for the commands below on Windows.

The first candidate step is to submit a résumé using `onboard`. The default input is the project `resume/` folder. For an existing `docs/` folder, use `python job_hunter.py onboard docs`. You can also pass an individual file or a different folder. The command initializes the local archive and stores the résumé and extracted registry encrypted on your machine. PDF extraction requires Poppler's `pdftotext` on PATH. Search configuration, manual discovery and scheduled runs require a successfully submitted résumé.

## Use your résumé location

After submitting your résumé, review its extracted location before configuring a search. Job Hunter reads the contact header locally and uses a reported city, state or province, and country when available. Inspect the extracted location with:

```sh
python job_hunter.py locate
```

After reviewing the location, configure your search:

```sh
python job_hunter.py configure --role "Software Engineer" --board greenhouse:stripe:Stripe
```

If your location has changed, or the résumé location is incomplete or conflicting, set it manually using `--country "India" --country-code in --state "Maharashtra" --city "Pune"`. Manual fields replace the résumé-derived region. The state and city are used as local matching terms. Repeat `--location` to add other target locations, or use `--all-locations` for an unrestricted regional search. Résumé extraction runs offline and uses the reported contact location, which may need updating after a move. Re-run configure after updating your résumé location.

### Regional job discovery

Adzuna searches multiple employers by role and state in supported countries. Register for an [API account](https://developer.adzuna.com/), then set the `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` environment variables in your terminal. Keep credentials private. Example using manual location:

```sh
python job_hunter.py configure --role "Software Engineer" --country "India" --country-code in --state "Maharashtra" --city "Pune" --source adzuna
python job_hunter.py search
```

The API receives your role, country code and state. It requires its own credentials, country coverage and usage limits. Results remain for personal local use, with original application links.

## Configure your search

Here is an example using public employer boards. Replace the roles, locations and employers with your own preferences.

```sh
python job_hunter.py configure --role "Software Engineer" --role "Developer" --location "Remote" --skill "Python" --skill "React" --board greenhouse:stripe:Stripe
python job_hunter.py search
```

Each board uses `provider:slug:employer`. You can repeat options to add roles, locations, skills, boards and excluded employers. Use `--exclude "Employer Name"` to exclude a company. Use `--all-locations` and omit `--location` to search every location. Re-running configure replaces your search preferences.

Supported board formats:

- Greenhouse: `greenhouse:slug:Employer Name`. Find the slug after `boards.greenhouse.io/` or `job-boards.greenhouse.io/` in the employer's public board URL. [API documentation](https://docs.greenhouse.io/job-board)
- Lever: `lever:slug:Employer Name` for `jobs.lever.co/slug`, or `lever-eu:slug:Employer Name` for EU job boards. [API documentation](https://github.com/lever/postings-api)

- Ashby: `ashby:slug:Employer Name`. [API documentation](https://developers.ashbyhq.com/docs/public-job-posting-api)
- SmartRecruiters: `smartrecruiters:slug:Employer Name`. [API documentation](https://developers.smartrecruiters.com/docs/endpoints)
- Workable: `workable:slug:Employer Name`. [API documentation](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page)

Optional remote feeds can be selected with `--source remoteok --source wwr --source himalayas --include-remote`. When a regional profile is present, remote matches are opt-in and screened against available eligibility information. Broad regional and timezone restrictions may require manual review. Every search is bounded, and capped paginated results are marked as partial.

Open the HTML report path printed by the search command in your browser. The discovery run has a shared budget of 80 external HTTP lookups, including provider pagination and detail requests. A feed result does not establish an employer-confirmed opening. Unresolved employer identity, essential technical requirements, practical fit and work authorization are marked HOLD; historical jobs are excluded from the qualified queue. The report shows new matches, previously seen listings, application history and the result of each board check. Role and location filters use case-insensitive substring matching. Skill matches are keywords found in posting descriptions. Check the listing for eligibility, role requirements, compensation and location restrictions before applying.

Job Hunter searches configured employer boards and optional public feeds on demand. Adzuna requires API credentials. Providers receive normal network request information, and Adzuna receives the search terms described above. Résumés stay local. A failed source is reported in the coverage section. Job Hunter does not automatically submit applications.

## Track applications

```sh
python job_hunter.py mark --url https://example.org/job/123 --status submitted
python job_hunter.py history
```

Supported statuses include shortlisted, submitted, interviewing, rejected, offer, withdrawn, skipped and closed. History is private.

## Update or import multiple résumés

Use `import-resumes` to preview and commit a new résumé collection or an individual PDF/DOCX. Store personal résumé files outside the project directory.

```sh
python job_hunter.py import-resumes /path/to/resumes --dry-run
python job_hunter.py import-resumes /path/to/resumes --commit PREVIEW
python job_hunter.py candidate
```

Replace PREVIEW with the returned token. The optional `--mapping` JSON file can supply source-linked claims, résumé variants, review questions and preferences. The default import retains source text and originals, with no inferred claims.

Existing users can import compatible Markdown tracker and evidence-bank exports with `import-career`, and the older `import` command accepts individual source documents. Run each command with `--help` for its options.

## Confirm a job review

View the private search report including job IDs, snapshot hashes and assessment reasons:

```sh
python job_hunter.py search-report
```

When you have independently reviewed the employer identity, essential qualifications, practical terms, work authorization and any risk signals for a current employer ATS listing, record your explicit confirmation. Use the exact run ID, job ID and snapshot hash returned by the preceding command. Use evidence IDs from your imported registry or a private text file containing your own review evidence.

```sh
python job_hunter.py confirm-review --run-id RUN_ID --job-id JOB_ID --snapshot-hash SNAPSHOT_HASH --confirm-employer-identity --confirm-technical-fit --confirm-practical-fit --confirm-work-authorization --confirm-risk-reviewed --evidence-note-file /path/to/private/review.txt
```

A later search reuses a confirmation only if the current verified listing, search profile and evidence version still match. Feed-only listings require official opening verification. The dashboard reports the actual number of new qualified jobs, its gap from ten, and the HOLD reasons.

## Generate a private application draft

Install LibreOffice Writer (the `soffice` executable) and Poppler (`pdftotext`). Import your résumé collection and configure your search first. Pick a job URL from the latest search result.

```sh
python job_hunter.py prepare --url https://example.org/job/123 --variant engineering
```

Available templates are engineering, architecture and applied-ai. If your registry has several résumé versions, map variants during import or select one using `--source "My Resume.docx"`. Drafts use exact source text and source-linked evidence; the DOCX, PDF and private review file are validated, encrypted in the archive and materialized in the private packet directory. Review the layout, work authorization, compensation, availability and screening answers yourself.

## Local worker and scheduling

The worker uses a durable SQLite lease and a unique daily run slot. Choose an IANA timezone relevant to your own schedule. First test the profile and worker without making network requests:

```sh
python job_hunter.py run --mode prepare --timezone America/Toronto --dry-run
python job_hunter.py status
```

For an on-demand discovery and preparation run:

```sh
python job_hunter.py run --mode prepare --timezone America/Toronto
python job_hunter.py resume --run-id RUN_ID
```

Use `--supplementary` for another run on the same date. The worker prioritizes newly qualified PURSUE jobs, then reverified reserves, and prepares up to ten draft packets. Run status includes phase, counters and sanitized checkpoint events. Exit codes are 0 (complete), 10 (busy), 20 (partial or interrupted), and 30 (failed). Verify several daily dry runs before configuring your OS scheduler. The CLI does not install a scheduled task.

An illustrative Linux cron entry for a 09:00 daily run on a host configured to the candidate's timezone is below. Replace both absolute paths and choose the timezone explicitly. Keep the local archive and logs private.

```cron
0 9 * * * /absolute/path/.venv/bin/python /absolute/path/job_hunter.py run --mode prepare --timezone America/Toronto
```

## Offline form review

The optional local preview supports candidate-entered JSON fields and the exact validated résumé attachment. The review never makes provider requests. After checking the returned field mapping, use the review ID and hash to record an explicit local approval.

```sh
python job_hunter.py form-preview --packet-id PACKET_ID --fields /path/to/private/fields.json --attach-resume
python job_hunter.py form-approve --review-id REVIEW_ID --review-hash REVIEW_HASH
python job_hunter.py form-status --approval-id APPROVAL_ID
python job_hunter.py form-revoke --approval-id APPROVAL_ID
```

The approval expires after 30 minutes and becomes stale when the associated packet or its source versions change. It applies to offline review only. Live ATS form assistance requires a separately verified provider-specific integration. Applicants complete and submit forms themselves.

## Archive inspection and recovery

```sh
python job_hunter.py doctor
python job_hunter.py metrics
python job_hunter.py export --format csv --out /path/to/private/history.csv
python job_hunter.py backup --out /path/to/private/archive.backup
python job_hunter.py verify-backup --path /path/to/private/archive.backup
python job_hunter.py restore-backup --path /path/to/private/archive.backup --out /new/private/archive.sqlite
```

The backup is an encrypted, verified SQLite snapshot. Preserve the key securely and separately. Restore creates a new database file and refuses to overwrite an existing one; use the same archive key for the restored file. Encrypted packet artifacts are included in the archive. Keep any materialized packet copies and other private files separately as required. Metrics include measured lookup counts, search duration and outcome counts for completed discovery reports.

## Local data

The default archive is `~/.local/share/job-hunter/archive.sqlite` with its encryption key at `~/.config/job-hunter/key`. Existing Jarvis installations retain their original archive and key. Use `--data-dir /path/to/private-folder` before the command to select a separate archive and key, including for the initial setup. Keep this directory and the generated HTML report private and outside any public web root. The report is readable HTML. SQLite stores encrypted payloads plus metadata such as timestamps, digests and record types. Back up the archive and key securely. Losing the key makes encrypted records unrecoverable.

## Development

Python dependencies are listed in `requirements.txt`. The optional offline demo also requires LibreOffice Writer and Poppler, plus timezone data. It uses fictional jobs and a fictional résumé.

```sh
python -m unittest -v test_live_search
python -m unittest -v
python job_hunter.py demo
```

The search tests use synthetic provider responses. The full suite includes document rendering checks. The demo dashboard is generated at `demo/index.html`.

## Source coverage

See [the source coverage register](SOURCE_COVERAGE.md) for implemented providers, documented integration candidates and access review priorities.

## Release scope

This development release includes location-aware discovery, a conservative candidate review queue, evidence-linked private draft packets, a checkpointed local worker, archive exports and backup verification, offline approval and discovery metrics. Additional provider integrations, independent semantic review, production scheduling validation and live form assistance remain development areas.
