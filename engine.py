"""V0.3 source execution. All connectors return evidence or explicit coverage gaps.
Search index matches are never treated as verified publication facts. No login bypass.
"""
import datetime as dt, hashlib, json, os, re, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urljoin, urlencode
from xml.etree import ElementTree as ET
import requests
from bs4 import BeautifulSoup
from collector import JST, AGENT, now, clean, key, canonical, date_of, listing, detail, merge, classify, valid_url
RELEVANCE=re.compile(r'タクシー|配車|ライドシェア|自家用車活用|ハイヤー|交通空白|運賃改定|空港送迎|空港シャトル|オンデマンド交通|自動運転|乗合|相乗り|Uber\s*(?:Taxi|One|Japan)|S[.．]RIDE|DiDi|NearMe|ride.hail|ride.share|taxi|airport transfer',re.I)
METHODS={'html','archive','rss','appstore','search','edinet','manual','gdelt'}

def redact(e):
    t=str(e)
    for k in ('BRAVE_SEARCH_API_KEY','EDINET_API_KEY'):
        v=os.getenv(k)
        if v: t=t.replace(v,'[SECRET]')
    return re.sub(r'(?i)(Subscription-Key|X-Subscription-Token)=[^&\s]+',r'\1=[SECRET]',t)[:450]

def stat_for(s,start,end):
    return dict(id=s['id'],name=s['name'],url=s['url'],group=s['group'],method=s['method'],status='ok',start=str(start),end=str(end),fetched=0,found=0,checked=0,new=0,updated=0,unchanged=0,duplicate=0,excluded=0,undated=0,leads=0,errors=[],notes=[],requests=0,windows=[])

def safe_https(u):
    try:
        p=urlsplit(u);return p.scheme=='https' and bool(p.hostname) and not p.username and not p.password and p.port in (None,443)
    except ValueError: return False

def matches_domain(url,domain):
    if not safe_https(url): return False
    p=urlsplit(url); host,_,path=domain.partition('/'); host=host.lower(); h=p.hostname.lower()
    return (h==host or h.endswith('.'+host)) and (not path or p.path=='/'+path or p.path.startswith('/'+path+'/'))

def in_range(d,start,end): return bool(d) and str(start)<=d<=str(end)

def pub_date(value):
    if not value:return ''
    try:
        d=dt.datetime.fromisoformat(value.replace('Z','+00:00'))
        return d.astimezone(JST).date().isoformat() if d.tzinfo else d.date().isoformat()
    except (ValueError,TypeError): pass
    try:
        d=parsedate_to_datetime(value);return d.astimezone(JST).date().isoformat() if d.tzinfo else d.date().isoformat()
    except (ValueError,TypeError,OverflowError): return date_of(value)

def lead(db,s,url,title,st,kind,window=None):
    if not safe_https(url) or not title: return
    i=key(url); leads=db.setdefault('leads',{}); t=now(); old=leads.get(i)
    record=old or {'id':i,'url':url,'title':clean(title)[:350],'first_seen':t,'source_ids':[],'windows':[],'kind':kind,'publication_date':'','review':'pending'}
    record['last_seen']=t;record['title']=clean(title)[:350];record['source_ids']=sorted(set(record['source_ids']+[s['id']]))
    if window:
        w={'start':str(window[0]),'end':str(window[1]),'source_id':s['id']}
        if w not in record['windows']:record['windows']=(record['windows']+[w])[-100:]
    leads[i]=record;st['leads']+=1

def add_item(db,item,s,st,start,end):
    if not item:st['excluded']+=1;return
    if not in_range(item.get('published'),start,end):st['excluded']+=1;return
    item['source_id']=s['id'];item['auto_seen']=True
    item['scan_signature']=hashlib.sha256((item['published']+'\n'+item['original_title']).encode()).hexdigest()
    st[merge(db['events'],item)]+=1;st['checked']+=1

def base_item(s,url,title,pub,kind,side='待核',ident=None):
    return dict(id=ident or key(url),url=url,brand=s['brand'],source=s['name'],published=pub,date_source=kind,original_title=clean(title)[:350],last_seen=now(),origin='auto',review='pending',category=classify(title),effective='',summary='',impact='',side=side,grade='未评级',priority='待评级',ui='待核',title_zh='',revision_count=0,evidence_kind=kind)

