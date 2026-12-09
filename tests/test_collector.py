import json, unittest, copy
from pathlib import Path
from collector import listing, detail, merge, run, key, build, read, ROOT
from tempfile import TemporaryDirectory
CFG=read(ROOT/'sources.json')
class TestCollector(unittest.TestCase):
    def test_date_and_path(self):
        for src,href in zip(CFG,['/news/171','/jp/news/20261201/','/jp/ja/newsroom/feature/']):
            links=listing(f'<div><time>2026年12月1日</time><a href="{href}">予約サービスについてのお知らせ</a></div><a href="https://bad.example{href}">invalid link</a>',src)
            self.assertEqual(len(links),1); self.assertEqual(links[0]['list_date'],'2026-12-01')
            item=detail('<meta property="og:title" content="予約サービスについてのお知らせ"><meta property="article:published_time" content="2026-12-01T10:00:00+09:00">',links[0],src)
            self.assertEqual(item['published'],'2026-12-01');self.assertEqual(item['review'],'pending')
    def test_dedup_revision(self):
        src=CFG[0]; link={'url':'https://go.goinc.jp/news/171','list_date':'2026-12-01'}; item=detail('<h2>予約サービスについてのお知らせ</h2>',link,src); item['scan_signature']='initial'; store={}
        self.assertEqual(merge(store,item),'new'); store[item['id']]['scan_signature']='wrong'; self.assertEqual(merge(store,item),'updated'); self.assertEqual(merge(store,item),'unchanged'); self.assertEqual(len(store),1)
        duplicate=copy.deepcopy(item);duplicate['url']='https://go.goinc.jp/news/172';duplicate['id']=key(duplicate['url']);self.assertEqual(merge(store,duplicate),'duplicate');self.assertEqual(len(store),1)
    def test_failed_source_preserves_history(self):
        store={'x':{'id':'x'}}
        def fail(url): raise RuntimeError('test network failure')
        stat=run(CFG,store,fail);self.assertTrue(all(x['status']=='failed' for x in stat));self.assertEqual(store,{'x':{'id':'x'}})
    def test_end_to_end(self):
        src=CFG[0]; store={}
        def fixture(url):
            return '<a href="/news/171">2026.12.01 予約サービスについてのお知らせ</a>' if url==src['url'] else '<h2>予約サービスについてのお知らせ</h2>'
        stats=run([src],store,fixture);self.assertEqual(stats[0]['new'],1)
        stats=run([src],store,fixture);self.assertEqual(stats[0]['unchanged'],1);self.assertEqual(len(store),1)
        with TemporaryDirectory() as t:
            p=Path(t)/'index.html';build({'events':store,'runs':[]},[src],p);self.assertIn('予約サービスについてのお知らせ',p.read_text());self.assertNotIn('/*__DATA__*/',p.read_text())
    def test_no_date_no_record(self):
        with self.assertRaises(ValueError):detail('<h2>予約サービスについてのお知らせ</h2>',{'url':'https://go.goinc.jp/news/1','list_date':''},CFG[0])
    def test_xss_payload(self):
        with TemporaryDirectory() as t:
            p=Path(t)/'index.html';build({'events':{'x':{'published':'2026-12-01','id':'x','original_title':'</script><script>alert(1)</script>'}},'runs':[]},CFG,p);self.assertNotIn('</script><script>alert(1)',p.read_text())
if __name__=='__main__': unittest.main()
