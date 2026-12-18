"""Kamera veya ffmpeg gerektirmeyen testler: python3 -m unittest discover tests"""
import gzip, http.client, io, json, os, re, shutil, subprocess, sys, tempfile, threading, time, unittest, zipfile
from unittest import mock
from urllib.parse import quote

ROOT = tempfile.mkdtemp()
os.environ['KP_ROOT'] = ROOT
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
import onvif  # noqa: E402
import panel  # noqa: E402
from depo import Bozuk, Depo  # noqa: E402

os.makedirs(panel.WORK)
panel.open_db()

REC = 'Giriş/Kapı/2026-12-18/2026-12-18_14-30_Giris.mp4'


def make(rel, size=1000, end=None):
    p = os.path.join(panel.REC, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'wb') as f:
        f.write(os.urandom(size))
    if end:
        os.utime(p, (end, end))
    return p


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        panel.set_pw('deneme-sifre')
        make(REC, 5000, time.mktime((2026, 12, 18, 14, 40, 0, 0, 0, -1)))
        panel.scan()
        cls.srv = panel.Server(('127.0.0.1', 0), panel.H)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        r = cls.call('POST', '/api/giris', {'parola': 'deneme-sifre'})
        cls.cookie = r[1]['Set-Cookie'].split(';')[0]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        panel.fail_times.clear()

    @classmethod
    def call(cls, method, path, body=None, auth=False, **headers):
        c = http.client.HTTPConnection('127.0.0.1', cls.srv.server_port, timeout=10)
        if body is not None:
            headers.setdefault('X-Panel', '1')
        if auth:
            headers['Cookie'] = cls.cookie
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), data

    def test_login_required(self):
        for p in ('/api/durum', '/api/kayitlar', '/zip', '/canli?id=x', '/anlik?id=x', '/video?f=' + quote(REC)):
            self.assertEqual(self.call('GET', p)[0], 401, p)
        self.assertEqual(self.call('POST', '/api/sec', {'yollar': [REC]})[0], 401)

    def test_wrong_password_is_limited(self):
        for _ in range(8):
            self.assertIn('yanlış', self.call('POST', '/api/giris', {'parola': 'x'})[2].decode())
        self.assertIn('Çok fazla', self.call('POST', '/api/giris', {'parola': 'deneme-sifre'})[2].decode())

    def test_cross_site_post_is_rejected(self):
        self.assertEqual(self.call('POST', '/api/cikis', {}, True, **{'X-Panel': '0'})[0], 403)

    def test_setup_is_closed_once_password_exists(self):
        self.assertIn('zaten', self.call('POST', '/api/kurulum', {'kod': 'x', 'parola': 'baska-sifre'})[2].decode())

    def test_camera_password_is_never_returned(self):
        panel.conf['kameralar'] = [dict(id='a', ad='Giriş', ip='10.0.0.2', kullanici='u', parola='GIZLI', klasor='G', aktif=False)]
        try:
            s, _, b = self.call('GET', '/api/durum', auth=True)
            self.assertEqual(s, 200)
            self.assertNotIn(b'GIZLI', b)
        finally:
            panel.conf['kameralar'] = []

    def test_extras_can_be_switched_off(self):
        cam = dict(id='k', ad='K', ip='10.0.0.2', kullanici='u', parola='p', klasor='K', aktif=True)
        panel.conf['kameralar'] = [cam]
        with mock.patch.object(panel.Recorder, 'start'), mock.patch.object(panel.Watcher, 'start'), mock.patch.object(panel.subprocess, 'run') as run:
            try:
                panel.sync_recorders()
                rec = panel.recorders['k']
                self.assertIn('k', panel.watchers)
                self.assertEqual(self.call('POST', '/api/ayar', {'olay_dinle': False, 'onizleme': False}, True)[0], 200)
                self.assertNotIn('k', panel.watchers)
                self.assertIs(panel.recorders['k'], rec, 'kayit yeniden baslamamali')
                self.assertTrue(panel.worth_keeping('k', 'K', 1, 2))
                panel.make_thumb(REC)
                run.assert_not_called()
            finally:
                self.assertEqual(self.call('POST', '/api/ayar', {'limit_gb': 10 ** 9}, True)[0], 400)
                panel.recorders.clear()
                panel.watchers.clear()
                panel.conf.update(kameralar=[], olay_dinle=True, onizleme=True)

    def test_database_endpoints(self):
        name = json.loads(self.call('POST', '/api/db-yedekle', {}, True)[2])['ad']
        self.assertEqual(self.call('GET', '/db-indir?ad=' + name, auth=True)[2][:15], b'SQLite format 3')
        for bad in ('../locam.db', 'locam.db', '/etc/passwd'):
            self.assertEqual(self.call('GET', '/db-indir?ad=' + quote(bad), auth=True)[0], 400)
        self.assertEqual(json.loads(self.call('POST', '/api/db-kontrol', {}, True)[2]), {'saglam': True, 'yedek': None})
        self.assertEqual(self.call('POST', '/api/db-geri-yukle', {'ad': name}, True)[0], 200)
        self.assertEqual(self.call('GET', '/db-indir?ad=' + name)[0], 401)

    def test_video_settings_are_checked_before_the_camera(self):
        cam = dict(id='v', ad='V', ip='10.0.0.2', kullanici='u', parola='p', klasor='V', aktif=False)
        info = {'model': 'X', 'ana': {'w': 2560, 'h': 1440, 'kbps': 2560}, 'secenek': {'cozunurluk': [[2560, 1440], [1920, 1080]], 'kbps': [256, 2560]}}
        panel.conf['kameralar'] = [cam]
        panel.db.put('kamera:v', json.dumps(info))
        try:
            with mock.patch.object(onvif, 'set_video', return_value={'w': 1920, 'h': 1080, 'kbps': 1024}) as f, mock.patch.object(onvif, 'info', return_value=info):
                for bad in ({'w': 4000, 'h': 2000, 'kbps': 1024}, {'w': 1920, 'h': 1080, 'kbps': 99999}, {'w': 1920}):
                    self.assertEqual(self.call('POST', '/api/kamera-goruntu', dict(bad, id='v'), True)[0], 400, bad)
                f.assert_not_called()
                self.assertEqual(self.call('POST', '/api/kamera-goruntu', {'id': 'v', 'w': 1920, 'h': 1080, 'kbps': 1024}, True)[0], 200)
                f.assert_called_once()
            self.assertEqual(json.loads(self.call('GET', '/api/olaylar?tur=sistem&kamera=V', auth=True)[2])[0]['tur'], 'ayar')
            self.assertEqual(json.loads(self.call('GET', '/api/plan', auth=True)[2])['kameralar'][0]['kbps'], 2560)
        finally:
            panel.conf['kameralar'] = []

    def test_range_and_traversal(self):
        s, h, b = self.call('GET', '/video?f=' + quote(REC), auth=True, Range='bytes=10-19')
        self.assertEqual((s, len(b), h['Content-Range']), (206, 10, 'bytes 10-19/5000'))
        for p in ('../.kamera/ayar.json', '_Saklananlar/../../.kamera/ayar.json', '/etc/passwd'):
            self.assertEqual(self.call('GET', '/video?f=' + quote(p), auth=True)[0], 400, p)

    def test_page_is_compressed_and_cached(self):
        s, h, b = self.call('GET', '/', **{'Accept-Encoding': 'gzip'})
        self.assertEqual((s, h['Content-Encoding']), (200, 'gzip'))
        self.assertIn('frame-ancestors', h['Content-Security-Policy'])
        self.assertEqual(gzip.decompress(b), self.call('GET', '/')[2])
        s, h2, b = self.call('GET', '/', **{'If-None-Match': h['ETag']})
        self.assertEqual((s, b), (304, b''))

    def test_status_summary(self):
        now = time.time()
        try:
            panel.db.x('DELETE FROM kayit')
            for i in range(300):
                panel.db.add('a/%d' % i, {'bas': now - i * 600, 'bit': now, 'boyut': 10, 'ad': 'A' if i % 2 else 'B', 'klasor': 'a'})
            d = json.loads(self.call('GET', '/api/durum', auth=True)[2])
            self.assertEqual(d['kullanilan'], 3000)
            self.assertAlmostEqual(d['ilk'], now - 299 * 600, delta=1)
            self.assertEqual(panel.summary()['per']['A']['boyut'], 1500)
            self.assertIn(panel.summary()['son24'], (1440, 1450))
        finally:
            panel.db.x('DELETE FROM kayit')
            panel.scan()

    def test_query_and_zip(self):
        q = 'bas=2026-12-18T14:35&bit=2026-12-18T15:00'
        self.assertEqual(len(json.loads(self.call('GET', '/api/kayitlar?' + q, auth=True)[2])), 1)
        self.assertEqual(json.loads(self.call('GET', '/api/kayitlar?bas=2026-12-18T15:00&bit=2026-12-18T16:00', auth=True)[2]), [])
        sel = json.loads(self.call('POST', '/api/sec', {'yollar': [REC, '../x']}, True)[2])['secim']
        for path in ('/zip?' + q, '/zip?secim=' + sel):
            z = zipfile.ZipFile(io.BytesIO(self.call('GET', path, auth=True)[2]))
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist(), ['Giris/2026-12-18_14-30_Giris.mp4', 'bilgi.txt'])
            self.assertIn(b'SHA-256', z.read('bilgi.txt'))


