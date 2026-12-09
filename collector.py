"""Official-source scanner. Only public pages, no authentication or access bypass."""
import argparse, datetime as dt, hashlib, html, json, re, sys, time, unicodedata
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, urlencode, parse_qsl
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo
import requests
from bs4 import BeautifulSoup
ROOT=Path(__file__).resolve().parent
JST=ZoneInfo('Asia/Tokyo'); AGENT='JapanMobilityMonitor/0.3'; MAX_BYTES=5_000_000

def now(): return dt.datetime.now(JST).isoformat(timespec='seconds')
def read(p): return json.loads(Path(p).read_text(encoding='utf-8'))
def write(p,obj):
    p=Path(p); p.parent.mkdir(parents=True,exist_ok=True); tmp=p.with_suffix('.tmp'); tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8'); tmp.replace(p)
def clean(s): return ' '.join(unicodedata.normalize('NFKC',s or '').split())
def canonical(u):
    p=urlsplit(u); q=urlencode(sorted((k,v) for k,v in parse_qsl(p.query) if k.lower() in {'id','docid','documentid'})); return urlunsplit(('https',p.netloc.lower(),p.path.rstrip('/') or '/', q, ''))
def key(u): return hashlib.sha256(canonical(u).encode()).hexdigest()[:24]
def date_of(s):
    for m in re.finditer(r'(?<!\d)(20\d{2})\s*[.／/年-]\s*(\d{1,2})\s*[.／/月-]\s*(\d{1,2})(?:日)?(?!\d)',clean(s)):
        try: return dt.date(*map(int,m.groups())).isoformat()
        except ValueError: continue
    m=re.search(r'(令和|平成)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日',clean(s))
    if m:
        try: return dt.date((2018 if m[1]=='令和' else 1988)+(1 if m[2]=='元' else int(m[2])),int(m[3]),int(m[4])).isoformat()
        except ValueError: pass
    return ''
def same_host(url,base): return urlsplit(url).scheme=='https' and urlsplit(url).netloc.lower()==urlsplit(base).netloc.lower()
def valid_url(url,src):
    p=urlsplit(url); return p.scheme=='https' and not p.username and not p.password and p.netloc.lower() in {urlsplit(src['url']).netloc.lower(),*src.get('article_hosts',[])} and bool(re.fullmatch(src['path'],p.path))

class Fetcher:
    def __init__(self):
        self.s=requests.Session(); self.s.headers.update({'User-Agent':AGENT,'Accept':'text/html,application/xhtml+xml,application/json,text/plain;q=0.8','Accept-Language':'ja,en;q=0.7'}); self.rules={}; self.last={}
    def _get(self,url):
        host=urlsplit(url).netloc; wait=1.2-(time.monotonic()-self.last.get(host,0));
        if wait>0: time.sleep(wait)
        self.last[host]=time.monotonic()
        # Follow only same-host HTTPS redirects; bounded response size and time.
        for _ in range(4):
            with self.s.get(url,timeout=(8,15),stream=True,allow_redirects=False) as r:
                if r.is_redirect:
                    target=urljoin(url,r.headers.get('Location',''))
                    if not same_host(target,url): raise RuntimeError('cross-host redirect refused')
                    url=target; continue
                if r.status_code==404: return 404,''
                r.raise_for_status(); chunks=[]; n=0
                for c in r.iter_content(65536):
                    n+=len(c)
                    if n>MAX_BYTES: raise RuntimeError('response too large')
                    chunks.append(c)
                return r.status_code,b''.join(chunks).decode('utf-8',errors='replace')
        raise RuntimeError('too many redirects')
    def __call__(self,url):
        p=urlsplit(url); host=p.netloc
        if host not in self.rules:
            robots=p.scheme+'://'+host+'/robots.txt'; status,text=self._get(robots)
            parser=RobotFileParser(); parser.set_url(robots); parser.parse(text.splitlines() if status!=404 else ['User-agent: *','Disallow:']); self.rules[host]=parser
        if not self.rules[host].can_fetch(AGENT,url): raise RuntimeError('robots.txt disallows access')
        status,text=self._get(url)
        if status!=200: raise RuntimeError(f'HTTP {status}')
        return text