def month_windows(start,end):
    d=start
    while d<=end:
        nxt=(d.replace(day=28)+dt.timedelta(days=4)).replace(day=1);last=min(end,nxt-dt.timedelta(days=1));yield d,last;d=last+dt.timedelta(days=1)

def archive_urls(s,start,end):
    if s.get('archive_template'):
        for a,b in month_windows(start,end):yield s['archive_template'].format(ym=a.strftime('%Y%m')),a,b
    elif s.get('year_template'):
        for y in range(start.year,end.year+1):
            if y<2020:continue
            yield s['year_template'].format(reiwa=y-2018),max(start,dt.date(y,1,1)),min(end,dt.date(y,12,31))
    else:yield s['url'],start,end

def scan_html(db,s,st,start,end,fetch,limit):
    pages=list(archive_urls(s,start,end)) if s['method']=='archive' else [(s['url'],start,end)]
    if len(pages)>24:st['notes'].append('归档单次最多24页，未覆盖余下月份');pages=pages[:24];st['status']='partial'
    seen=set()
    for page,a,b in pages:
        w={'start':str(a),'end':str(b),'url':page,'status':'ok','found':0,'checked':0}
        try:
            raw=fetch(page);st['fetched']+=1
            cfg={**s,'url':page};all_links=listing(raw,cfg)
            if not all_links:raise ValueError('页面无匹配文章链接：可能是动态页面、地址或选择器变化')
            relevant=[x for x in all_links if not s.get('relevance') or RELEVANCE.search(x['label'])];st['found']+=len(relevant);w['found']=len(relevant)
            selected=[x for x in relevant if not x['list_date'] or in_range(x['list_date'],a,b)]
            if len(selected)>limit:st['notes'].append(f'{page}: {len(selected)} 条期内/日期待核链接，限额读取 {limit} 条');st['status']='partial';w['status']='partial'
            for x in selected[:limit]:
                if x['url'] in seen:continue
                seen.add(x['url'])
                try:
                    item=detail(fetch(x['url']),x,s);st['fetched']+=1
                    before=st['checked'];add_item(db,item,s,st,start,end);w['checked']+=st['checked']-before
                except Exception as e:
                    st['errors'].append(f"{x['url']}: {redact(e)}");w['status']='partial';lead(db,s,x['url'],x['label'],st,'列表发现，原文未成功读取',(a,b))
            if not selected:w['status']='no_match' if w['status']=='ok' else w['status']
        except Exception as e:st['errors'].append(f'{page}: {redact(e)}');w['status']='failed'
        st['windows'].append(w)
    if s['method']=='html':st['notes'].append('仅公开列表当前可见范围；不保证完整历史或生效日回查。')
    if not st['found'] and st['fetched'] and not st['errors']:st['status']='no_match'

def scan_rss(db,s,st,start,end,fetch,limit):
    raw=fetch(s['url']);st['fetched']+=1
    if '<!DOCTYPE' in raw.upper() or '<!ENTITY' in raw.upper():raise ValueError('拒绝含 DTD/ENTITY 的 XML')
    root=ET.fromstring(raw)
    def tag(x):return x.tag.rsplit('}',1)[-1].lower()
    nodes=[x for x in root.iter() if tag(x) in ('item','entry')]
    if not nodes:raise ValueError('RSS无条目或格式已变')
    candidates=[]
    for n in nodes:
        vals={tag(x):clean(x.text or '') for x in n}; links=[x for x in n if tag(x)=='link' and x.attrib.get('rel','alternate')=='alternate'];u=vals.get('link','') or (links[0].attrib.get('href','') if links else '')
        title=vals.get('title','');d=pub_date(vals.get('pubdate') or vals.get('published') or vals.get('date'))
        if not title or not RELEVANCE.search(title) or not any(matches_domain(u,h) for h in s['hosts']):st['excluded']+=1;continue
        if not d:st['undated']+=1;lead(db,s,u,title,st,'RSS 日期缺失');continue
        if in_range(d,start,end):candidates.append((u,title,d))
    st['found']=len(candidates)
    if len(candidates)>limit:st['status']='partial';st['notes'].append('RSS命中超过读取上限')
    for u,title,d in candidates[:limit]:
        item=base_item(s,u,title,d,'官方RSS发布日期（正文尚未复核）');add_item(db,item,s,st,start,end)
    st['notes'].append('RSS 标题及日期只作线索；未抓全文、不绕过付费墙；历史窗口受 feed 保留范围限制。')
    if not candidates:st['status']='no_match'