class Files(unittest.TestCase):
    def test_cleanup_removes_oldest_recordings_only(self):
        old = make('Depo/2020-01-01/2020-01-01_10-00_Depo.mp4', 4000)
        new = make('Depo/2020-01-02/2020-01-02_10-00_Depo.mp4', 4000)
        mine = make('Depo/2020-01-01/notlar.txt', 10)
        kept = make('_Saklananlar/2019-01-01_10-00_Depo.mp4', 10)
        panel.scan()
        saved = dict(panel.conf)
        try:
            panel.conf.update(limit_gb=(panel.used_bytes() - 1) / panel.GB, min_bos_gb=0)
            panel.cleanup()
        finally:
            panel.conf.update(saved)
        self.assertEqual([os.path.exists(x) for x in (old, new, mine, kept)], [False, True, True, True])
        os.unlink(kept)

    def test_scan_keeps_recordings_added_meanwhile(self):
        rel = 'Depo/2020-02-01/2020-02-01_10-00_Depo.mp4'
        p = make(rel)
        walk = os.walk

        def racing(*a):
            os.rename(p, p + '.x')                      # tarama bu dosyayi gormeden gecer
            out = list(walk(*a))
            os.rename(p + '.x', p)
            panel.db.add(rel, panel.parse_rec(rel, os.stat(p)))
            return out
        panel.db.add('yok/2020-02-01/2020-02-01_10-00_Yok.mp4', dict(bas=1, bit=2, boyut=3, ad='Yok', klasor='yok'))
        with mock.patch.object(panel.os, 'walk', racing):
            panel.scan()
        self.assertTrue(panel.db.has(rel))
        self.assertFalse(panel.db.has('yok/2020-02-01/2020-02-01_10-00_Yok.mp4'))

    def test_names(self):
        self.assertEqual(panel.slug('Giriş Kapısı'), 'Giris-Kapisi')
        self.assertEqual(panel.clean_folder(' Giriş / Kapı '), 'Giriş/Kapı')
        for bad in ('', '../x', '_Saklananlar', '.gizli', 'a/b/c/d', '2026-12-18', 'a\\b'):
            with self.assertRaises(panel.Hata, msg=bad):
                panel.clean_folder(bad)

    def test_password_is_removed_from_errors(self):
        self.assertNotIn('p@ss', panel.scrub('rtsp://u:p%40ss@x p@ss', {'parola': 'p@ss'}))