def listing(text,src):
    soup=BeautifulSoup(text,'html.parser'); found={}
    for a in soup.find_all('a',href=True):
        u=urljoin(src['url'],a['href']);
        if not valid_url(u,src): continue
        u=canonical(u); label=clean(a.get_text(' ',strip=True)); date=date_of(label); context=label
        # Dates may be sibling elements. Do not use a container with multiple news links.
        for parent in list(a.parents)[:3]:
            if date: break
            if parent.name in ('body','html','main'): break
            links={canonical(urljoin(src['url'],x['href'])) for x in parent.select('a[href]') if valid_url(urljoin(src['url'],x['href']),src)}
            txt=clean(parent.get_text(' ',strip=True))
            if len(links)>1 or len(txt)>1500: break
            if date_of(txt): date=date_of(txt); context=txt
        if len(label)<8: label=context
        if len(label)<8: continue
        if u not in found or len(label)>len(found[u]['label']): found[u]={'url':u,'label':label[:500],'list_date':date}
    # Feature stories may be pinned; prioritize date-bearing recent list items.
    return sorted(found.values(),key=lambda x:x['list_date'],reverse=True)

def detail(text,link,src):
    soup=BeautifulSoup(text,'html.parser')
    def meta(names):
        for n in names:
            el=soup.find('meta',attrs={'property':n}) or soup.find('meta',attrs={'name':n}) or soup.find('meta',attrs={'itemprop':n})
            if el and el.get('content'): return clean(el['content'])
        return ''
    title=meta(['og:title','twitter:title','headline']); pub=date_of(meta(['article:published_time','datePublished','date']))
    # JSON-LD publication date, not dateModified.
    def json_items(obj):
        if isinstance(obj,dict):
            yield obj
            for v in obj.values():
                if isinstance(v,(dict,list)): yield from json_items(v)
        elif isinstance(obj,list):
            for v in obj: yield from json_items(v)
    for el in soup.select('script[type="application/ld+json"]'):
        try:
            for o in json_items(json.loads(el.string or el.get_text())):
                typ=o.get('@type',[]); typ=[typ] if isinstance(typ,str) else typ
                if any(t in ('Article','NewsArticle','BlogPosting','PressRelease') for t in typ):
                    pub=pub or date_of(o.get('datePublished','')); title=title or clean(o.get('headline',''))
        except (ValueError,TypeError,AttributeError): pass
    heads=[clean(x.get_text(' ',strip=True)) for x in soup.select('h1,h2')]
    heads=[h for h in heads if len(h)>9 and h not in ('新着情報','ニュース','日本の最新ニュース')]
    title=title or (heads[0] if heads else '')
    if not pub:
        for el in soup.find_all(['p','div','span','dd','dt','time']):
            t=clean(el.get_text(' ',strip=True))
            if len(t)<=32 and re.fullmatch(r'(?:掲載日[:：]?\s*|公開日[:：]?\s*)?(?:20\d{2}|令和\s*(?:元|\d{1,2})|平成\s*(?:元|\d{1,2}))[.年/\-]\s*\d{1,2}[.月/\-]\s*\d{1,2}日?',t):
                pub=date_of(t)
                if pub: break
    if not title or len(title)<8: raise ValueError('article title missing')
    if not pub:
        for el in soup.select('time[datetime],time,[itemprop="datePublished"]'):
            pub=date_of(el.get('datetime') or el.get('content') or el.get_text(' ',strip=True))
            if pub: break
    date_source='article metadata/time' if pub else 'dated official listing'
    pub=pub or link['list_date']
    if not pub: raise ValueError('publication date absent; no date invented')
    if pub>dt.datetime.now(JST).date().isoformat(): raise ValueError('future publication date')
    # Validate title is actually article-like, not a generic landing page or block page.
    if re.search(r'access denied|just a moment|verify you are|robot check|アクセスが拒否|page not found',title,re.I): raise ValueError('blocked or missing page')
    if src['brand']=='Uber Japan' and re.search(r'Uber\s*Eats|ウーバーイーツ',title,re.I) and not re.search(r'タクシー|配車|モビリティ|Uber One|乗車',title,re.I): return None
    return {'id':key(link['url']),'url':link['url'],'brand':src['brand'],'source':src['name'],'published':pub,'date_source':date_source,'original_title':title[:350],'last_seen':now(),'origin':'auto','review':'pending','category':classify(title),'effective':'','summary':'','impact':'','side':'待核','grade':'未评级','priority':'待评级','ui':'待核','title_zh':'','revision_count':0,'evidence_kind':'original_page','body_digest':hashlib.sha256(clean(' '.join(x.get_text(' ',strip=True) for x in soup.select('article p,main p,.article p,.entry-content p'))).encode()).hexdigest()}

