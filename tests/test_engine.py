import datetime as dt, json, os, unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from collector import ROOT, read, date_of, key
from engine import *
S={s['id']:s for s in read(ROOT/'sources.json')}
A=dt.date(2026,11,1);B=dt.date(2026,12,9)
class TestAdapters(unittest.TestCase):
 def db(self):return {'events':{},'leads':{},'runs':[]}
 def test_manifest(self):
  self.assertEqual(len(S),152);self.assertEqual(sum(s['id'].startswith('local-') for s in S.values()),47);self.assertTrue(all(s['method'] in METHODS for s in S.values()));self.assertEqual(len({s['group'] for s in S.values()}),7)
 def test_era_jst(self):
  self.assertEqual(date_of('令和8年12月3日'),'2026-12-03');self.assertEqual(pub_date('2026-12-01T18:00:00Z'),'2026-12-02');self.assertEqual(pub_date('Tue, 01 Dec 2026 18:00:00 GMT'),'2026-12-02')
 def test_archive(self):
  self.assertEqual(list(archive_urls(S['mlit-month'],A,B))[0][0],'https://www.mlit.go.jp/report/press/houdou202611.html');self.assertEqual(len(list(archive_urls(S['mlit-month'],A,B))),2);self.assertEqual(list(archive_urls(S['jftc'],A,B))[0][0],'https://www.jftc.go.jp/houdou/pressrelease/shuyohodoR8.html')
 def test_html_realistic_fixture(self):
  s=S['didi'];db=self.db();st=stat_for(s,A,B)
  def f(u):return '<a href="/info/20261204/">2026.12.04 無線配車システムとの連携を拡大</a>' if u==s['url'] else '<h1>無線配車システムとの連携を拡大</h1><p>2026.12.04</p>'
  scan_html(db,s,st,A,B,f,10);self.assertEqual(st['new'],1);self.assertEqual(len(db['events']),1);self.assertEqual(next(iter(db['events'].values()))['review'],'pending');scan_html(db,s,stat_for(s,A,B),A,B,f,10);self.assertEqual(len(db['events']),1)
 def test_rss_relevance_and_source(self):
  s=S['nhk-rss'];db=self.db();st=stat_for(s,A,B);xml='<rss><channel><item><title>タクシー配車サービス開始</title><link>https://www3.nhk.or.jp/news/x</link><pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item><item><title>野球ニュース</title><link>https://www3.nhk.or.jp/news/y</link><pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item><item><title>タクシー</title><link>https://wrong.example/x</link><pubDate>Tue, 01 Dec 2026 00:00:00 GMT</pubDate></item></channel></rss>';scan_rss(db,s,st,A,B,lambda _:xml,10);self.assertEqual(st['checked'],1);self.assertEqual(st['excluded'],2);self.assertEqual(next(iter(db['events'].values()))['review'],'pending')
 def test_app_versions_and_id(self):
  s=S['go-app'];db=self.db();st=stat_for(s,A,B)
  def api(u,p,h=None):return {'results':[{'trackId':1254341709,'trackName':'GO','version':'8.1','currentVersionReleaseDate':'2026-12-01T00:00:00Z','averageUserRating':4.5}]}
  scan_app(db,s,st,A,B,api);scan_app(db,s,stat_for(s,A,B),A,B,api);self.assertEqual(len(db['events']),1);self.assertEqual(db['app_snapshots']['go-app']['version'],'8.1');self.assertEqual(next(iter(db['events'].values()))['review'],'pending')
  def api2(u,p,h=None):return {'results':[{'trackId':1254341709,'trackName':'GO','version':'8.2','currentVersionReleaseDate':'2026-12-03T00:00:00Z'}]}
  scan_app(db,s,stat_for(s,A,B),A,B,api2);self.assertEqual(len(db['events']),2)
 def test_search_domain_and_pending(self):
  s=S['nikkei'];db=self.db();st=stat_for(s,A,B)
  def api(u,p,h):
   self.assertIn('site:nikkei.com',p['q']);self.assertEqual(p['freshness'],'2026-11-01to2026-12-09');return {'web':{'results':[{'title':'タクシー 配車','url':'https://www.nikkei.com/article/X'},{'title':'not allowed','url':'https://nikkei.com.evil.example/x'}]}}
  search_one(db,s,st,A,B,api);self.assertEqual(len(db['leads']),1);self.assertEqual(len(db['events']),0);self.assertEqual(st['status'],'partial');self.assertEqual(st['excluded'],1)
 def test_gdelt_undated(self):
  s=S['gdelt-taxi'];db=self.db();b=dt.datetime.now(JST).date()-dt.timedelta(days=1);a=b-dt.timedelta(days=7);st=stat_for(s,a,b)
  def api(u,p,h=None):return {'articles':[{'url':'https://www.nikkei.com/article/X','title':'タクシー','seendate':'20261201T000000Z'}]}
  scan_gdelt(db,s,st,a,b,api);self.assertTrue(db['leads']);self.assertEqual(len(db['events']),0);self.assertEqual(next(iter(db['leads'].values()))['publication_date'],'')
 def test_edinet_secret_and_document(self):
  s=S['edinet'];db=self.db();st=stat_for(s,A,B)
  with patch.dict(os.environ,{'EDINET_API_KEY':'secret-x'}):
   def api(u,p,h=None):return {'metadata':{'status':'200'},'results':[{'docID':'S100ABCD','filerName':'ソフトバンク','docDescription':'有価証券報告書','submitDateTime':'2026-12-09 10:00:00','withdrawalStatus':'0','disclosureStatus':'0'}]}
   scan_edinet(db,s,st,A,B,1,api);self.assertEqual(st['new'],1);self.assertNotIn('secret-x',json.dumps(db));self.assertEqual(next(iter(db['events'].values()))['document_id'],'S100ABCD')
 def test_requires_key_manual_budget(self):
  s=S['nikkei'];db=self.db();a=SimpleNamespace(only_search=False,search_budget=0,limit=None,edinet_days=7,start=str(A),end=str(B))
  with patch.dict(os.environ,{'BRAVE_SEARCH_API_KEY':'','EDINET_API_KEY':''}):
   stats=execute(db,[s,S['edinet'],S['jpx']],A,B,a,lambda _:None);self.assertEqual([x['status'] for x in stats],['requires_key','requires_key','manual'])
 def test_existing_ledger_preservation(self):
  db=self.db();merge_seeds(db,read(ROOT/'data'/'seed.json'));old=json.dumps(db['events'],ensure_ascii=False);a=SimpleNamespace(only_search=False,search_budget=0,limit=1,edinet_days=0,start=str(A),end=str(B))
  def fail(u):raise RuntimeError('network down')
  stats=execute(db,[S['didi']],A,B,a,fail);self.assertEqual(stats[0]['status'],'failed');self.assertEqual(json.dumps(db['events'],ensure_ascii=False),old)
if __name__=='__main__':unittest.main()
