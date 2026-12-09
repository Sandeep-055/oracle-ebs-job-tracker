#!/usr/bin/env python3
"""Oracle EBS SCM job scanner for India (tuned to Sandeep Yaragani's resume).

Collects jobs posted in the last DAYS days (default 3) from:
  * Adzuna India API      (key)  - aggregator
  * JSearch / RapidAPI    (key)  - Google-for-Jobs data: LinkedIn, Naukri, Indeed, Glassdoor + employer links
  * Jooble API            (key)  - aggregator
  * Company career sites  (config/sources.json) - Greenhouse, Lever, Workday, JSON-LD job pages
Writes data/jobs.json and data/status.json. Never scrapes login-walled portals.
"""
import os, re, json, html, hashlib, collections
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urljoin
from urllib import robotparser
import requests
from bs4 import BeautifulSoup

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOBS_FILE = os.path.join(ROOT, 'data', 'jobs.json')
STATUS_FILE = os.path.join(ROOT, 'data', 'status.json')
CONFIG_FILE = os.path.join(ROOT, 'config', 'sources.json')
IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime.now(IST)
TODAY = NOW.date()
DAYS = int(os.getenv('DAYS', '3'))            # "posted in last N days"
MAX_EXP = float(os.getenv('MAX_EXP', '2'))    # drop jobs whose MINIMUM experience is above this
CUTOFF = TODAY - timedelta(days=DAYS)
UA = 'Mozilla/5.0 (compatible; EBSJobTracker/3.0; personal job search)'
DROPS = collections.Counter()

# ───────────── vocabulary ─────────────
INDIA = ['india', 'hyderabad', 'secunderabad', 'telangana', 'bengaluru', 'bangalore', 'chennai', 'tamil nadu', 'pune', 'mumbai',
         'navi mumbai', 'thane', 'maharashtra', 'delhi', 'noida', 'gurugram', 'gurgaon', 'kolkata', 'west bengal', 'jaipur',
         'ahmedabad', 'gujarat', 'kochi', 'kerala', 'coimbatore', 'indore', 'bhubaneswar', 'odisha', 'visakhapatnam', 'vizag',
         'vijayawada', 'andhra pradesh', 'karnataka', 'haryana', 'uttar pradesh', 'chandigarh', 'mohali', 'nagpur', 'lucknow']
FOREIGN = re.compile(r'\b(united states|usa|u\.s\.|united kingdom|uk|canada|australia|singapore|uae|dubai|saudi|qatar|kuwait|'
                     r'germany|netherlands|ireland|philippines|malaysia|south africa|new zealand|japan|hong kong)\b', re.I)
FUNC_TERMS = ['scm', 'supply chain', 'purchasing', 'inventory', 'order management', 'sourcing', 'iprocurement', 'procurement',
              'p2p', 's2p', 'o2c', 'shipping', 'receiving', 'rma', 'ebtax', 'gst', 'tds', 'payables', 'receivables',
              'accounts payable', 'accounts receivable', 'general ledger']
RESUME_SKILLS = ['p2p', 's2p', 'o2c', 'purchasing', 'inventory', 'order management', 'oracle sourcing', 'sourcing', 'iprocurement',
                 'gst', 'tds', 'ebtax', 'ame', '3-way match', 'autoinvoice', 'receiving', 'rma', 'shipping', 'payables',
                 'receivables', 'general ledger', 'production support', 'sql', 'uat', 'sit', 'sla', 'br100']
BAD_TITLE = re.compile(r'\b(senior|sr\.?|lead|manager|architect|principal|director|head|vp|dba|administrator|admin|trainer|payroll|hcm|hrms|hr)\b', re.I)
TECH_TITLE = re.compile(r'\b(developer|technical|pl/?sql|oaf|forms|reports|integration|programmer)\b', re.I)
PORTALS = {'linkedin.com': 'LinkedIn', 'naukri.com': 'Naukri', 'indeed.com': 'Indeed', 'glassdoor.': 'Glassdoor',
           'foundit.in': 'foundit', 'monsterindia.com': 'foundit', 'shine.com': 'Shine', 'timesjobs.com': 'TimesJobs',
           'instahyre.com': 'Instahyre', 'cutshort.io': 'Cutshort', 'wellfound.com': 'Wellfound', 'apna.co': 'Apna',
           'iimjobs.com': 'IIMJobs', 'hirist.tech': 'Hirist'}