def api_json(url,params,headers=None):
    # Approved fixed API hosts only, no arbitrary redirects, limit response size.
    if urlsplit(url).hostname not in {'itunes.apple.com','api.search.brave.com','api.edinet-fsa.go.jp','api.gdeltproject.org'}:raise ValueError('未授权 API 主机')
    with requests.get(url,params=params,headers={'User-Agent':AGENT,'Accept':'application/json',**(headers or {})},timeout=(8,25),allow_redirects=False,stream=True) as r:
        if r.status_code!=200:raise RuntimeError(f'API HTTP {r.status_code}')
        chunks=[];size=0
        for c in r.iter_content(65536):
            size+=len(c)
            if size>15_000_000:raise ValueError('API响应超限')
            chunks.append(c)
        return json.loads(b''.join(chunks))

def scan_app(db,s,st,start,end,api=api_json):
    j=api('https://itunes.apple.com/lookup',{'id':s['app_id'],'country':'jp','entity':'software','lang':'ja_jp'});st['requests']+=1;st['fetched']+=1
    result=[x for x in j.get('results',[]) if str(x.get('trackId'))==str(s['app_id'])]
    if len(result)!=1:raise ValueError('指定App ID未在日区lookup返回')
    x=result[0];d=pub_date(x.get('currentVersionReleaseDate'));v=clean(x.get('version'));name=clean(x.get('trackName'))
    if not d or not v or not name:raise ValueError('缺少版本/版本日期/名称')
    url=s['url'];snap={'app_id':s['app_id'],'name':name,'version':v,'version_date':d,'side':s['side'],'observed_at':now(),'rating':x.get('averageUserRating'),'rating_count':x.get('userRatingCount'),'url':url}
    db.setdefault('app_snapshots',{})[s['id']]=snap;st['found']=1
    ident=hashlib.sha256(f'app:jp:{s["app_id"]}:{v}'.encode()).hexdigest()[:24]
    item=base_item(s,url,f'{name} · 版本 {v}',d,'Apple 日本商店版本发布日期',s['side'],ident);item.update(category=1,evidence_kind='App Store版本记录（不证明日本功能上线）',app_snapshot=snap,ui='实机UI待补；不得以版本日志证明具体功能')
    add_item(db,item,s,st,start,end)
    st['notes'].append('仅当前版本；全球共用App的版本更新不代表日本上线。评分为本次观测。历史版本及实机需补查。')
    if not st['checked']:st['status']='no_match'

def search_one(db,s,st,a,b,api=api_json,fetch=None):
    secret=os.getenv('BRAVE_SEARCH_API_KEY','');domain=s['domain'];query=f'site:{domain} {s["query"]}'
    st['requests']+=1
    j=api('https://api.search.brave.com/res/v1/web/search',{'q':query,'country':'JP','search_lang':'ja','count':20,'freshness':f'{a}to{b}','text_decorations':'false','spellcheck':'false'},{'X-Subscription-Token':secret});st['fetched']+=1
    arr=j.get('web',{}).get('results',[]);checked=0;found=0;gaps=0
    for x in arr:
        u=x.get('url','');title=clean(x.get('title',''))
        if not title or not matches_domain(u,domain):st['excluded']+=1;continue
        found+=1;lead(db,s,u,title,st,'主动搜索索引，发布日期和事实未核',(a,b))
        # Only direct public official pages, no automated access to paid media or social logins.
        allowed=s['group'] in ('核心竞品公告','官方政策与监管','旅游与合作渠道','乘客端 / 司机端') and domain not in ('play.google.com','apps.apple.com/jp','lg.jp','klook.com','kkday.com','jp.trip.com')
        if not fetch or not allowed or urlsplit(u).path.lower().endswith('.pdf'):gaps+=1;continue
        try:
            if not urlsplit(u).path.strip('/'):gaps+=1;continue
            src={**s,'brand':s['brand']};item=detail(fetch(u),{'url':canonical(u),'list_date':''},src);st['fetched']+=1
            if item:
                before=st['checked'];add_item(db,item,s,st,a,b);checked+=st['checked']-before
        except Exception as e:st['errors'].append(f'{u}: {redact(e)}');gaps+=1
    st['found']+=found
    status='partial' if gaps or len(arr)>=20 else 'ok' if found else 'no_match'
    st['windows'].append({'start':str(a),'end':str(b),'status':status,'found':found,'checked':checked,'query':query,'possible_more':len(arr)>=20})
    if status=='partial':st['status']='partial'
    st['notes']=['搜索引擎日期过滤包含页面更新日期；仅索引线索不是已核事实。每次最多20条，可能遗漏。未核原文链接保留在线索库；付费和登录内容不绕过。']

