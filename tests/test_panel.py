"""Kamera veya ffmpeg gerektirmeyen testler: python3 -m unittest discover tests"""
import http.client, io, json, os, sys, tempfile, threading, time, unittest, zipfile
from urllib.parse import quote

ROOT = tempfile.mkdtemp()
os.environ['KP_ROOT'] = ROOT
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'app'))
import panel  # noqa: E402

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
        os.makedirs(panel.WORK)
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

    def test_range_and_traversal(self):
        s, h, b = self.call('GET', '/video?f=' + quote(REC), auth=True, Range='bytes=10-19')
        self.assertEqual((s, len(b), h['Content-Range']), (206, 10, 'bytes 10-19/5000'))
        for p in ('../.kamera/ayar.json', '_Saklananlar/../../.kamera/ayar.json', '/etc/passwd'):
            self.assertEqual(self.call('GET', '/video?f=' + quote(p), auth=True)[0], 400, p)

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

    def test_names(self):
        self.assertEqual(panel.slug('Giriş Kapısı'), 'Giris-Kapisi')
        self.assertEqual(panel.clean_folder(' Giriş / Kapı '), 'Giriş/Kapı')
        for bad in ('', '../x', '_Saklananlar', '.gizli', 'a/b/c/d', '2026-12-18', 'a\\b'):
            with self.assertRaises(panel.Hata, msg=bad):
                panel.clean_folder(bad)

    def test_password_is_removed_from_errors(self):
        self.assertNotIn('p@ss', panel.scrub('rtsp://u:p%40ss@x p@ss', {'parola': 'p@ss'}))


if __name__ == '__main__':
    unittest.main()
