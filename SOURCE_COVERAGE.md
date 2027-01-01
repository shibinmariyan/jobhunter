# Job Hunter source coverage

Reviewed 1 January 2027 against the local v0.4.0 development implementation and available provider documentation.

Job Hunter supports Greenhouse, Lever (including Lever EU), Ashby, SmartRecruiters and Workable employer boards, Remote OK, We Work Remotely, Himalayas and credential-based regional discovery through Adzuna. Candidates must submit a résumé locally before configuring and running discovery. Country, state and city are extracted from its contact header and can be corrected manually. The `search` command runs on demand, with a shared 80-lookup limit including retries, pagination and posting details. The local worker also supports resumable discovery and preparation. The dashboard includes an in-process recurring scheduler with hourly, daily and weekly cron schedules. Authenticated job-portal connectors, general career-page crawling and company-research connectors remain integration candidates.

## Status definitions

- **Connected** — available in the current search command.
- **API/feed candidate** — documented programmatic vacancy access identified; implementation and live verification pending.
- **Public page candidate** — public vacancy page verified; automated access permissions, pagination and adapter behavior still need checking.
- **Access review** — integration pending; a suitable authorized candidate-facing interface has yet to be verified.
- **Research only** — useful for company due diligence; implementation pending.

## 1. Job portals

