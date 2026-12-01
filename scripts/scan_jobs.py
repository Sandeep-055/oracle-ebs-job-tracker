#!/usr/bin/env python3
"""Resume-focused Oracle EBS SCM job scanner. Keeps listings with dates in last 3 days."""
import os, re, json, hashlib, requests
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlparse
from bs4 import BeautifulSoup

ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA=os.path.join(ROOT,'data','jobs.json'); STATUS=os.path.join(ROOT,'data','status.json')
TODAY=date.today(); DAYS=int(os.getenv('LOOKBACK_DAYS','3')); CUTOFF=TODAY-timedelta(days=DAYS-1)
HEADERS={'User-Agent':'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36'}
QUERIES=[
 'Oracle EBS SCM functional consultant 0-2 years India', 'Oracle EBS R12 associate consultant SCM India',
 'Oracle EBS purchasing inventory order management functional India', 'Oracle EBS production support SCM junior India',
 'Oracle EBS Oracle Sourcing iProcurement functional India', 'Oracle EBS P2P S2P O2C functional support India',
 'Oracle EBS GST TDS EBTax functional consultant India', 'Oracle EBS SCM Hyderabad Bengaluru Chennai Pune entry level',
 'Oracle Applications SCM functional consultant fresher India', 'Oracle E Business Suite SCM support analyst India'
]
INDIA=['india','hyderabad','secunderabad','telangana','bengaluru','bangalore','chennai','tamil nadu','pune','mumbai','maharashtra','delhi','noida','gurugram','gurgaon','kolkata','jaipur','ahmedabad','kochi','coimbatore','indore','bhubaneswar','visakhapatnam','vijayawada','remote india']
SCM=['scm','supply chain','purchasing','inventory','order management','oracle sourcing','iprocurement','procurement','p2p','s2p','o2c','shipping execution','receiving','rma']
ROLE=['oracle ebs','oracle apps','oracle applications','e-business suite','e-business','r12']
BAD=re.compile(r'\b(senior|sr\.?|lead|manager|architect|principal|director|developer|technical developer|pl/sql developer)\b',re.I)
MONTHS={m.lower():i for i,m in enumerate(['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],1)}
def clean(x): return re.sub(r'\s+',' ',str(x or '')).strip()
def fetch(url,params=None,headers=None):
 try:
  r=requests.get(url,params=params,headers=headers or HEADERS,timeout=20); return r if r.status_code<400 else None
 except requests.RequestException: return None
def parse_date(v):
 if not v:return None
 if isinstance(v,(int,float)):
  try:return datetime.fromtimestamp(v,timezone.utc).date()
  except (ValueError,OSError):return None
 s=clean(v)
 try:return datetime.fromisoformat(s.replace('Z','+00:00')).date()
 except ValueError:pass
 for fmt in ('%Y-%m-%d','%d %b %Y','%d %B %Y','%b %d, %Y','%B %d, %Y','%d/%m/%Y','%m/%d/%Y'):
  try:return datetime.strptime(s,fmt).date()
  except ValueError:pass
 m=re.search(r'\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,?\s*(20\d{2})\b',s,re.I)
 if m:
  try:return date(int(m.group(3)),MONTHS[m.group(2)[:3].lower()],int(m.group(1)))
  except ValueError:pass
 m=re.search(r'\b(today|just posted|yesterday|([0-9]+)\s+days? ago)\b',s,re.I)
 if m:return TODAY-timedelta(days=0 if m.group(1).lower() in ('today','just posted') else 1 if m.group(1).lower()=='yesterday' else int(m.group(2)))
 return None
def india(loc,text=''):
 s=(clean(loc)+' '+clean(text)).lower()
 if re.search(r'\b(united states|usa|united kingdom|canada|australia|singapore|uae|dubai|saudi arabia|germany|ireland)\b',s):return False
 return any(x in s for x in INDIA)
def exp_fit(text,title=''):
 s=(clean(title)+' '+clean(text)).lower()
 m=re.search(r'\b(\d+)\s*(?:-|to|–|—)\s*(\d+)\s*(years?|yrs?|months?)\b',s)
 if m:
  hi=int(m.group(2)); return (hi<=24 if 'month' in m.group(3) else hi<=2),m.group(0)
 if re.search(r'\b(3|4|5|6|7|8|9|10)\s*\+?\s*(?:years?|yrs?)\b',s):return False,'Over 2 years stated'
 if re.search(r'\b(fresher|freshers|entry[- ]level|graduate trainee|no experience required|0\s+years? experience|junior|associate consultant)\b',s):return None,'Entry-level/junior wording; verify exact requirement'
 if re.search(r'\b(1\+?|one)\s+years?\s+(?:of\s+)?(?:relevant\s+)?experience\b',s):return True,'1+ year experience wording'
 return None,'Experience not clear; review manually'
def match_role(title,desc):
 s=(clean(title)+' '+clean(desc)).lower()
 if not any(t in s for t in ROLE) or not any(t in s for t in SCM):return False
 if BAD.search(title):return False
 return True
def record(title,company,loc,desc,url,posted,source,exp=''):
 title,company,loc=clean(title),clean(company),clean(loc); desc=clean(desc); d=parse_date(posted)
 if not url or not d or d<CUTOFF or d>TODAY or not india(loc,title+' '+desc[:1000]) or not match_role(title,desc):return None
 ok,exp_label=exp_fit(exp+' '+desc,title)
 if ok is False:return None
 txt=(title+' '+desc).lower(); skills=[s for s in ['p2p','s2p','o2c','purchasing','inventory','order management','oracle sourcing','iprocurement','gst','tds','ebtax','ame','3-way match','autoinvoice','receiving','rma','sql','br100','sit','uat'] if s in txt]
 score=30+min(30,len(skills)*3)+(15 if any(c in loc.lower() for c in ['hyderabad','telangana','bengaluru','bangalore']) else 0)+(15 if ok is True else 5)+(10 if any(c in title.lower() for c in ['functional','associate','junior','support']) else 0)
 uid=hashlib.sha256('|'.join([title.lower(),company.lower(),url]).encode()).hexdigest()[:20]
 return {'id':uid,'title':title,'company':company or 'Company not extracted','location':loc or 'India','experience':exp_label,'experience_status':'eligible wording found' if ok is True else 'review required','posted_date':d.isoformat(),'posted_age_days':(TODAY-d).days,'source':source or urlparse(url).netloc,'url':url,'match_score':min(100,score),'verified':True,'last_checked':TODAY.isoformat(),'resume_skills_matched':skills,'description':desc[:5000]}
def adzuna():
 aid,key=os.getenv('ADZUNA_APP_ID'),os.getenv('ADZUNA_APP_KEY'); out=[]
 if not aid or not key:return out
 for q in ['Oracle EBS SCM functional','Oracle EBS purchasing inventory order management','Oracle EBS SCM associate consultant','Oracle EBS SCM production support']:
  r=fetch('https://api.adzuna.com/v1/api/jobs/in/search/1',{'app_id':aid,'app_key':key,'results_per_page':50,'what':q,'where':'India','max_days_old':DAYS})
  if not r:continue
  for j in r.json().get('results',[]):
   out.append(record(j.get('title'),(j.get('company') or {}).get('display_name'),(j.get('location') or {}).get('display_name','India'),j.get('description'),j.get('redirect_url') or j.get('url'),j.get('created'),'Adzuna',j.get('contract_type','')))
 return out
def jsearch():
 key=os.getenv('JSEARCH_API_KEY'); out=[]
 if not key:return out
 h={**HEADERS,'X-RapidAPI-Key':key,'X-RapidAPI-Host':'jsearch.p.rapidapi.com'}
 for q in ['Oracle EBS SCM functional consultant India','Oracle EBS SCM associate consultant India','Oracle EBS purchasing inventory order management India']:
  r=fetch('https://jsearch.p.rapidapi.com/search',{'query':q,'page':'1','num_pages':'2','date_posted':'3days'},h)
  if not r:continue
  for j in r.json().get('data',[]):
   exp=j.get('job_required_experience',{}); exp=exp.get('required_experience_text','') if isinstance(exp,dict) else ''
   posted=j.get('job_posted_at_datetime_utc') or j.get('job_posted_at_timestamp') or j.get('job_posted_at')
   out.append(record(j.get('job_title'),j.get('employer_name'),j.get('job_location') or ('India' if j.get('job_country')=='IN' else ''),j.get('job_description'),j.get('job_apply_link') or j.get('job_google_link'),posted,j.get('job_publisher','JSearch'),exp))
 return out
def search_engine():
 out=[]
 for q in QUERIES:
  print('Search:',q)
  r=fetch('https://html.duckduckgo.com/html/',{'q':q+' posted last 3 days'})
  if not r:continue
  soup=BeautifulSoup(r.text,'html.parser')
  for a in soup.select('a.result__a')[:15]:
   url=a.get('href',''); title=clean(a.get_text()); p=a.find_parent('div',class_='result'); snippet=clean(p.get_text() if p else '')
   # DDG often omits exact posting dates; such results intentionally won't pass the 3-day date gate.
   posted=parse_date(snippet)
   out.append(record(title,'',snippet,snippet,url,posted,urlparse(url).netloc))
 return out
def greenhouse_lever():
 """Fetch public Greenhouse/Lever postings for board tokens listed in config/boards.json."""
 out=[]; cfg=os.path.join(ROOT,'config','boards.json')
 if not os.path.exists(cfg):return out
 try: boards=json.load(open(cfg,encoding='utf-8'))
 except Exception as e: print('Board config unreadable:',e); return out
 for b in boards:
  kind=b.get('type'); token=b.get('token'); company=b.get('company',token)
  if not token:continue
  if kind=='greenhouse':
   r=fetch(f'https://boards-api.greenhouse.io/v1/boards/{token}/jobs',{'content':'true'})
   jobs=(r.json().get('jobs',[]) if r else [])
   for j in jobs:
    loc=(j.get('location') or {}).get('name',''); desc=j.get('content',''); posted=j.get('created_at') or j.get('updated_at')
    out.append(record(j.get('title'),company,loc,BeautifulSoup(desc,'html.parser').get_text(' '),j.get('absolute_url'),posted,'Greenhouse'))
  elif kind=='lever':
   r=fetch(f'https://api.lever.co/v0/postings/{token}',{'mode':'json'}); jobs=r.json() if r else []
   for j in jobs:
    loc=(j.get('categories') or {}).get('location',''); desc=' '.join([j.get('description',''),j.get('additional','')])
    posted=j.get('createdAt'); posted=parse_date(posted) if posted else None
    if isinstance(j.get('createdAt'),int): posted=datetime.fromtimestamp(j['createdAt']/1000,timezone.utc).date()
    out.append(record(j.get('text'),company,loc,BeautifulSoup(desc,'html.parser').get_text(' '),j.get('hostedUrl'),posted,'Lever'))
 return out
def google_cse():
 key,cx=os.getenv('GOOGLE_CSE_API_KEY'),os.getenv('GOOGLE_CSE_CX'); out=[]
 if not key or not cx:return out
 for q in QUERIES:
  r=fetch('https://www.googleapis.com/customsearch/v1',{'key':key,'cx':cx,'q':q,'dateRestrict':'d3','num':10})
  if not r:continue
  for j in r.json().get('items',[]):
   title=j.get('title',''); desc=j.get('snippet',''); url=j.get('link',''); posted=parse_date(desc)
   out.append(record(title,'', 'India',desc,url,posted,'Google Custom Search'))
 return out
def main():
 sources=[('Adzuna',adzuna),('JSearch',jsearch),('DuckDuckGo',search_engine),('Greenhouse/Lever',greenhouse_lever),('Google CSE',google_cse)]
 found=[]; report=[]
 for name,fn in sources:
  try:
   rows=fn(); found.extend(rows); report.append({'source':name,'status':'ok','matched_jobs':len(rows)})
   print(name,'found',len(rows),'matching jobs')
  except Exception as e:
   report.append({'source':name,'status':'error','error':str(e)[:300],'matched_jobs':0}); print(name,'ERROR:',e)
 by={}
 for j in found:
  k=(j['title'].lower(),j['company'].lower(),j['location'].lower())
  if k not in by or j['match_score']>by[k]['match_score']:by[k]=j
 rows=sorted(by.values(),key=lambda x:(x.get('posted_date',''),x.get('match_score',0)),reverse=True)
 os.makedirs(os.path.dirname(DATA),exist_ok=True)
 with open(DATA,'w',encoding='utf8') as f:json.dump(rows,f,ensure_ascii=False,indent=2)
 status={'scan_date':TODAY.isoformat(),'lookback_days':DAYS,'cutoff_date':CUTOFF.isoformat(),'job_count':len(rows),'sources':report,'configured_api_keys':{'adzuna':bool(os.getenv('ADZUNA_APP_ID') and os.getenv('ADZUNA_APP_KEY')),'jsearch':bool(os.getenv('JSEARCH_API_KEY')),'google_cse':bool(os.getenv('GOOGLE_CSE_API_KEY') and os.getenv('GOOGLE_CSE_CX'))}}
 with open(STATUS,'w',encoding='utf8') as f:json.dump(status,f,indent=2)
 print(f'Jobs retained: {len(rows)}; date window {CUTOFF} through {TODAY}')
if __name__=='__main__':main()
