"""O.C.D.26 local server. Python 3.10+, no third-party dependencies."""
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlparse
import json, sqlite3, time, threading, datetime, os, re, xml.etree.ElementTree as ET, html
from urllib.parse import quote
from concurrent.futures import ThreadPoolExecutor

ROOT=Path(__file__).resolve().parent
DB=ROOT/'ocd26.sqlite3'
LOCK=threading.Lock()
CACHE={}
URLS={
 'noaa':'https://services.swpc.noaa.gov/json/planetary_k_index_1m.json',
 'usgs':'https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson',
 'eonet':'https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=100',
 'fireballs':'https://ssd-api.jpl.nasa.gov/fireball.api?limit=100',
}
def now():return datetime.datetime.now(datetime.timezone.utc).isoformat()
def init():
 with sqlite3.connect(DB) as c:
  c.execute('CREATE TABLE IF NOT EXISTS measurements (source TEXT,metric TEXT,measured_at TEXT,value REAL,recorded_at TEXT,UNIQUE(source,metric,measured_at))')
  c.execute('CREATE TABLE IF NOT EXISTS reactions (session TEXT PRIMARY KEY,choice TEXT,seen REAL)')
  c.execute('CREATE TABLE IF NOT EXISTS tips (id INTEGER PRIMARY KEY AUTOINCREMENT,created_at TEXT,body TEXT)')
def get_json(url):
 req=Request(url,headers={'User-Agent':'OCD26-Observatory/0.19 (public research; contact base@ocd26.com)','Accept':'application/json'})
 with urlopen(req,timeout=7) as r:return json.loads(r.read(2_000_000).decode('utf-8'))
def fetch_source(key):
 try:
  raw=get_json(URLS[key]);measured=now()
  if key=='noaa':
   # Primary NOAA SWPC JSON endpoint uses objects with time_tag and Kp.
   # The alternate NOAA product uses a header row and tabular values.
   def parse_kp(data):
    if not isinstance(data,list) or not data:return []
    if isinstance(data[0],dict):
     entries=data
    elif isinstance(data[0],list):
     header=[str(x).strip().lower() for x in data[0]]
     entries=[dict(zip(header,row)) for row in data[1:] if isinstance(row,list)]
    else:return []
    result=[]
    for row in entries:
     normalized={str(k).strip().lower():v for k,v in row.items()}
     stamp=next((normalized[k] for k in ('time_tag','time','timestamp','date') if normalized.get(k)),None)
     kp=next((normalized[k] for k in ('kp','k_index','k-index','planetary_k_index') if normalized.get(k) is not None),None)
     try:
      value=float(kp)
      if stamp and 0<=value<=9:result.append((str(stamp).strip(),value))
     except (ValueError,TypeError):pass
    return sorted(result,key=lambda r:r[0])
   rows=parse_kp(raw)
   if not rows:
    rows=parse_kp(get_json('https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json'))
   if not rows:raise ValueError('NOAA returned no valid Kp values')
   stamp,val=rows[-1]
   measured=stamp.replace(' ','T')
   if len(measured)==10:measured+='T00:00:00'
   if not measured.endswith(('Z','+00:00')):measured+='Z'
   out={'status':'ok','kp':val,'measured_at':measured}
   with sqlite3.connect(DB) as c:
    for stamp,value in rows[-500:]:
     c.execute('INSERT OR IGNORE INTO measurements VALUES (?,?,?,?,?)',('noaa','kp',stamp,value,now()))
  elif key=='usgs':out={'status':'ok','count':len(raw.get('features',[])),'measured_at':measured,'period':'24h','min_magnitude':4.5}
  elif key=='eonet':out={'status':'ok','count':len(raw.get('events',[])),'measured_at':measured,'note':'open events; up to 100'}
  else:out={'status':'ok','count':len(raw.get('data') or []),'measured_at':measured,'note':'latest 100 entries, not 24h'}
  if key in ('usgs','eonet','fireballs'):
   with sqlite3.connect(DB) as c:
    c.execute('INSERT OR IGNORE INTO measurements VALUES (?,?,?,?,?)',(key,'count',measured,out['count'],now()))
  return out
 except Exception as exc:return {'status':'error','error':type(exc).__name__,'measured_at':None}