| Source | Current status | Integration notes |
| --- | --- | --- |
| [LinkedIn Jobs](https://www.linkedin.com/jobs/) | Access review | Official help restricts unauthorized automation. Use an authorized integration or manual job alerts and links. [Policy](https://www.linkedin.com/help/linkedin/answer/a1341387) |
| [Naukri](https://www.naukri.com/) | Access review | Automated browsing was blocked during this review; investigate permitted alerts or partner access. |
| [Instahyre](https://www.instahyre.com/) | Access review | Candidate-facing API or authorized alert import needs verification. |
| [Wellfound](https://wellfound.com/jobs) | Access review | Startup vacancies; investigate permitted feeds, alerts or access agreements. |
| [Hirist](https://www.hirist.tech/) | Access review | Technology vacancies; authorized access path needs verification. |
| [HiringCafe](https://hiring.cafe/) | Access review | Aggregated vacancies; investigate official data access and link to underlying employer postings. |
| [Indeed](https://in.indeed.com/) | Access review | Publisher integration is documented; availability to a standalone local search tool needs checking. [Publisher docs](https://docs.indeed.com/indeed-plus/publisher-js-plugin) |

## 2. Applicant tracking systems

| Source | Current status | Integration notes |
| --- | --- | --- |
| Greenhouse | Connected | Configurable employer-specific job-board GET API. Live listing retrieval previously verified. [Docs](https://docs.greenhouse.io/job-board) |
| Lever | Connected | Configurable global and EU employer boards; implementation covered by synthetic tests. [Docs](https://github.com/lever/postings-api) |
| Ashby | Connected | Public job-board JSON endpoint; listed status and location metadata supported. Live sample returned 52 listings. [Docs](https://developers.ashbyhq.com/docs/public-job-posting-api) |
| SmartRecruiters | Connected | Company postings and posting details endpoints verified live; capped pagination and detailed application links supported. [Docs](https://developers.smartrecruiters.com/docs/endpoints) |
| Workday | Access review | Employer-specific career sites; suitable authorized candidate-facing feed needs verification. |
| Workable | Connected | Public employer widget endpoint verified live with 91 listings. [Docs](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page) |
| Dayforce | Access review | External career sites exist; documented recruiting web service requires customer-side authorization. [Docs](https://help.dayforce.com/r/documents/Dayforce-RESTful-Web-Services-Developer-Guide/RESTful-Get-Job-Postings) |
| PyjamaHR | Access review | Employer-specific career sites; verify permitted data interface. |
| Oracle Recruiting | Access review | Employer-specific career sites; verify supported public or authorized feed. |
| RippleHire | Access review | Employer-specific career sites; validate vendor or employer authorization. |

## 3. Regional job discovery

| Source | Status | Integration notes |
| --- | --- | --- |
| [Adzuna](https://developer.adzuna.com/docs/search) | Connected (credentials required) | Candidate country code, state and role search. Live credential-based verification pending. |

Kerala-specific sources remain optional candidates for candidates targeting that region.

| Source | Current status | Integration notes |
| --- | --- | --- |
| [Technopark](https://technopark.in/job-search) | Public page candidate | Public vacancy list and individual pages with employer, location, publication and closing dates. |
| [Infopark](https://infopark.in/companies-job) | Public page candidate | Public vacancy directory covering Kochi, Cherthala, Thrissur and other locations; current listings page verified. |

## 4. Direct employer career pages

All examples below are pending employer-board mapping or a permitted career-site adapter. An employer whose actual board is on Greenhouse or Lever can already be searched once the correct slug is configured. These examples are optional, and candidates can select their own employers.

| Employer | Status |
| --- | --- |
| IBM | Access review |
| Microsoft | Access review |
| HPE | Access review |
| HCLTech | Access review |
| Wipro | Access review |
| UST | Access review |
| GlobalLogic | Access review |
| Thomson Reuters | Access review |
| Docusign | Access review |
| Veeam | Access review |
| Customertimes | Access review |

## 5. Company research

All nine research sources are pending. Research should capture dated source links and distinguish reported facts, estimates and missing information.

| Source | Status | Information |
| --- | --- | --- |
| Glassdoor | Research only | Employee reviews and reported compensation |
| AmbitionBox | Research only | Indian employee reviews and reported compensation |
| Levels.fyi | Research only | Role and location compensation benchmarks |
| Crunchbase | Research only | Company and funding information; verify licensed data access |
| [SEC EDGAR](https://www.sec.gov/about/developer-resources) | Research only | Official US filings and documented JSON APIs; follow fair-access guidance |
| Zauba Corp | Research only | Indian corporate information |
| Tofler | Research only | Indian corporate information |
| TechCrunch | Research only | Dated startup and company news |
| Official investor relations | Research only | Issuer financial results, filings and public announcements |

## 6. Additional vacancy sources

| Source | Current status | Integration notes |
| --- | --- | --- |
| [Cutshort](https://cutshort.io/) | Access review | Indian product and startup jobs |
| [Weekday](https://www.weekday.works/) | Access review | Indian technology hiring |
| [Y Combinator – Work at a Startup](https://www.workatastartup.com/) | Access review | Funded startup vacancies |
| [Remote OK](https://remoteok.com/) | Connected | Public JSON feed verified live with 100 listings; original posting links included. [FAQ](https://remoteok.com/faq) |
| [We Work Remotely](https://weworkremotely.com/) | Connected | Public RSS feed verified live with 100 listings. [RSS page](https://weworkremotely.com/remote-jobs-rss) |
| [Himalayas](https://himalayas.app/) | Connected | Public JSON API verified live; bounded pagination, location restrictions, expiry and attribution supported. [API docs](https://himalayas.app/api) |
| [Relocate.me](https://relocate.me/) | Access review | International relocation |
| [Japan Dev](https://japan-dev.com/) | Access review | English-speaking technology roles in Japan |
| [TokyoDev](https://www.tokyodev.com/) | Access review | Technology roles in Japan |
| [Berlin Startup Jobs](https://berlinstartupjobs.com/) | Access review | German startup jobs |
| [EURES](https://eures.europa.eu/) | Access review | European employment; investigate official data-sharing options |

## Implementation order

1. Verify and extend Ashby, SmartRecruiters and Workable to the existing configurable ATS search flow.
2. Expand state-specific portal coverage, including Technopark and Infopark for Kerala candidates, and improve location metadata normalization. Remote OK, We Work Remotely, Himalayas and Adzuna adapters are implemented.
3. Add employer-specific career page discovery, authorized portal integrations and user-initiated import of job alert links.
4. Add remaining regional and international boards.
5. Add a separate company-research workflow with evidence links and dates.

For each new source, validate access, normalization, source attribution, pagination or feed limits, errors, deduplication, listing freshness and direct URLs. Record actual coverage per run. Mark unavailable sources and distinguish incomplete results from a completed search with no vacancies.
