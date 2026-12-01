# Oracle EBS India Job Tracker

Lists Oracle EBS SCM / functional jobs in India **posted in the last 3 days**, each with description and apply links
(company site first, then portal, then aggregator). Runs on GitHub Actions twice a day (06:00 and 17:30 IST). No PC needed.

## One-time setup
1. Replace the repo files with this version (delete the old `data/jobs.json`).
2. Secrets: **Settings → Secrets and variables → Actions → New repository secret**
   - `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` (free, developer.adzuna.com)
   - `JSEARCH_API_KEY` (RapidAPI "JSearch", free tier ~200 requests/month; this setup uses 3 per run = ~180/month). Gives LinkedIn / Naukri / Indeed / Glassdoor listings with direct apply links.
   - `JOOBLE_API_KEY` (free, jooble.org/api/about)
3. **Settings → Pages → Source: GitHub Actions**
4. **Actions → Daily Oracle EBS Job Scan → Run workflow**, then open `https://<user>.github.io/oracle-ebs-job-tracker/`

## Company career sites
Edit `config/sources.json` (examples inside). Supported: Greenhouse, Lever, Workday, and any page with schema.org JobPosting data.

## Tuning (in the workflow `env:`)
`DAYS` (default 3) = posting window · `MAX_EXP` (default 3) = drop jobs whose *minimum* experience is above this.

## Not possible
LinkedIn, Naukri, Indeed, Glassdoor, foundit have no public API and forbid automated access. The site's "Search the big portals directly" buttons open their own searches pre-filtered to the last 3 days. Jobs from those portals reach the list only through JSearch.

## Troubleshooting
- Blank/empty page: Pages source must be *GitHub Actions*; run the workflow once.
- Scan status table at the bottom of the site shows which source answered, failed or has no key.
- "Filtered out" line shows why jobs were dropped (too old, senior title, experience, not India…).
- Tests: `python -m unittest discover -s tests`
