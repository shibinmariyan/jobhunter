# Job Hunter

Find job openings that match your résumé, preferred locations and career goals. Job Hunter is a self-hosted job discovery dashboard for anyone looking for work, from a first job to a career change or an international move.

Search multiple public job sources in one place, schedule recurring searches and review new opportunities as they appear. When you find a suitable opening, follow its original link and apply directly on the employer or job portal website.

![Job Hunter dashboard preview](assets/dashboard-preview.png)

## Get started

### 1. Download Job Hunter

- Download the project from [GitHub](https://github.com/shibinmariyan/jobhunter) using **Code → Download ZIP**.
- Extract the ZIP to a folder on your computer.

You will need [Python 3.10 or newer](https://www.python.org/downloads/), an internet connection and a résumé in PDF or DOCX format. On Windows, install Python with the Python launcher enabled. On Linux, your distribution may also require its Python virtual environment package.

For PDF résumés, install Poppler and make sure its `pdftotext` utility is available on your system PATH. You can use DOCX without this extra dependency. Prefer a DOCX résumé if your PDF is a scanned image.

On Ubuntu or Debian, you can install the virtual environment and PDF extraction tools with `sudo apt install python3-venv poppler-utils`. On macOS, if you use Homebrew, install Poppler with `brew install poppler`. On Windows, use a DOCX résumé to get started without installing a separate PDF tool.

### 2. Open the dashboard

| Operating system | How to launch |
| --- | --- |
| Windows | Double-click `start.bat` in the extracted folder. |
| macOS or Linux | Open a terminal in the extracted folder and run `sh ./start.sh`. |

The launcher prepares a Python environment and installs the required dependencies. The first launch may take a few minutes.

Your browser should open the dashboard automatically. If it does not open, visit [http://127.0.0.1:8765](http://127.0.0.1:8765). Keep the launcher window running while using Job Hunter.

### 3. Set up your candidate profile

Open **Profile** and use **Add résumé files** to select your PDF or DOCX résumés (up to 12 MB each and 45 MB in one upload). Click **Upload and import**.

You can also copy your résumés into the project's `resume/` folder and click **Import from resume/ folder**. To update them later, use the same options.

Job Hunter reads your résumé to identify your current city, state or province, and country. Review and correct those details if needed, then personalize the following fields.

| Preference | How to use it |
| --- | --- |
| Expected locations | Enter the cities, states or countries where you would like to work, one per line. You can include your current region or consider all locations. |
| Work arrangement | Choose remote, hybrid or on-site work. |
| Employment type | Choose the employment types that suit you, such as full-time or contract. |
| Compensation | Optionally enter your current and expected annual cost to company (CTC) and currency. |
| Visa and work authorization | Add each country you are applying to, such as the United States or the United Kingdom, with your work authorization and visa type. **All other countries** covers the rest. |

Click **Save profile** to save your preferences.

### 4. Configure the search

Open **Configuration**. Job Hunter suggests job titles and skills from your résumé. Review them and keep one per line, then add excluded employers as needed. Your past job titles may not be the ones you want next, and a search only finds jobs whose title contains one of them. After your first save, importing a résumé never changes these fields. Use **Suggest from résumé** to add anything missing.

Under **Job sources**, choose at least one source to search.

- Add employer boards by selecting the provider and entering the employer name and board slug.
- Select public remote job feeds such as Remote OK, We Work Remotely or Himalayas.
- Enable Adzuna for regional discovery if you have your own Adzuna API credentials. See the [CLI reference](CLI_REFERENCE.md) for credential setup.

An employer board slug identifies a company's job board. For example, for a Greenhouse board URL such as `https://boards.greenhouse.io/stripe`, select **Greenhouse**, enter `Stripe` as the employer and `stripe` as the board slug. Click **Add employer board** and repeat for any other employers you want to follow.

Click **Save configuration**.

### 5. Run your first search

Go to **Overview** and click **Run search**. The dashboard shows matching openings, source coverage, matched skills and listing verification details.

Review the jobs that interest you, open the original listing and submit your application yourself. Check the listed work location, salary, eligibility and visa details before applying.

## Schedule automatic searches

You can set up recurring discovery sessions from **Configuration → Scheduled searches**.

1. Turn on **Enable scheduler**.
2. Choose an hourly, daily or weekly frequency.
3. Set your time zone and preferred time. For example, you could choose a daily search at 9:00 AM in `Asia/Kolkata`.
4. Set **Job openings per session** to a number between 1 and 50.
5. Click **Save configuration**.

The number of openings is your target for new matches, subject to the vacancies available from your selected sources. Use **Show all** on the Overview page to see matches beyond your session target.

Scheduled searches run while the Job Hunter server is running, with your computer awake and online. If Job Hunter was stopped or your computer was asleep at the scheduled time, the latest missed search runs once, a few seconds after Job Hunter is running again. Earlier missed searches are skipped, and so are times before you last saved your configuration. A scheduled search that was cut off or failed is tried again, up to three attempts. If no job source can be reached, for example because you are offline, your last results are kept and the search keeps retrying, at most an hour apart. You can close the browser and reopen it whenever you want to review the results. **Search history** shows completed manual and scheduled sessions.

## Where Job Hunter searches

| Source | Coverage |
| --- | --- |
| Greenhouse, Lever (including EU boards), Ashby, SmartRecruiters and Workable | Configured employer career boards |
| Remote OK, We Work Remotely and Himalayas | Public remote job feeds |
| Adzuna | Regional job searches with your own API credentials |

Your search is based on the sources you configure. Available locations, listings and verification details vary by provider. If information such as work arrangements or employment type is unavailable, the listing may remain eligible for review. Salary and visa preferences help guide your review of individual vacancies.

Additional integrations, including LinkedIn, Naukri, Indeed, Workday, Technopark, Infopark, international job boards and company research sources, are tracked in the [source coverage register](SOURCE_COVERAGE.md). They are pending implementation or access review.

## Your data and privacy

Job Hunter runs on your computer. The dashboard is accessible through a local browser connection.

- Imported résumé data, candidate preferences and job history are stored in an encrypted local archive.
- Saved settings, schedules and completed results are loaded again when you restart Job Hunter. Importing a résumé does not change your saved profile or configuration, and a page opened before your latest save cannot overwrite it.
- Uploaded résumé originals are also kept as regular files in the project's `resume/` folder. Protect access to this folder.
- Job searches contact the external providers you select. Adzuna searches use your chosen role and the country and state from your current location.
- Personal files in `resume/` and `docs/` are excluded from Git by default.
- Keep your archive and its encryption key private. See the [CLI reference](CLI_REFERENCE.md) for backup and recovery instructions.

## Troubleshooting

| Issue | What to check |
| --- | --- |
| The launcher closes or cannot find Python | Confirm Python 3.10 or newer is installed. On Windows, check with `py --version`. On macOS or Linux, use `python3 --version`. |
| The dashboard does not open | Keep the launcher running and visit [http://127.0.0.1:8765](http://127.0.0.1:8765). |
| My PDF résumé will not import | Check that the file contains selectable text and Poppler's `pdftotext` is installed and on PATH, or use a DOCX résumé. |
| There are few or no matches | Review your target job titles, location preferences and selected sources. Check source coverage for failed or incomplete searches. |
| My scheduled search did not run | Check that the scheduler is enabled, the time zone is correct and Job Hunter is running. A missed search runs once after you start Job Hunter again. |

## Further information

- [Source coverage](SOURCE_COVERAGE.md) for supported providers and planned integrations.
- [CLI reference](CLI_REFERENCE.md) for advanced commands, archive backups and diagnostics.
- [Development plan](PLAN.md) for the project's roadmap.

If you encounter a problem or have a feature request, open an [issue on GitHub](https://github.com/shibinmariyan/jobhunter/issues). Include your operating system, the relevant steps and an anonymized error message. Keep personal résumé details and credentials out of public issue reports.