class Veritabani(unittest.TestCase):
    def setUp(self):
        d = tempfile.mkdtemp()
        self.path = os.path.join(d, 'x.db')
        self.logs = []
        self.db = Depo(self.path, os.path.join(d, 'yedek'), lambda *a: self.logs.append(a))
        self.addCleanup(lambda: self.db.close())

    def rec(self, bas, bit, ad='A'):
        return {'bas': bas, 'bit': bit, 'boyut': 1, 'ad': ad, 'klasor': 'k'}

    def test_recording_is_marked_by_events(self):
        self.db.event('A', 'hareket', bas=100, bit=110)
        self.db.event('A', 'insan', bas=200)                        # suruyor
        self.db.event('B', 'insan', bas=50, bit=60)
        self.db.event('A', 'koptu', bas=20, bit=30)
        for t, want in (((0, 90), (0, 0)), ((90, 105), (1, 0)), ((105, 150), (1, 0)), ((111, 150), (0, 0)), ((500, 600), (1, 1))):
            self.assertEqual(self.db.marks('A', *t), want, t)

    def test_corrupt_database_is_rebuilt_from_backup(self):
        self.db.event('A', 'koptu', 'deneme', bas=5, bit=6)
        self.db.backup()
        self.db.close()
        with open(self.path, 'r+b') as f:
            f.write(b'bozuk' * 2000)
        self.db = Depo(self.path, self.db.backups, lambda *a: self.logs.append(a))
        self.assertEqual(self.db.one('SELECT detay FROM olay'), 'deneme')
        self.assertTrue(os.path.exists(self.path + '.bozuk'))

    def test_corrupt_backup_is_refused_and_data_kept(self):
        self.db.add('a', self.rec(1, 2))
        name = self.db.backup()
        with open(self.db.backup_path(name), 'r+b') as f:
            f.write(b'bozuk' * 2000)
        with self.assertRaises(Bozuk):
            self.db.restore(name)
        self.assertTrue(self.db.has('a'))
        with self.assertRaises(Bozuk):
            self.db.restore('../x.db')

    def test_restore_and_backup_limit(self):
        self.db.add('a', self.rec(1, 2))
        name = self.db.backup()
        self.db.remove('a')
        self.db.restore(name)
        self.assertTrue(self.db.has('a'))
        self.assertEqual(self.db.repair(), (True, None))
        for i in range(10):
            open(os.path.join(self.db.backups, 'locam-2020-01-%02d_00-00-00.db' % (i + 1)), 'w').close()
        self.db.backup()
        self.assertEqual(len(self.db.backup_list()), 7)

    def test_sync_keeps_marks_and_previews(self):
        self.db.add('a', self.rec(1, 2))
        self.db.x("UPDATE kayit SET insan=1, kucuk=1 WHERE yol='a'")
        self.assertEqual(self.db.sync({'a': self.rec(1, 2), 'b': self.rec(3, 4)}, lambda k: False), (1, 0))
        self.assertEqual(self.db.q("SELECT insan,kucuk FROM kayit WHERE yol='a'"), [{'insan': 1, 'kucuk': 1}])


