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
MAX_EXP = float(os.getenv('MAX_EXP', '3'))    # drop jobs whose MINIMUM experience is above this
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
              'general ledger', 'finance', 'financials', 'functional']
RESUME_SKILLS = ['p2p', 's2p', 'o2c', 'purchasing', 'inventory', 'order management', 'oracle sourcing', 'sourcing', 'iprocurement',
                 'gst', 'tds', 'ebtax', 'ame', '3-way match', 'autoinvoice', 'receiving', 'rma', 'shipping', 'payables',
                 'receivables', 'general ledger', 'production support', 'sql', 'uat', 'sit', 'sla', 'br100']
BAD_TITLE = re.compile(r'\b(senior|sr\.?|lead|manager|architect|principal|director|head|vp|dba|administrator|admin|trainer)\b', re.I)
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
    s = f'{title}