AGGREGATORS = {'adzuna.': 'Adzuna', 'jooble.': 'Jooble', 'talent.com': 'Talent.com', 'jobrapido': 'Jobrapido',
               'ziprecruiter': 'ZipRecruiter', 'simplyhired': 'SimplyHired', 'careerjet': 'Careerjet', 'expertini': 'Expertini',
               'learn4good': 'Learn4Good', 'jobsora': 'Jobsora', 'jobtensor': 'Jobtensor', 'neuvoo': 'Talent.com'}


def clean(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip()


def to_text(h):
    """HTML -> readable plain text with line breaks."""
    h = html.unescape(str(h or ''))
    if '<' not in h:
        return h.strip()
    soup = BeautifulSoup(h, 'html.parser')
    for br in soup.find_all(['br']): br.replace_with('\n')
    for li in soup.find_all('li'): li.insert_before('\n• ')
    for p in soup.find_all(['p', 'div', 'h1', 'h2', 'h3', 'h4', 'ul', 'ol']): p.append('\n')
    return re.sub(r'\n\s*\n+', '\n\n', re.sub(r'[ \t]+', ' ', soup.get_text())).strip()


def host(url):
    try: return urlparse(url).netloc.lower().replace('www.', '')
    except ValueError: return ''


def classify(url, fallback_label=''):
    """-> (kind, label). kind 0 = employer/direct, 1 = job portal, 2 = aggregator."""
    h = host(url)
    for k, v in PORTALS.items():
        if k in h: return 1, v
    for k, v in AGGREGATORS.items():
        if k in h: return 2, v
    return 0, fallback_label or h


def http(method, url, **kw):
    headers = {'User-Agent': UA, **kw.pop('headers', {})}
    last = 'unknown error'
    for _ in range(3):
        try:
            r = requests.request(method, url, headers=headers, timeout=25, **kw)
            if r.status_code < 400: return r
            last = f'HTTP {r.status_code}'          # message built by hand so API keys in URLs never leak into logs
            try:                                    # add the service's own explanation, with any secret removed
                note = str(r.json().get('message') or r.json().get('error') or '')[:150]
            except (ValueError, AttributeError):
                note = ''
            for name in ('ADZUNA_APP_ID', 'ADZUNA_APP_KEY', 'JSEARCH_API_KEY', 'JOOBLE_API_KEY'):
                secret = (os.getenv(name) or '').strip()
                if secret: note = note.replace(secret, '***')
            if note: last += f' - {note}'
            if r.status_code in (401, 403, 404, 429): break
        except requests.RequestException as e:
            last = type(e).__name__
    raise RuntimeError(last)


# ───────────── parsing ─────────────
def parse_date(v):
    """Return a date from an API value. Relative text only when the listing itself states it."""
    if v in (None, '', 0): return None
    if isinstance(v, (int, float)):
        try: return datetime.fromtimestamp(v / 1000 if v > 1e11 else v, IST).date()
        except (ValueError, OSError): return None
    s = clean(v)
    m = re.search(r'(\d+)\+?\s*(hour|hr|minute|min)s?\s+ago', s, re.I)
    if m: return TODAY
    m = re.search(r'\b(today|just posted|yesterday)\b|(\d+)\+?\s*days?\s+ago', s, re.I)
    if m:
        if m.group(1): return TODAY - timedelta(days=1 if m.group(1).lower() == 'yesterday' else 0)
        return TODAY - timedelta(days=int(m.group(2)))
    try:
        d = datetime.fromisoformat(s.replace('Z', '+00:00'))
        return (d.astimezone(IST) if d.tzinfo else d).date()
    except ValueError: pass
    for fmt in ('%Y-%m-%d', '%d %b %Y', '%d %B %Y', '%b %d, %Y', '%B %d, %Y', '%d/%m/%Y'):
        try: return datetime.strptime(s[:30], fmt).date()
        except ValueError: continue
    return None


def india_ok(location, text, trusted):
    loc = clean(location).lower()
    if FOREIGN.search(loc) and 'india' not in loc: return False
    if any(t in loc for t in INDIA): return True
    if trusted and not loc: return True        # source was already restricted to India
    return bool(trusted and not FOREIGN.search(loc))


def min_experience(text):
    """Minimum years required, as (min, label). (None,'') if the listing does not say."""
    s = clean(text).lower()
    m = re.search(r'(\d{1,2})(?:\.\d)?\s*\+?\s*(?:-|–|—|to)\s*(\d{1,2})(?:\.\d)?\s*\+?\s*(years?|yrs?|months?)', s)
    if m:
        k = 1 / 12 if m.group(3).startswith('month') else 1
        return int(m.group(1)) * k, f'{m.group(1)}-{m.group(2)} {m.group(3)}'
    m = re.search(r'(?:minimum|min\.?|at least)?\s*(\d{1,2})\s*\+?\s*(years?|yrs?)\s*(?:of\s*)?(?:relevant |hands-on |total |overall |work )?(?:experience|exp)', s)
    if m: return int(m.group(1)), f'{m.group(1)}+ years'
    if re.search(r'\b(freshers?|entry[- ]level|graduate trainee|0 years?)\b', s): return 0, 'Fresher / entry level'
    return None, ''


def oracle_relevant(title, desc):
    s = f'{title} {desc}'.lower()
    ebs = (re.search(r'\bebs\b|e-?business suite|oracle (apps|applications)|\br12(\.\d)?\b', s) and 'oracle' in s)
    fusion = ('oracle fusion' in s or 'oracle cloud' in s) and any(t in s for t in ('scm', 'supply chain', 'procurement', 'purchasing', 'inventory', 'order management'))
    if not (ebs or fusion): return False, 0
    if not any(re.search(r'\b' + re.escape(t) + r'\b', s) for t in FUNC_TERMS): return False, 0
    return True, (1 if ebs else 0)


def build(title, company, location, desc, links, posted, source, trusted_india=False, exp_hint=''):
    title, company, location = clean(title), clean(company), clean(location)
    desc = (desc or '').strip()
    d = parse_date(posted)
    if not d: DROPS['no_date'] += 1; return None
    age = (TODAY - d).days
    if age < 0 and age >= -1: age, d = 0, TODAY            # timezone slack
    if age < 0 or age > DAYS: DROPS['too_old'] += 1; return None
    links = [(l, u) for l, u in links if u and u.startswith('http')]
    if not links: DROPS['no_link'] += 1; return None
    if not india_ok(location, title, trusted_india): DROPS['not_india'] += 1; return None
    ok, is_ebs = oracle_relevant(title, desc)
    if not ok: DROPS['not_oracle_scm'] += 1; return None
    if BAD_TITLE.search(title): DROPS['senior_title'] += 1; return None
    if TECH_TITLE.search(title) and 'functional' not in title.lower(): DROPS['technical_title'] += 1; return None
    lo, exp_label = min_experience(f'{exp_hint} {title} {desc}')
    if lo is not None and lo > MAX_EXP: DROPS['experience'] += 1; return None
    low = f'{title} {desc}'.lower()
    skills = [x for x in RESUME_SKILLS if re.search(r'\b' + re.escape(x) + r'\b', low)]
    score = 25 + min(36, len(skills) * 4) + (12 if is_ebs else 4)
    score += 12 if re.search(r'hyderabad|secunderabad|telangana', location.lower()) else 0
    score += 10 if lo is not None and lo <= 2 else 0
    score += 5 if re.search(r'functional|support|associate|junior|analyst', title.lower()) else 0
    return {'title': title, 'company': company or 'Company not stated', 'location': location or 'India',
            'posted_date': d.isoformat(), 'age_days': age, 'experience': exp_label or 'Not stated in listing', 'exp_known': lo is not None,
            'sources': [source], 'links': links, 'description': desc[:6000], 'skills': skills, 'match_score': min(100, score)}


# ───────────── sources (each returns list of records, raises on total failure) ─────────────
def adzuna():
    app_id, key = (os.getenv('ADZUNA_APP_ID') or '').strip(), (os.getenv('ADZUNA_APP_KEY') or '').strip()
    if not app_id or not key: return None
    out, errs, tries = [], 0, 0
    # Only 1 query x 1 page = 1 API call per run, to stay inside the 25 free test calls.
    for q in ['oracle ebs functional']:
        for page in (1,):
            tries += 1
            try:
                r = http('GET', f'https://api.adzuna.com/v1/api/jobs/in/search/{page}', params={
                    'app_id': app_id, 'app_key': key, 'results_per_page': 50, 'what': q, 'max_days_old': DAYS, 'sort_by': 'date'})
                jobs = r.json().get('results', [])
            except (RuntimeError, ValueError): errs += 1; break
            for j in jobs:
                url = j.get('redirect_url') or ''
                rec = build(j.get('title'), (j.get('company') or {}).get('display_name'), (j.get('location') or {}).get('display_name'),
                            to_text(j.get('description')), [('Adzuna', url)], j.get('created'), 'Adzuna', trusted_india=True)
                if rec: out.append(rec)
            if len(jobs) < 50: break
    if errs == tries: raise RuntimeError('all Adzuna requests failed (check ADZUNA_APP_ID / ADZUNA_APP_KEY)')
    return out


def jsearch():
    key = (os.getenv('JSEARCH_API_KEY') or '').strip()
    if not key: return None
    out, errs, why = [], 0, ''
    # One broad request per scan. The old implementation made 3 requests per run;
    # with two scheduled runs daily that could consume ~180 requests/month.
    queries = ['Oracle EBS SCM functional consultant Oracle Apps R12 India']
    for q in queries:
        try:
            r = http('GET', 'https://jsearch.p.rapidapi.com/search', headers={'X-RapidAPI-Key': key, 'X-RapidAPI-Host': 'jsearch.p.rapidapi.com'},
                     params={'query': q, 'num_pages': '1', 'country': 'in', 'date_posted': '3days' if DAYS <= 3 else 'week' if DAYS <= 7 else 'month'})
            data = r.json().get('data', [])
            jobs = data.get('jobs', []) if isinstance(data, dict) else data      # supports list and {jobs: [...]} response shapes
        except (RuntimeError, ValueError) as e:
            errs += 1; why = str(e) or type(e).__name__
            continue
        for j in jobs:
            links = []
            for o in j.get('apply_options') or []:
                links.append((o.get('publisher') or classify(o.get('apply_link', ''))[1], o.get('apply_link')))
            if j.get('job_apply_link'): links.append((j.get('job_publisher') or classify(j['job_apply_link'])[1], j['job_apply_link']))
            if not links and j.get('job_google_link'): links.append(('Google Jobs', j['job_google_link']))
            req = j.get('job_required_experience') or {}
            loc = ', '.join(x for x in (j.get('job_city'), j.get('job_state'), j.get('job_country')) if x) or j.get('job_location')
            rec = build(j.get('job_title'), j.get('employer_name'), loc, j.get('job_description'), links,
                        j.get('job_posted_at_datetime_utc') or j.get('job_posted_at_timestamp'), j.get('job_publisher') or 'JSearch',
                        trusted_india=(j.get('job_country') == 'IN'), exp_hint=req.get('required_experience_text', '') if isinstance(req, dict) else '')
            if rec: out.append(rec)
    if errs == len(queries):
        hint = ' RapidAPI returned HTTP 429: check your monthly quota/rate limit and wait for reset if exhausted.' if '429' in why else ''
        raise RuntimeError(f'all JSearch requests failed: {why}.{hint} (check JSEARCH_API_KEY / quota)')
    return out


def jooble():
    key = (os.getenv('JOOBLE_API_KEY') or '').strip()
    if not key: return None
    out, errs = [], 0
    qs = ['Oracle EBS SCM functional', 'Oracle EBS purchasing order management', 'Oracle apps R12 functional support']
    for q in qs:
        try:
            r = http('POST', f'https://jooble.org/api/{key}', json={'keywords': q, 'location': 'India', 'page': 1,
                                                                    'datecreatedfrom': CUTOFF.isoformat()})
            jobs = r.json().get('jobs', [])
        except (RuntimeError, ValueError): errs += 1; continue
        for j in jobs:
            rec = build(j.get('title'), j.get('company'), j.get('location'), to_text(j.get('snippet')), [('Jooble', j.get('link'))],
                        j.get('updated'), 'Jooble', trusted_india=True)
            if rec: out.append(rec)
    if errs == len(qs): raise RuntimeError('all Jooble requests failed (check JOOBLE_API_KEY)')
    return out


def load_config():
    try:
        with open(CONFIG_FILE, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError): return {}


def greenhouse(cfg):
    out = []
    for b in cfg.get('greenhouse', []):
        r = http('GET', f'https://boards-api.greenhouse.io/v1/boards/{b["token"]}/jobs', params={'content': 'true'})
        for j in r.json().get('jobs', []):
            url = j.get('absolute_url')
            rec = build(j.get('title'), b.get('name', b['token']), (j.get('location') or {}).get('name'), to_text(j.get('content')),
                        [(b.get('name', 'Company careers'), url)], j.get('first_published') or j.get('updated_at'), f'{b.get("name", b["token"])} careers')
            if rec: out.append(rec)
    return out


def lever(cfg):
    out = []
    for b in cfg.get('lever', []):
        r = http('GET', f'https://api.lever.co/v0/postings/{b["company"]}', params={'mode': 'json'})
        for j in r.json():
            rec = build(j.get('text'), b.get('name', b['company']), (j.get('categories') or {}).get('location'), j.get('descriptionPlain') or to_text(j.get('description')),
                        [(b.get('name', 'Company careers'), j.get('applyUrl') or j.get('hostedUrl'))], j.get('createdAt'), f'{b.get("name", b["company"])} careers')
            if rec: out.append(rec)
    return out


def workday(cfg):
    out = []
    for b in cfg.get('workday', []):
        base = f'https://{b["host"]}/wday/cxs/{b["tenant"]}/{b["site"]}'
        r = http('POST', base + '/jobs', json={'appliedFacets': {}, 'limit': 20, 'offset': 0, 'searchText': b.get('search', 'Oracle EBS')})
        for j in r.json().get('jobPostings', []):
            d = parse_date(j.get('postedOn'))
            if not d or (TODAY - d).days > DAYS: continue
            path = j.get('externalPath', '')
            desc, posted = '', j.get('postedOn')
            try:
                info = http('GET', base + path).json().get('jobPostingInfo', {})
                desc, posted = to_text(info.get('jobDescription')), info.get('startDate') or posted
            except (RuntimeError, ValueError): pass
            url = f'https://{b["host"]}/en-US/{b["site"]}{path}'
            rec = build(j.get('title'), b.get('name', b['tenant']), j.get('locationsText'), desc, [(b.get('name', 'Company careers'), url)], posted,
                        f'{b.get("name", b["tenant"])} careers')
            if rec: out.append(rec)
    return out


def jsonld_pages(cfg):
    out = []
    for url in cfg.get('pages', []):
        rp = robotparser.RobotFileParser(); rp.set_url(urljoin(url, '/robots.txt'))
        try: rp.read()
        except OSError: pass
        if not rp.can_fetch(UA, url): DROPS['robots_blocked'] += 1; continue
        soup = BeautifulSoup(http('GET', url).text, 'html.parser')
        for tag in soup.find_all('script', type='application/ld+json'):
            try: data = json.loads(tag.string or '')
            except ValueError: continue
            items = data if isinstance(data, list) else data.get('@graph', [data])
            for it in items:
                if not isinstance(it, dict) or it.get('@type') != 'JobPosting': continue
                loc = it.get('jobLocation') or {}
                loc = loc[0] if isinstance(loc, list) and loc else loc
                addr = (loc.get('address') or {}) if isinstance(loc, dict) else {}
                company = (it.get('hiringOrganization') or {}).get('name') if isinstance(it.get('hiringOrganization'), dict) else ''
                u = it.get('url') or url
                rec = build(it.get('title'), company, ', '.join(clean(addr.get(k)) for k in ('addressLocality', 'addressRegion', 'addressCountry') if isinstance(addr.get(k), str)),
                            to_text(it.get('description')), [(company or classify(u)[1], u)], it.get('datePosted'), f'{company or host(u)} careers')
                if rec: out.append(rec)
    return out


# ───────────── merge / output ─────────────
def norm(s): return re.sub(r'[^a-z0-9]+', ' ', str(s).lower()).strip()


def merge(records):
    by = {}
    for r in records:
        k = (norm(r['title']), norm(r['company']) if r['company'] != 'Company not stated' else norm(r['location']))
        if k not in by: by[k] = r; continue
        m = by[k]
        m['links'] += r['links']; m['sources'] += r['sources']
        m['skills'] = sorted(set(m['skills']) | set(r['skills']))
        if len(r['description']) > len(m['description']): m['description'] = r['description']
        if r['posted_date'] > m['posted_date']: m['posted_date'], m['age_days'] = r['posted_date'], r['age_days']
        if not m['exp_known'] and r['exp_known']: m['experience'], m['exp_known'] = r['experience'], True
        if m['company'] == 'Company not stated': m['company'] = r['company']
        m['match_score'] = max(m['match_score'], r['match_score'])
    rows = []
    for m in by.values():
        seen, links = set(), []
        for label, url in m['links']:
            if url in seen: continue
            seen.add(url)
            kind, lab = classify(url, label)
            links.append({'label': label or lab, 'url': url, 'kind': kind})
        links.sort(key=lambda x: x['kind'])                       # company site first, then portals, then aggregators
        m['sources'] = sorted(set(m['sources']))
        m['apply_url'] = links[0]['url']; m['apply_links'] = links; del m['links']
        m['id'] = hashlib.sha256((norm(m['title']) + norm(m['company'])).encode()).hexdigest()[:16]
        rows.append(m)
    return sorted(rows, key=lambda x: (x['posted_date'], x['match_score']), reverse=True)


def main():
    cfg = load_config()
    sources = [('Adzuna India', adzuna, ()), ('JSearch (LinkedIn/Naukri/Indeed/Glassdoor)', jsearch, ()), ('Jooble', jooble, ()),
               ('Greenhouse boards', greenhouse, (cfg,)), ('Lever boards', lever, (cfg,)),
               ('Workday career sites', workday, (cfg,)), ('Company job pages (JSON-LD)', jsonld_pages, (cfg,))]
    found, status = [], []
    for name, fn, args in sources:
        try:
            rows = fn(*args)
            if rows is None: status.append({'source': name, 'state': 'not_configured', 'count': 0, 'message': 'API key not set'})
            else: found += rows; status.append({'source': name, 'state': 'ok', 'count': len(rows), 'message': ''})
        except Exception as e:
            status.append({'source': name, 'state': 'error', 'count': 0, 'message': str(e)[:200]})
        print(f'{name}: {status[-1]["state"]} {status[-1]["count"]} {status[-1]["message"]}')
    # config-driven sources with an empty list are simply idle, not "ok"
    for s in status:
        key = {'Greenhouse boards': 'greenhouse', 'Lever boards': 'lever', 'Workday career sites': 'workday', 'Company job pages (JSON-LD)': 'pages'}.get(s['source'])
        if key and not cfg.get(key) and s['state'] == 'ok': s.update(state='not_configured', message='nothing listed in config/sources.json')
    rows = merge(found)
    os.makedirs(os.path.dirname(JOBS_FILE), exist_ok=True)
    with open(JOBS_FILE, 'w', encoding='utf-8') as f: json.dump(rows, f, ensure_ascii=False, indent=1)
    with open(STATUS_FILE, 'w', encoding='utf-8') as f:
        json.dump({'generated_at': NOW.isoformat(), 'window_days': DAYS, 'max_min_experience': MAX_EXP, 'total_jobs': len(rows),
                   'sources': status, 'filtered_out': dict(DROPS)}, f, indent=1)
    print(f'Saved {len(rows)} jobs posted {CUTOFF} .. {TODAY}. Filtered out: {dict(DROPS)}')
    if not any(s['state'] == 'ok' for s in status):
        print('::warning::No job source is configured or answering. Add ADZUNA_APP_ID/ADZUNA_APP_KEY (and optionally JSEARCH_API_KEY, JOOBLE_API_KEY) as repo secrets.')
    for s in status:
        if s['state'] == 'error': print(f'::warning::{s["source"]} failed: {s["message"]}')


if __name__ == '__main__':
    main()