def scan_edinet(db,s,st,start,end,days,api=api_json):
    secret=os.getenv('EDINET_API_KEY','')
    if not secret:st['status']='requires_key';st['notes'].append('未设置 EDINET_API_KEY');return
    n=(end-start).days+1;count=min(n,days)
    if count<n:st['status']='partial';st['notes'].append(f'本次按预算仅取最近 {count}/{n} 天披露索引')
    if count==0:st['status']='budget_skipped';return
    # Relevant listed partners and transport subjects; filing metadata only, not financial interpretation.
    companies=re.compile(r'ソフトバンク|ソニーグループ|ディー・エヌ・エー|日本交通|第一交通産業|エアトリ|タクシー|配車|ライドシェア|モビリティ',re.I)
    for i in range(count):
        d=end-dt.timedelta(days=i)
        try:
            st['requests']+=1;j=api('https://api.edinet-fsa.go.jp/api/v2/documents.json',{'date':str(d),'type':2,'Subscription-Key':secret});st['fetched']+=1
            if str(j.get('metadata',{}).get('status','200'))!='200':raise RuntimeError('EDINET metadata status not 200')
            arr=j.get('results',[]);matched=0
            for x in arr:
                if str(x.get('withdrawalStatus','0'))!='0' or str(x.get('disclosureStatus','0'))!='0':continue
                title=clean((x.get('filerName') or '')+' '+(x.get('docDescription') or ''));docid=x.get('docID','')
                if not companies.search(title) or not re.fullmatch(r'[A-Z0-9]{8}',docid):continue
                pub=pub_date(x.get('submitDateTime'));u='https://disclosure2.edinet-fsa.go.jp/WZEK0040.aspx?'+urlencode({'S100':docid})
                # EDINET web viewer parameter may change; use stable official search entry and document ID as evidence.
                u='https://disclosure2.edinet-fsa.go.jp/'
                if not pub:continue
                item=base_item(s,u,title+' ['+docid+']',pub,'EDINET 披露索引提交日',ident=hashlib.sha256(('edinet:'+docid).encode()).hexdigest()[:24]);item['category']=5;item['evidence_kind']='官方披露索引；须按文件ID复核原文';item['document_id']=docid
                add_item(db,item,s,st,start,end);matched+=1
            st['found']+=matched;st['windows'].append({'start':str(d),'end':str(d),'status':'ok','found':matched,'checked':matched})
        except Exception as e:st['errors'].append(f'{d}: {redact(e)}')
        if api is api_json and i+1<count:time.sleep(3)
    st['notes'].append('文件索引不是财报分析，需按文件ID复核；集团数据不能代替日本业务数据。')

def scan_gdelt(db,s,st,start,end,api=api_json):
    # Conservative rolling horizon: DOC API access can vary. GDELT timestamps are discovery, not verified publication.
    oldest=dt.datetime.now(JST).date()-dt.timedelta(days=88)
    if end<oldest:st['status']='not_run';st['notes']=['超出GDELT近三个月保守窗口；需站点历史检索'];return
    if start<oldest:st['status']='partial';st['notes'].append('GDELT仅覆盖最近约3个月；较早时段未检索')
    a=max(start,oldest);b=end
    # ArtList timestamps are UTC, date range is JST inclusive.
    def utcstamp(day,finish=False):
        return dt.datetime.combine(day,dt.time(23,59,59) if finish else dt.time(),JST).astimezone(dt.timezone.utc).strftime('%Y%m%d%H%M%S')
    for aa,bb in month_windows(a,b):
        st['requests']+=1
        try:
            j=api('https://api.gdeltproject.org/api/v2/doc/doc',{'query':s['query'],'mode':'ArtList','format':'json','maxrecords':s['limit'],'startdatetime':utcstamp(aa),'enddatetime':utcstamp(bb,True),'sort':'DateDesc'});st['fetched']+=1
            rows=j.get('articles',[]);n=0
            for x in rows:
                u=x.get('url','');title=clean(x.get('title',''))
                if not safe_https(u) or not title:continue
                lead(db,s,u,title,st,'GDELT索引线索，非已核原文',(aa,bb));n+=1
            st['found']+=n;st['windows'].append({'start':str(aa),'end':str(bb),'status':'partial' if n else 'no_match','found':n,'checked':0})
            if n:st['status']='partial'
            if len(rows)>=s['limit']:st['notes'].append('结果达到上限；可能遗漏')
        except Exception as e:st['errors'].append(redact(e))
        if api is api_json:time.sleep(5.5)
    st['notes'].append('Data: The GDELT Project (gdeltproject.org)。仅发现媒体线索，不使用索引时间冒充发布日期，不保证媒体全量。')

