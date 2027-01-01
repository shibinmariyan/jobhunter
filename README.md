# Job Hunter

Job Hunter is a candidate-independent, local-first job search and application tracker. Set your own target roles, locations, skills and employer boards, find matching vacancies, review official job links and record application progress.

## Quick start

Install Python 3.10 or newer, then download or clone this project. Start Job Hunter using the launcher for your operating system.

- Windows: double-click `start.bat`.
- Linux / macOS: run `./start.sh` (or open the executable script using your file manager if supported).

The launcher creates a local Python environment, installs the dependencies and opens the dashboard in your browser at `http://127.0.0.1:8765`. You can also launch with `python job_hunter.py dashboard` from an environment that already has the dependencies installed.

### Set up your job search

1. Open **Profile** and upload one or more PDF or DOCX files. You can also put the files in `resume/` and click **Import from resume/ folder**. Personal files in `resume/` and `docs/` are ignored by Git.
2. In **Profile**, review your résumé-derived country, state and city, choose expected locations, work arrangements and employment types, and optionally enter current and expected annual CTC, currency and visa preferences. Save your profile.
3. Open **Configuration** to enter target job titles and skills, and select job sources.
4. Set the scheduling frequency (hourly, daily or weekly), local time zone, time and target number of qualified openings per session (1–50). Enable the scheduler and save the configuration.
5. Open **Overview** to run a search, see matching openings and source coverage, review individual listings and record application progress. **Search history** shows past session outcomes.

The scheduler uses the displayed cron expression and a durable per-minute run slot. Keep the Job Hunter server running at scheduled times. It continues searching when the browser is closed, provided the server process and computer remain running. The session target limits draft preparation and the default number of openings shown. All discovered matches remain available via **Show all**. Candidate-reviewed, reverified openings can qualify for draft preparation.

PDF résumé extraction requires Poppler's `pdftotext`; optional draft generation also requires LibreOffice Writer. Adzuna requires its own API credentials. The dashboard runs on your computer and stores the résumé and extracted registry in an encrypted local archive.

## What you can do in the dashboard

- **Overview** — see matching jobs, opening verification, source coverage and candidate review details. Open the original listing and record application progress.
- **Profile** — upload or refresh local résumés, review detected location, and manage target locations, work preferences, annual CTC and visa requirements.
- **Configuration** — select employer boards and feeds, target roles and skills, and manage the recurring search schedule.
- **Search history** — review the outcomes of manual and scheduled sessions.

Work arrangement and employment type filters use information available in each listing. Unknown details remain eligible for review. Expected CTC and visa preferences inform the review questions. Current CTC and private visa notes stay in the local profile. Adzuna queries use the current country and state.

Job Hunter supports public Greenhouse, Lever, Ashby, SmartRecruiters and Workable employer boards, plus selected remote feeds and credential-based regional search. Job Hunter stores your résumé and job history in an encrypted local archive. Review each employer and application yourself.

For optional advanced commands, archive backups, recovery, diagnostics and development, see the [CLI reference](CLI_REFERENCE.md).

## Source coverage

See [the source coverage register](SOURCE_COVERAGE.md) for implemented providers, documented integration candidates and access review priorities.

## Release scope

This development release includes location-aware discovery, a conservative candidate review queue, evidence-linked private draft packets, a checkpointed local worker, archive exports and backup verification, offline approval and discovery metrics. Additional provider integrations, independent semantic review, production scheduling validation and live form assistance remain development areas.