def classify(title):
    rules=[(6,'漏洩|不正アクセス|行政処分|事故|調査'),(5,'資金調達|決算|株式|買収|ダウンロード|配車件数'),(2,'運賃改定|国土交通省|規制|許可'),(4,'キャンペーン|コラボ|CM|ポイント|クーポン'),(1,'アプリ|機能|決済|ドライバー|乗務員|予約'),(3,'空港|観光|ハイヤー|シャトル'),(0,'サービス提供|導入|連携|展開|エリア')]
    return next((i for i,p in rules if re.search(p,title,re.I)),None)

def merge(store,item):
    i=item['id']; old=store.get(i)
    if old is None:
        # Exact normalized title/date/brand, conservative cross-URL dedup. Retain alternate URLs.
        sig=(item['brand'],item['published'],clean(item['original_title']).casefold())
        old=next((o for o in store.values() if (o['brand'],o['published'],clean(o.get('original_title','')).casefold())==sig and sig[2]),None)
        if old:
            old['aliases']=sorted(set(old.get('aliases',[])+[item['url']])); old['last_seen']=item['last_seen']; return 'duplicate'
        store[i]={**item,'first_seen':item['last_seen']}; return 'new'
    # Manual seed title may have been paraphrased. First automatic scan establishes the baseline.
    prior=old.get('scan_signature'); sig=hashlib.sha256((item['published']+'\n'+item['original_title']).encode()).hexdigest()
    changed=bool(prior and prior!=sig) or old['published']!=item['published'] or bool(old.get('body_digest') and item.get('body_digest') and old['body_digest']!=item['body_digest'])
    old.update(last_seen=item['last_seen'],original_title=item['original_title'],published=item['published'],date_source=item['date_source'],scan_signature=sig,auto_seen=True)
    for field in ('body_digest','evidence_kind','app_snapshot','source_id'):
        if field in item: old[field]=item[field]
    if changed:
        old['revision_count']=old.get('revision_count',0)+1; old['review']='pending'; old['grade']='未评级'; old['priority']='待评级'; old['needs_recheck']='原文标题或日期变更；旧分析不可直接用于报告'; return 'updated'
    return 'unchanged'

def run(config,store,fetch,limit=None):
    result=[]
    for src in config:
        stat={'id':src['id'],'name':src['name'],'url':src['url'],'status':'ok','found':0,'checked':0,'new':0,'updated':0,'unchanged':0,'duplicate':0,'excluded':0,'errors':[]}
        try:
            links=listing(fetch(src['url']),src); stat['found']=len(links)
            if not links: raise ValueError('no matching links; selector or site changed')
            for link in links[:limit or src['limit']]:
                try:
                    item=detail(fetch(link['url']),link,src)
                    if item is None: stat['excluded']+=1; continue
                    item['scan_signature']=hashlib.sha256((item['published']+'\n'+item['original_title']).encode()).hexdigest(); item['auto_seen']=True
                    stat[merge(store,item)]+=1; stat['checked']+=1
                except Exception as e: stat['errors'].append(f"{link['url']}: {str(e)[:240]}")
            if stat['errors']: stat['status']='partial' if stat['checked'] else 'failed'
            if not stat['checked'] and not stat['excluded']: stat['status']='failed'
        except Exception as e: stat['status']='failed'; stat['errors'].append(str(e)[:350])
        result.append(stat); print(json.dumps(stat,ensure_ascii=False),flush=True)
    return result

