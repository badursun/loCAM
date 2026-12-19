"""Kayit listesi ve olaylar (SQLite). Videolarin kaynagi diskteki dosyalardir: liste her zaman yeniden kurulabilir,
yalniz olaylar ve kamera bilgileri buraya ozeldir."""
import os, re, sqlite3, threading, time

SCHEMA = """
CREATE TABLE IF NOT EXISTS kayit(yol TEXT PRIMARY KEY, bas REAL NOT NULL, bit REAL NOT NULL, boyut INTEGER NOT NULL,
  ad TEXT NOT NULL, klasor TEXT NOT NULL, hareket INTEGER NOT NULL DEFAULT 0, insan INTEGER NOT NULL DEFAULT 0,
  kucuk INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS kayit_bas ON kayit(bas);
CREATE INDEX IF NOT EXISTS kayit_ad ON kayit(ad, bas);
CREATE TABLE IF NOT EXISTS olay(id INTEGER PRIMARY KEY, bas REAL NOT NULL, bit REAL, ad TEXT NOT NULL, tur TEXT NOT NULL, detay TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS olay_bas ON olay(bas);
CREATE INDEX IF NOT EXISTS olay_ad ON olay(ad, bas);
CREATE TABLE IF NOT EXISTS bilgi(anahtar TEXT PRIMARY KEY, deger TEXT NOT NULL);
"""
INSAN = ('insan',)
HAREKET = ('hareket', 'insan', 'cizgi', 'bolge', 'kurcalama', 'akilli')
BACKUP_RE = re.compile(r'^locam-\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.db$')
KEEP = 7


class Bozuk(Exception):
    pass