def merge_seeds(db,seeds):
    db.setdefault('events',{});db.setdefault('leads',{});db.setdefault('runs',[])
    for item in seeds:
        i=key(item['url']);db['events'].setdefault(i,{**item,'id':i,'revision_count':0})

def finalize(st):
    if st['errors'] and st['status'] not in ('requires_key','manual','budget_skipped'):
        st['status']='partial' if st['checked'] or st['leads'] or st['fetched'] else 'failed'
    elif st['status']=='ok' and not st['checked'] and not st['leads'] and st['fetched']:st['status']='no_match'
    return st

def execute(db,cfg,start,end,args,fetch):
    stats={s['id']:stat_for(s,start,end) for s in cfg}
    # Each independent direct connector uses its own Fetcher and local ledger delta;
    # sequential merging avoids writes racing, and all failures remain visible.
    direct=[s for s in cfg if s['method'] in ('html','archive','rss','appstore','edinet','gdelt') and not args.only_search]
    for s in direct:
        st=stats[s['id']];method=s['method'];limit=args.limit or s['limit']
        try:
            if method in ('html','archive'):scan_html(db,s,st,start,end,fetch,limit)
            elif method=='rss':scan_rss(db,s,st,start,end,fetch,limit)
            elif method=='appstore':scan_app(db,s,st,start,end)
            elif method=='gdelt':scan_gdelt(db,s,st,start,end)
            else:scan_edinet(db,s,st,start,end,args.edinet_days)
        except Exception as e:st['errors'].append(redact(e));st['status']='failed'
        finalize(st);print(json.dumps(st,ensure_ascii=False),flush=True)
    search=[s for s in cfg if s['method']=='search'];budget=args.search_budget
    # Rotate source priority across recurring runs; manual date-range runs begin with all selected sources.
    pos=int(db.get('search_cursor',0))%max(1,len(search)) if not args.start and not args.end else 0
    order=search[pos:]+search[:pos];windows=list(month_windows(start,end));used=0;visited=set()
    for a,b in windows:
        for s in order:
            st=stats[s['id']]
            if not os.getenv('BRAVE_SEARCH_API_KEY'):st['status']='requires_key';st['notes']=['未设置 BRAVE_SEARCH_API_KEY；本信源未检索'];continue
            if used>=budget:
                if not st['requests']:st['status']='budget_skipped'
                elif st['status']!='failed':st['status']='partial'
                continue
            used+=1;visited.add(s['id'])
            try:search_one(db,s,st,a,b,fetch=fetch)
            except Exception as e:st['errors'].append(redact(e));st['windows'].append({'start':str(a),'end':str(b),'status':'failed','found':0,'checked':0})
            if used<budget:time.sleep(1.1)
    if search and not args.start and not args.end:db['search_cursor']=(pos+len(visited))%len(search)
    for s in cfg:
        st=stats[s['id']]
        if s['method']=='manual':st['status']='manual';st['notes']=[s['scope']]
        elif args.only_search and s['method']!='search':st['status']='not_run';st['notes']=['本轮仅主动搜索']
        elif s['method']=='search':
            if st['requests'] and len(st['windows'])<len(windows):st['status']='partial';st['notes'].append('预算限制，部分月份未检索')
            finalize(st);print(json.dumps(st,ensure_ascii=False),flush=True)
        db.setdefault('source_health',{})[s['id']]={**st,'at':now()}
    return list(stats.values())