class Olaylar(unittest.TestCase):
    def setUp(self):
        panel.db.x('DELETE FROM olay')
        self.w = panel.Watcher(dict(id='w1', ad='Koridor', ip='10.0.0.9', kullanici='u', parola='p'))
        panel.watchers['w1'] = self.w
        self.addCleanup(panel.watchers.clear)

    def test_short_gaps_are_one_event(self):
        for t, on in ((100, True), (103, True), (105, False), (112, True), (115, False), (200, True), (204, False)):
            self.w.see('hareket', on, t)
        self.assertEqual([(r['bas'], r['bit']) for r in panel.db.q('SELECT bas,bit FROM olay ORDER BY bas')], [(100, 115), (200, 204)])

    def test_motion_recording_keeps_footage_when_unsure(self):
        keep = lambda a, b: panel.worth_keeping('w1', 'Koridor', a, b)
        self.assertTrue(keep(1000, 1120), 'olay baglantisi hic kurulmadi')
        self.w.blind.clear()
        self.w.blind.append([0, 500])
        self.assertFalse(keep(1000, 1120))
        self.w.see('hareket', True, 1125)
        self.w.see('hareket', False, 1126)
        self.assertTrue(keep(1000, 1120), 'olaydan hemen onceki parca')
        self.assertFalse(keep(3000, 3120))
        self.w.blind.append([3100, None])
        self.assertTrue(keep(3000, 3120), 'baglanti parca sirasinda koptu')
        self.assertTrue(panel.worth_keeping('yok', 'Koridor', 3000, 3120))