class Depo:
    def __init__(self, path, backups, log=print):
        self.path, self.backups, self.log = path, backups, log
        self.lock = threading.RLock()
        self.db = None
        os.makedirs(backups, mode=0o700, exist_ok=True)
        try:
            self._open()
            if self._check(True) != 'ok':
                raise sqlite3.DatabaseError('quick_check')
        except sqlite3.DatabaseError as e:
            log('veritabani bozuk, yeniden kuruluyor:', repr(e))
            self._rebuild()

    def _open(self):
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=30)
        try:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=NORMAL')
            db.execute('PRAGMA cache_size=-4000')
            db.executescript(SCHEMA)
        except sqlite3.DatabaseError:
            db.close()
            raise
        self.db = db

    def close(self):
        with self.lock:
            if self.db:
                self.db.close()
                self.db = None

    def _check(self, quick=False):
        return self.db.execute('PRAGMA quick_check(1)' if quick else 'PRAGMA integrity_check(5)').fetchone()[0]

    def _set_aside(self):
        self.close()
        for s in ('-wal', '-shm'):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)
        if os.path.exists(self.path):
            os.replace(self.path, self.path + '.bozuk')

    def _rebuild(self):
        """Son saglam yedekten olaylari al; hicbiri yoksa bos basla. Kayit listesi sonraki taramada dosyalardan dolar."""
        with self.lock:
            self._set_aside()
            for b in self.backup_list():
                src = os.path.join(self.backups, b['ad'])
                try:
                    self._copy_in(src)
                    self.log('yedekten donuldu:', b['ad'])
                    return b['ad']
                except (sqlite3.DatabaseError, OSError) as e:
                    self.log('yedek kullanilamadi:', b['ad'], repr(e))
            self._open()
            return None

    def _copy_in(self, src):
        """Yedegi once gecici dosyada dogrula, sonra yerine koy."""
        tmp = self.path + '.yeni'
        for p in (tmp, tmp + '-wal', tmp + '-shm'):
            if os.path.exists(p):
                os.unlink(p)
        a = sqlite3.connect('file:%s?mode=ro' % src, uri=True)
        b = sqlite3.connect(tmp)
        try:
            if a.execute('PRAGMA integrity_check(1)').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('yedek bozuk')
            a.execute('SELECT count(*) FROM olay').fetchone()
            a.backup(b)
        finally:
            a.close()
            b.close()
        self.close()
        for s in ('-wal', '-shm'):
            if os.path.exists(self.path + s):
                os.unlink(self.path + s)
        os.replace(tmp, self.path)
        self._open()

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def one(self, sql, args=()):
        with self.lock:
            r = self.db.execute(sql, args).fetchone()
            return r[0] if r else None

    def x(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).rowcount

    # ------------------------------------------------------------ kayitlar
    def marks(self, ad, bas, bit):
        t = {r['tur'] for r in self.q('SELECT DISTINCT tur FROM olay WHERE ad=? AND bas<? AND (bit IS NULL OR bit>=?)', (ad, bit, bas))}
        return int(bool(t & set(HAREKET))), int(bool(t & set(INSAN)))

    def add(self, yol, r):
        h, i = self.marks(r['ad'], r['bas'], r['bit'])
        self.x('INSERT OR REPLACE INTO kayit VALUES(?,?,?,?,?,?,?,?,0)', (yol, r['bas'], r['bit'], r['boyut'], r['ad'], r['klasor'], h, i))

    def remark(self, ad, bas, bit):
        """Gec gelen olaylar icin araliktaki kayitlarin isaretini tazele."""
        for r in self.q('SELECT yol,bas,bit,hareket,insan FROM kayit WHERE ad=? AND bas<? AND bit>?', (ad, bit, bas)):
            m = self.marks(ad, r['bas'], r['bit'])
            if m != (r['hareket'], r['insan']):
                self.x('UPDATE kayit SET hareket=?, insan=? WHERE yol=?', m + (r['yol'],))

    def remove(self, yol):
        self.x('DELETE FROM kayit WHERE yol=?', (yol,))

    def has(self, yol):
        return self.one('SELECT 1 FROM kayit WHERE yol=?', (yol,)) is not None

    def sync(self, found, exists):
        """Disk taramasini listeye isle. Tarama surerken eklenen kayit, dosyasi varsa korunur."""
        have = {r['yol']: (r['boyut'], r['bit']) for r in self.q('SELECT yol,boyut,bit FROM kayit')}
        gone = [k for k in have if k not in found and not exists(k)]
        new = [(k, r) for k, r in found.items() if have.get(k) != (r['boyut'], r['bit'])]
        for part in range(0, len(gone), 500):
            with self.lock:
                self.db.execute('BEGIN')
                self.db.executemany('DELETE FROM kayit WHERE yol=?', [(k,) for k in gone[part:part + 500]])
                self.db.execute('COMMIT')
        for part in range(0, len(new), 200):
            with self.lock:
                self.db.execute('BEGIN')
                for k, r in new[part:part + 200]:
                    self.add(k, r)
                self.db.execute('COMMIT')
        return len(new), len(gone)

    # ------------------------------------------------------------ olaylar
    def event(self, ad, tur, detay='', bas=None, bit=None):
        with self.lock:
            return self.db.execute('INSERT INTO olay(bas,bit,ad,tur,detay) VALUES(?,?,?,?,?)', (bas or time.time(), bit, ad, tur, detay)).lastrowid

    def event_end(self, i, t=None):
        self.x('UPDATE olay SET bit=? WHERE id=?', (t or time.time(), i))

    def close_open(self):
        """Panel kapaliyken yarim kalan olaylar: bitisi bilinmiyor, baslangicta kapat."""
        self.x('UPDATE olay SET bit=bas WHERE bit IS NULL')

    def get(self, key):
        return self.one('SELECT deger FROM bilgi WHERE anahtar=?', (key,))

    def put(self, key, value):
        self.x('INSERT OR REPLACE INTO bilgi VALUES(?,?)', (key, value))

    # ------------------------------------------------------------ bakim
    def backup(self):
        name = time.strftime('locam-%Y-%m-%d_%H-%M-%S.db')
        tmp = os.path.join(self.backups, name + '.tmp')
        b = sqlite3.connect(tmp)
        try:
            with self.lock:
                self.db.backup(b)
            ok = b.execute('PRAGMA integrity_check(1)').fetchone()[0] == 'ok'
        finally:
            b.close()
        if not ok:
            os.unlink(tmp)
            raise Bozuk('Yedek doğrulanamadı. Önce Kontrol et ve onar seçeneğini kullan.')
        os.chmod(tmp, 0o600)
        os.replace(tmp, os.path.join(self.backups, name))
        for old in self.backup_list()[KEEP:]:
            os.unlink(os.path.join(self.backups, old['ad']))
        return name

    def backup_list(self):
        out = []
        for n in os.listdir(self.backups):
            if BACKUP_RE.match(n):
                s = os.stat(os.path.join(self.backups, n))
                out.append({'ad': n, 'boyut': s.st_size, 't': s.st_mtime})
        return sorted(out, key=lambda x: x['ad'], reverse=True)

    def backup_path(self, name):
        return os.path.join(self.backups, name) if isinstance(name, str) and BACKUP_RE.match(name) \
            and os.path.isfile(os.path.join(self.backups, name)) else None

    def restore(self, name):
        src = self.backup_path(name)
        if not src:
            raise Bozuk('Yedek bulunamadı.')
        with self.lock:
            try:
                self._copy_in(src)
            except sqlite3.DatabaseError:
                if not self.db:
                    self._open()
                raise Bozuk('Bu yedek bozuk, geri yüklenmedi.')

    def repair(self):
        """(saglam mi, kullanilan yedek). Bozuksa yeniden kurar."""
        with self.lock:
            try:
                if self._check() == 'ok':
                    self.db.execute('REINDEX')
                    return True, None
            except sqlite3.DatabaseError:
                pass
            return False, self._rebuild()

    def size(self):
        return sum(os.path.getsize(self.path + s) for s in ('', '-wal') if os.path.exists(self.path + s))