def build(db,config,output):
    template=(ROOT/'web'/'template.html').read_text(encoding='utf-8'); payload={'events':sorted(db['events'].values(),key=lambda x:(x['published'],x['id']),reverse=True),'runs':db['runs'][-30:],'sources':config,'built_at':now(),'leads':sorted(db.get('leads',{}).values(),key=lambda x:x.get('last_seen',''),reverse=True),'source_health':db.get('source_health',{}),'app_snapshots':db.get('app_snapshots',{})}
    # JSON cannot terminate the script element, even with hostile upstream content.
    safe=json.dumps(payload,ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026').replace('\u2028','\\u2028').replace('\u2029','\\u2029')
    output=Path(output); output.parent.mkdir(parents=True,exist_ok=True); output.write_text(template.replace('/*__DATA__*/',safe),encoding='utf-8')

def main():
    from engine import execute, merge_seeds
    ap=argparse.ArgumentParser(description='日本出行情报：定时直连监控与按期主动搜索')
    ap.add_argument('--build-only',action='store_true'); ap.add_argument('--limit',type=int,choices=range(1,101)); ap.add_argument('--db',default=str(ROOT/'data'/'ledger.json')); ap.add_argument('--output',default=str(ROOT/'dist'/'index.html'))
    ap.add_argument('--start'); ap.add_argument('--end'); ap.add_argument('--search-budget',type=int,default=0,help='Max search API requests per run; 0 means do not use paid search.'); ap.add_argument('--source',action='append',help='Restrict to specified source ID (repeatable)'); ap.add_argument('--only-search',action='store_true'); ap.add_argument('--edinet-days',type=int,default=7)
    args=ap.parse_args(); cfg=read(ROOT/'sources.json'); p=Path(args.db)
    db=read(p) if p.exists() else {'events':{},'runs':[]}; merge_seeds(db,read(ROOT/'data'/'seed.json'))
    failed=False
    if not args.build_only:
        end=dt.date.fromisoformat(args.end) if args.end else dt.datetime.now(JST).date()-dt.timedelta(days=1)
        start=dt.date.fromisoformat(args.start) if args.start else end-dt.timedelta(days=13)
        if start>end or end>=dt.datetime.now(JST).date(): ap.error('日期必须为已结束的 JST 自然日，且起始≤结束')
        if (end-start).days>366*5: ap.error('单次最大五年，请分段补查')
        if args.search_budget<0 or args.search_budget>2000 or args.edinet_days<0 or args.edinet_days>366: ap.error('预算范围无效')
        chosen=[s for s in cfg if not args.source or s['id'] in args.source]
        if args.source and len(chosen)!=len(set(args.source)): ap.error('未识别的信源 ID')
        stats=execute(db,chosen,start,end,args,Fetcher()); failed=not any(s['status'] in ('ok','partial','no_match') and (s['checked'] or s['fetched']) for s in stats)
        db.setdefault('runs',[]).append({'at':now(),'start':str(start),'end':str(end),'sources':stats}); db['runs']=db['runs'][-100:]
    write(p,db); build(db,cfg,args.output)
    print(f"Saved {len(db['events'])} dated records, {len(db.get('leads',{}))} discovery leads. {'No successful live collection' if failed else 'Build complete'}.")
    return 2 if failed else 0
if __name__=='__main__': sys.exit(main())