class Onvif(unittest.TestCase):
    CAM = dict(id='o', ad='O', ip='10.0.0.9', kullanici='u', parola='p')

    def answer(self, body):
        return mock.patch.object(onvif, 'call', lambda *a, **k: onvif.strip(onvif.ET.fromstring(
            '<e:Envelope xmlns:e="e" xmlns:t="t">%s</e:Envelope>' % body)))

    def test_events(self):
        m = '<t:NotificationMessage><t:SimpleItem Value="%s" Name="%s"/></t:NotificationMessage>'
        with self.answer(m % ('true', 'IsMotion') * 3 + m % ('x', 'Rule') + m % ('false', 'IsMotion') + m % ('true', 'IsPeople')):
            self.assertEqual(onvif.pull(self.CAM, ('', '/x', 80)), [('hareket', True), ('hareket', False), ('insan', True)])

    def test_subscription_never_leaves_the_camera(self):
        with self.answer('<t:Address>http://baska.sunucu:1024/event-1</t:Address>'):
            self.assertEqual(onvif.subscribe(self.CAM)[1:], ('/event-1', 1024))

    def test_unapplied_setting_is_reported(self):
        c = ('<t:Configurations token="main"><t:Resolution><t:Width>1920</t:Width><t:Height>1080</t:Height></t:Resolution>'
             '<t:RateControl><t:BitrateLimit>1024</t:BitrateLimit></t:RateControl></t:Configurations>')
        with self.answer(c):
            self.assertEqual(onvif.set_video(self.CAM, 1920, 1080, 1024)['kbps'], 1024)
            with self.assertRaises(onvif.OnvifHata):
                onvif.set_video(self.CAM, 2560, 1440, 2048)


@unittest.skipUnless(shutil.which('node'), 'node yok')
class Arayuz(unittest.TestCase):
    def js(self, code):
        with open(os.path.join(panel.HERE, 'panel.html'), encoding='utf-8') as f:
            html = f.read()
        fns = [re.search(r'^function %s\(.*$' % n, html, re.M)[0] for n in ('hazir', 'yeniHiz')]
        r = subprocess.run(['node', '-e', '\n'.join(fns) + '\nconsole.log(JSON.stringify(%s))' % code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_script_parses(self):
        self.js("(()=>{const h=require('fs').readFileSync(%s,'utf8');new Function(h.match(/<script>([\\s\\S]*)<\\/script>/)[1]);return 1})()"
                % json.dumps(os.path.join(panel.HERE, 'panel.html')))

    def test_presets_stay_within_the_camera(self):
        self.assertEqual([x[2:] for x in self.js('hazir({cozunurluk:[[2560,1440],[1920,1080]],kbps:[256,2560]})')],
                         [[[2560, 1440], 2560], [[2560, 1440], 1280], [[1920, 1080], 768]])
        self.assertEqual([x[2:] for x in self.js('hazir({cozunurluk:[[2304,1296],[1920,1080],[640,360]],kbps:[256,2048]})')],
                         [[[2304, 1296], 2048], [[2304, 1296], 1024], [[1920, 1080], 768]])
        self.assertEqual([x[3] for x in self.js('hazir({cozunurluk:[[1280,720]],kbps:[128,512]})')], [512, 256, 256])

    def test_estimate_does_not_promise_savings_for_quiet_cameras(self):
        speed = lambda avg, cap, new: self.js('yeniHiz({bayt_sn:%d,kbps:%d},%d)' % (avg, cap, new))
        self.assertEqual(speed(40000, 2560, 768), 40000)
        self.assertEqual(speed(220000, 2048, 1024), (1024 + 32) * 125)
        self.assertEqual(speed(40000, 1024, 2560), 40000)
        self.assertGreater(speed(150000, 1228, 2048), 150000)


if __name__ == '__main__':
    unittest.main()