def observatory():
 with LOCK:
  if CACHE.get('time',0)+600>time.time():return CACHE['data']
  sources={k:fetch_source(k) for k in URLS}
  data={'fetched_at':now(),'sources':sources};CACHE.update(time=time.time(),data=data)
  return data

def charts():
 """Public, source-backed charts. No invented historical snapshots."""
 result={'fetched_at':now(),'sources':{}}
 try:
  raw=get_json('https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json');rows=[]
  if isinstance(raw,list) and raw and isinstance(raw[0],list):
   heads=[str(v).lower().strip() for v in raw[0]]
   for entry in raw[1:]:
    try:
     d=dict(zip(heads,entry));val=float(d.get('kp',d.get('k_index')));stamp=str(d.get('time_tag',d.get('time','')))
     if stamp and 0<=val<=9:rows.append({'time':stamp,'value':val})
    except (TypeError,ValueError):pass
  if not rows:
   raw=get_json(URLS['noaa'])
   for item in raw if isinstance(raw,list) else []:
    if not isinstance(item,dict):continue
    try:
     val=float(item.get('Kp',item.get('kp')));stamp=str(item.get('time_tag',''))
     if stamp and 0<=val<=9:rows.append({'time':stamp,'value':val})
    except (TypeError,ValueError):pass
  cutoff=datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=72)
  recent=[]
  for row in rows:
   try:
    stamp=datetime.datetime.fromisoformat(row['time'].replace(' ','T').replace('Z','+00:00'))
    if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=datetime.timezone.utc)
    if stamp>=cutoff:recent.append(row)
   except ValueError:pass
  rows=recent or rows[-72:]
  result['sources']['noaa']={'status':'ok' if rows else 'error','points':rows[-180::max(1,len(rows[-180:])//96)],'period':'up to 72h'}
 except Exception as exc:result['sources']['noaa']={'status':'error','error':type(exc).__name__}
 try:
  raw=get_json(URLS['usgs']);events=raw.get('features',[]);current=datetime.datetime.now(datetime.timezone.utc)
  bins=[0]*12;strongest=None
  for event in events:
   prop=event.get('properties') or {};stamp=prop.get('time');mag=prop.get('mag')
   if stamp is None:continue
   hours=(current-datetime.datetime.fromtimestamp(stamp/1000,datetime.timezone.utc)).total_seconds()/3600
   if 0<=hours<24:bins[max(0,min(11,11-int(hours//2)))]+=1
   if isinstance(mag,(int,float)) and (strongest is None or mag>strongest['magnitude']):strongest={'magnitude':mag,'place':str(prop.get('place') or ''),'time':stamp}
  result['sources']['usgs']={'status':'ok','bins':bins,'hours_per_bin':2,'count':len(events),'strongest':strongest}
 except Exception as exc:result['sources']['usgs']={'status':'error','error':type(exc).__name__}
 try:
  raw=get_json(URLS['eonet']);events=raw.get('events',[]);categories={}
  for event in events:
   for cat in event.get('categories',[]):
    label=str(cat.get('title') or 'Other');categories[label]=categories.get(label,0)+1
  result['sources']['eonet']={'status':'ok','categories':categories,'count':len(events),'limit':100,'note':'Categories of the first 100 open events; not a historical time series.'}
 except Exception as exc:result['sources']['eonet']={'status':'error','error':type(exc).__name__}
 return result


def details():
 """Current public records, no inferred locations or invented events."""
 output={'fetched_at':now(),'sources':{}}
 try:
  raw=get_json(URLS['usgs']);items=[]
  for e in raw.get('features',[]):
   prop=e.get('properties') or {};coords=(e.get('geometry') or {}).get('coordinates') or []
   if prop.get('time') is None:continue
   items.append({'id':e.get('id'),'time':datetime.datetime.fromtimestamp(prop['time']/1000,datetime.timezone.utc).isoformat(),'place':prop.get('place') or 'Location not specified','magnitude':prop.get('mag'),'depth_km':coords[2] if len(coords)>2 else None,'lat':coords[1] if len(coords)>1 else None,'lon':coords[0] if len(coords)>0 else None,'url':prop.get('url') if str(prop.get('url','')).startswith('https://earthquake.usgs.gov/') else None})
  items.sort(key=lambda x:x['time'],reverse=True)
  output['sources']['usgs']={'status':'ok','events':items,'count':len(items),'period':'24h','min_magnitude':4.5}
 except Exception as exc:output['sources']['usgs']={'status':'error','error':type(exc).__name__}
 try:
  raw=get_json(URLS['eonet']);items=[]
  for e in raw.get('events',[]):
   geo=e.get('geometry') or [];latest=max(geo,key=lambda x:str(x.get('date','')),default={});coords=latest.get('coordinates') or []
   items.append({'id':e.get('id'),'title':e.get('title'),'categories':[c.get('title') for c in e.get('categories',[])],'description':('Controlled / prescribed burning, not necessarily an uncontrolled wildfire.' if str(e.get('title','')).lower().startswith('prescribed fire') else ''),'time':latest.get('date'),'coordinates':coords if isinstance(coords,list) else [],'url':e.get('link') if str(e.get('link','')).startswith('https://') else ('https://eonet.gsfc.nasa.gov/api/v3/events/'+str(e.get('id')) if e.get('id') else None)})
  output['sources']['eonet']={'status':'ok','events':items,'count':len(items),'limit':100}
 except Exception as exc:output['sources']['eonet']={'status':'error','error':type(exc).__name__}
 return output


# Public Google News RSS topic searches; headlines are source claims, not verified findings.
# Publisher-targeted Google News discovery; NOT licensed direct Reuters/AP/CTK feeds.
RADAR_TOPICS={
 'world':('Svět a bezpečnost','svět diplomacie bezpečnost'),
 'science':('Věda a objevy','věda výzkum objevy'),
 'technology':('AI a technologie','umělá inteligence technologie'),
 'space':('Vesmír a UAP','vesmír NASA ESA UAP'),
 'earth':('Země a příroda','zemětřesení sopka požáry'),
 'progress':('Pokrok a lidé','medicína vědecký pokrok'),
}
RADAR_LABELS_EN={
 'world':'World and security',
 'science':'Science and discoveries',
 'technology':'AI and technology',
 'space':'Space and UAP',
 'earth':'Earth and nature',
 'progress':'Progress and people',
}
RADAR_CACHE={'time':0,'data':None}
RADAR_LOCK=threading.Lock()
# WORLD RADAR: title clustering and language-aware presentation.
import difflib, re, unicodedata
TRANSLATION_CACHE={}
def clean_headline(title):
 title=re.sub(r'\s+[-–|]\s+[^-–|]{2,65}$','',title).strip()
 return title

def signature(title):
 title=unicodedata.normalize('NFKD',clean_headline(title).lower())
 title=''.join(c for c in title if not unicodedata.combining(c))
 words=re.findall(r'[a-z0-9]{3,}',title)
 stop={'the','and','for','with','from','that','this','news','podle','jako','ktere','ktery','jsou','bylo','bude','zpravy','novy','nova'}
 return set(w for w in words if w not in stop)

def related(a,b):
 x,y=signature(a),signature(b)
 if 'voyager' in x and 'voyager' in y and (('day' in x or 'den' in x or 'light' in x or 'svetelny' in x) and ('day' in y or 'den' in y or 'light' in y or 'svetelny' in y)):return True
 if not x or not y:return False
 return len(x&y)>=3 and (len(x&y)/min(len(x),len(y))>=0.68 or difflib.SequenceMatcher(None,clean_headline(a).lower(),clean_headline(b).lower()).ratio()>=0.77)

def is_czech(text):
 # Heuristic, not a language classifier: fail closed for foreign-language titles.
 t=' '+text.lower()+' '
 return bool(re.search(r'[ěščřžýáíéůúďťň]',t)) or sum(bool(re.search(r'\b'+w+r'\b',t)) for w in ('se','na','pro','při','který','která','nové','svět','vědci','země','české','je','jsou','do','od','po','ve','v'))>=2

def translate_title(title):
 if is_czech(title):return title
 if title in TRANSLATION_CACHE:return TRANSLATION_CACHE[title]
 # Two independent public endpoints, both best effort. Never claim a failed translation succeeded.
 result=None
 for provider in ('google','mymemory'):
  try:
   if provider=='google':
    endpoint='https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=cs&dt=t&q='+quote(title[:400])
    data=get_json(endpoint)
    result=''.join(part[0] for part in data[0] if isinstance(part,list) and part and isinstance(part[0],str)).strip()
   else:
    endpoint='https://api.mymemory.translated.net/get?q='+quote(title[:420])+'&langpair=en%7Ccs'
    data=get_json(endpoint)
    result=html.unescape(str(data.get('responseData',{}).get('translatedText',''))).strip()
   if result and result.lower()!=title.lower() and (is_czech(result) or re.search(r'\b(česk|rusk|americk|nov|věd|prezident|zákaz|výzkum|válk|objev)',result.lower())):break
   result=None
  except Exception:result=None
 TRANSLATION_CACHE[title]=result
 return result

PUBLISHERS={'Reuters','Associated Press','AP News','České noviny','ČTK','CTK','CeskeNoviny.cz','Ceske noviny'}
def preferred_publisher(name):
 n=unicodedata.normalize('NFKD',name.lower());n=''.join(c for c in n if not unicodedata.combining(c))
 return any(x in n for x in ('reuters','associated press','ap news','ctk','ceske noviny','ceskenoviny'))

def radar_topic(key,label,query):
 """Discover recent agency reporting via publicly accessible Google News RSS."""
 from email.utils import parsedate_to_datetime
 # First search Czech-language indexed agency reports, then broader English coverage.
 search_terms=[
  'site:reuters.com '+{'world':'world diplomacy','science':'science research','technology':'technology AI','space':'NASA space','earth':'earthquake volcano','progress':'medical research'}[key],
  'site:apnews.com '+{'world':'world diplomacy','science':'science discovery','technology':'technology AI','space':'space NASA','earth':'earthquake volcano','progress':'medical research'}[key],
  'site:ceskenoviny.cz '+query,
  'site:reuters.com OR site:apnews.com OR site:ceskenoviny.cz '+query,
 ]
 records=[];seen=set();diagnostics=[]
 cutoff=datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=7)
 def get_feed(q):
  locale='hl=en-US&gl=US&ceid=US:en' if q.startswith(('site:reuters.com ', 'site:apnews.com ')) and ' OR ' not in q else 'hl=cs&gl=CZ&ceid=CZ:cs'
  url='https://news.google.com/rss/search?q='+quote(q)+'&'+locale
  req=Request(url,headers={'User-Agent':'Mozilla/5.0 (compatible; OCD26/0.20)','Accept':'application/rss+xml,application/xml,text/xml'})
  with urlopen(req,timeout=9) as response:return ET.fromstring(response.read(1_500_000))
 # Parallel RSS requests: a failed provider must not take down the whole topic.
 with ThreadPoolExecutor(max_workers=4) as pool:
  jobs=[pool.submit(get_feed,q) for q in search_terms]
  for idx,job in enumerate(jobs):
   try:
    entries=job.result(timeout=11).findall('.//item');diagnostics.append(search_terms[idx]+': '+str(len(entries)))
    for item in entries:
     title=html.unescape((item.findtext('title') or '').strip());link=(item.findtext('link') or '').strip()
     node=item.find('source');publisher=(node.text or '').strip() if node is not None else ''
     try:
      dt=parsedate_to_datetime(item.findtext('pubDate') or '')
      if dt.tzinfo is None:dt=dt.replace(tzinfo=datetime.timezone.utc)
      dt=dt.astimezone(datetime.timezone.utc)
     except (TypeError,ValueError,OverflowError):continue
     if dt<cutoff or not title or title in seen or urlparse(link).scheme not in ('http','https'):continue
     if not preferred_publisher(publisher):continue
     seen.add(title)
     records.append({'title':title,'published_at':dt.isoformat(),'source':publisher or 'Zdroj v odkazu','url':link,'category':key})
   except Exception as exc:diagnostics.append(search_terms[idx]+': '+type(exc).__name__)
 records.sort(key=lambda x:x['published_at'],reverse=True)
 return {'id':key,'label':label,'items':records[:24],'diagnostic':'; '.join(diagnostics)}

def collect_radar():
 with RADAR_LOCK:
  if RADAR_CACHE['data'] is not None and time.time()-RADAR_CACHE['time']<900:return RADAR_CACHE['data']
  topics=[];errors={}
  with ThreadPoolExecutor(max_workers=6) as pool:
   jobs={key:pool.submit(radar_topic,key,*spec) for key,spec in RADAR_TOPICS.items()}
   for key,job in jobs.items():
    try:
     topic=job.result(timeout=12)
     if topic['items']:topics.append(topic)
     else:errors[key]=topic.get('diagnostic','RSS bez použitelných zpráv')
    except Exception as exc:
     errors[key]=type(exc).__name__+': '+str(exc)[:180]
  # Prefer agency coverage when present, without claiming Google News is a licensed agency feed.
  for topic in topics:
   preferred=[r for r in topic['items'] if preferred_publisher(r['source'])]
   if preferred:topic['items']=preferred+ [r for r in topic['items'] if not preferred_publisher(r['source'])][:8]
  # Group by event before translation; translation is concurrent to avoid blocking the feed.
  seen_global=[]
  for topic in topics:
   groups=[]
   for record in sorted(topic['items'],key=lambda x:x['published_at'],reverse=True):
    existing=next((g for g in groups if related(g['title'],record['title'])),None)
    if existing:
     if all(z['url']!=record['url'] for z in existing['sources']):existing['sources'].append({'source':record['source'],'url':record['url']})
    elif not any(related(record['title'],title) for title in seen_global):
     new=dict(record);new['sources']=[{'source':record['source'],'url':record['url']}];groups.append(new)
   topic['items']=groups[:7]
   seen_global.extend(g['title'] for g in groups[:7])
  result={'fetched_at':now(),'status':'ok' if topics else 'unavailable','topics':topics,'diagnostics':errors,'discovery':'Google News RSS: veřejně indexované zprávy Reuters, AP a České noviny; nejde o přímé agenturní API','method':'Živé titulky veřejných RSS. Podobné titulky jsou orientačně seskupené; nejde o ověření faktů.'}
  RADAR_CACHE.update(time=time.time(),data=result)
  return result

def world_radar(language='cs'):
 """Preserve original headlines independently of Czech translation availability."""
 data=collect_radar()
 if language=='en':
  topics=[]
  for topic in data['topics']:
   items=[item for item in topic['items'] if not is_czech(item['title'])]
   if items:
    topics.append({**topic,'label':RADAR_LABELS_EN[topic['id']],'items':items})
  return {**data,'topics':topics,'status':'ok' if topics else 'unavailable',
          'discovery':'Google News RSS: publicly indexed Reuters and AP coverage.',
          'method':'Original headlines from public RSS. Grouping by title does not verify claims.'}
 count=sum(len(topic['items']) for topic in data['topics'])
 with ThreadPoolExecutor(max_workers=12) as pool:
  titles=[item['title'] for topic in data['topics'] for item in topic['items']]
  translated=dict(zip(titles,pool.map(translate_title,titles)))
 topics=[]
 for topic in data['topics']:
  items=[]
  for item in topic['items']:
   original=item['title']
   title=translated[original]
   if title:
    items.append({**item,'title':title,'original_title':original,
                  'translation_status':'original_czech' if title==original else 'translated'})
  if items:
   topics.append({**topic,'items':items})
 return {**data,'topics':topics,'status':'ok' if topics else 'unavailable',
         'translation_diagnostics':{'untranslated_filtered':count-sum(len(topic['items']) for topic in topics)}}

def radar_status(data):
 return {'fetched_at':data['fetched_at'],'status':data['status'],
         'topics':[{'id':topic['id'],'count':len(topic['items'])} for topic in data['topics']],
         'diagnostics':data['diagnostics'],'translation':data.get('translation_diagnostics'),
         'discovery':data['discovery']}

class Handler(SimpleHTTPRequestHandler):
 def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(ROOT),**kwargs)
 def send_json(self,data,status=200):
  body=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_GET(self):
  path=urlparse(self.path).path
  if path=='/api/observatory':return self.send_json(observatory())
  if path=='/api/charts':return self.send_json(charts())
  if path=='/api/details':return self.send_json(details())
  if path=='/api/protext':
   with sqlite3.connect(DB) as c:
    c.execute('CREATE TABLE IF NOT EXISTS protext_imports (id TEXT PRIMARY KEY, title TEXT, category TEXT, original_source TEXT, published_label TEXT, imported_at TEXT, source_file TEXT)')
    rows=c.execute('SELECT id,title,category,original_source,published_label,imported_at FROM protext_imports ORDER BY imported_at DESC LIMIT 100').fetchall()
   return self.send_json({'status':'ok','items':[dict(zip(('id','title','category','original_source','published_label','imported_at'),r),source_type='press_release',verification='Neověřená tisková zpráva, nikoli redakční zpráva ČTK') for r in rows],'note':'Pouze ručně importované zprávy. Texty a osobní e-maily nejsou publikovány.'})
  if path=='/api/world-radar':return self.send_json(world_radar())
  if path=='/api/world-radar/status':
   return self.send_json(radar_status(world_radar()))
  if path=='/api/history':
   with sqlite3.connect(DB) as c:rows=c.execute('SELECT source,metric,measured_at,value FROM measurements ORDER BY measured_at DESC LIMIT 1500').fetchall()
   return self.send_json({'records':[dict(zip(('source','metric','measured_at','value'),r)) for r in reversed(rows)]})
  if path=='/api/predictions':
   archive=ROOT/'predictions.json'
   return self.send_json({'records':json.loads(archive.read_text()) if archive.is_file() else []})
  if path=='/api/status':return self.send_json({'status':'ok','registration_enabled':False,'registration_note':'E-mail provider and double opt-in not configured'})
  if path=='/api/community':return self.community('heartbeat',None,None)
  if path=='/':self.path='/cs/index.html'
  if path.startswith('/api/'):return self.send_json({'error':'not_found'},404)
  if path.endswith('.sqlite3') or path.endswith('.py') or path.endswith('.json') or path.endswith('.md') or path.endswith('.txt'):return self.send_error(403)
  return super().do_GET()
 def community(self,action,session,choice):
  with sqlite3.connect(DB) as c:
   if session and re.fullmatch(r'[a-f0-9]{48}',session):
    if action=='react':
     if choice not in ('like','neutral','dislike','clear','positive','negative'):return self.send_json({'error':'invalid_choice'},400)
     c.execute('INSERT INTO reactions(session,choice,seen) VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET choice=excluded.choice,seen=excluded.seen',(session,None if choice=='clear' else choice,time.time()))
    else:c.execute('INSERT INTO reactions(session,choice,seen) VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET seen=excluded.seen',(session,None,time.time()))
   active=c.execute('SELECT COUNT(*) FROM reactions WHERE seen>?',(time.time()-120,)).fetchone()[0]
   reactions={k:v for k,v in c.execute('SELECT choice,COUNT(*) FROM reactions WHERE choice IS NOT NULL GROUP BY choice')}
  return self.send_json({'status':'ok','active_browsers':active,'registered_participants':None,'reactions':reactions})
 def do_POST(self):
  path=urlparse(self.path).path
  length=int(self.headers.get('Content-Length','0'))
  if length>20000:return self.send_json({'error':'too_large'},413)
  try:payload=json.loads(self.rfile.read(length))
  except (ValueError,TypeError):return self.send_json({'error':'bad_json'},400)
  if path=='/api/community':return self.community(payload.get('action'),payload.get('session'),payload.get('choice'))
  if path=='/api/subscribe':return self.send_json({'message':'Odběr není aktivní; e-mail nebyl uložen ani odeslán.'},503)
  return self.send_json({'error':'not_found'},404)
if __name__=='__main__':
 init();port=int(os.environ.get('PORT','8765'));print(f'O.C.D.26: http://127.0.0.1:{port} (Ctrl+C to stop)',flush=True);ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
