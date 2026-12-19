#!/usr/bin/env python3
"""loCAM (Local + Camera): Tapo ve benzeri RTSP kameralarini goruntuyu islemeden diske kaydeder ve web paneli sunar.
Yalniz Python 3.9 standart kutuphanesi + statik ffmpeg. Ayrintilar: README.md"""
import ctypes, gzip, hashlib, hmac, http.server, ipaddress, itertools, json, os, queue, re, secrets, shutil, signal, socket
import struct, subprocess, sys, threading, time, unicodedata, zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, quote, urlparse

import onvif
from depo import Bozuk, Depo, HAREKET

os.environ['TZ'] = '<+03>-3'          # Turkiye; cihazin kendi saat dilimi yanlis olabilir
time.tzset()
ROOT = os.environ.get('KP_ROOT', '/mnt/HD/HD_a2')
BASE = os.environ.get('KP_BASE', ROOT + '/.kamera')
REC = ROOT + '/Kameralar'
SAVED = '_Saklananlar'
WORK = BASE + '/calisma'
CONF = BASE + '/ayar.json'
PORT = int(os.environ.get('KP_PORT', '8090'))
MDNS_NAME = 'kamera.local'
FFMPEG, FFPROBE = BASE + '/bin/ffmpeg', BASE + '/bin/ffprobe'
HERE = os.path.dirname(os.path.abspath(__file__))
SEGMENT = 600
SEGMENT_HAREKET = 120    # harekete bagli kayitta parcalar kisa: olaysiz parca saklanmaz
THUMBS = BASE + '/onizleme'
GB = 1000 ** 3
WHITELIST = 'file,rtsp,rtp,tcp,udp'
# 2026-12-18_14-30_Giris-Kapi.mp4  (saniye ve sira yalniz cakisma olursa eklenir)
NAME_RE = re.compile(r'^(\d{4}-\d\d-\d\d)_(\d\d)-(\d\d)(?:-(\d\d))?_([A-Za-z0-9-]+)(?:_\d+)?\.(mp4|ts)$')
DAY_RE = re.compile(r'^\d{4}-\d\d-\d\d$')
PART_RE = re.compile(r'^[^\W_][\w .-]{0,39}$')


def log(*a):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *a, flush=True)


class Hata(Exception):
    pass


# ---------------------------------------------------------------- ayarlar
lock = threading.RLock()
conf = {'kameralar': [], 'limit_gb': 3000, 'min_bos_gb': 150, 'hedef_gun': 30, 'olay_dinle': True, 'onizleme': True}
db = None


def load_conf():
    if os.path.exists(CONF):
        with open(CONF) as f:
            conf.update(json.load(f))


def save_conf():
    with lock:
        tmp = CONF + '.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(conf, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONF)


def hash_pw(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1).hex()


def set_pw(pw):
    if not isinstance(pw, str) or len(pw) < 8:
        raise Hata('Şifre en az 8 karakter olmalı.')
    salt = secrets.token_hex(16)
    conf['parola'] = {'salt': salt, 'hash': hash_pw(pw, salt)}


def check_pw(pw):
    p = conf.get('parola')
    return bool(p) and isinstance(pw, str) and hmac.compare_digest(hash_pw(pw, p['salt']), p['hash'])


def slug(s):
    s = s.replace('ı', 'i').replace('İ', 'I')
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    return re.sub(r'[^A-Za-z0-9]+', '-', s).strip('-')[:40]


def clean_folder(s):
    parts = [x.strip() for x in unicodedata.normalize('NFC', str(s)).split('/') if x.strip()]
    if not 1 <= len(parts) <= 3:
        raise Hata('Klasör adı yaz (en fazla 3 seviye, örnek: Giriş/Kapı).')
    for x in parts:
        if not PART_RE.match(x) or x.endswith('.') or DAY_RE.match(x):
            raise Hata('Klasör adında yalnızca harf, rakam, boşluk ve tire kullan: ' + x)
    return '/'.join(parts)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('192.0.2.1', 9))          # paket gitmez; yalniz hangi arayuzun kullanildigi ogrenilir
        return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        s.close()


def clean_ip(s):
    try:
        ip = ipaddress.IPv4Address(str(s).strip())
    except ValueError:
        raise Hata('IP adresi geçersiz. Örnek: 192.168.1.50')
    if ip not in ipaddress.ip_network(lan_ip() + '/24', strict=False):
        raise Hata('Kamera, bu diskle aynı ağda olmalı.')
    return str(ip)


# ---------------------------------------------------------------- kamera baglantisi
def arp():
    out = {}
    try:
        with open('/proc/net/arp') as f:
            for l in f.readlines()[1:]:
                c = l.split()
                if c[3] != '00:00:00:00:00:00':
                    out[c[0]] = c[3].lower()
    except OSError:
        pass
    return out


def port_open(ip, port, t=1.0):
    try:
        socket.create_connection((ip, port), t).close()
        return True
    except OSError:
        return False


def discover():
    net = lan_ip().rsplit('.', 1)[0]

    def one(i):
        ip = '%s.%d' % (net, i)
        rtsp = port_open(ip, 554, 0.7)
        if rtsp or port_open(ip, 8800, 0.7):
            return {'ip': ip, 'hesap': rtsp}
    with ThreadPoolExecutor(64) as ex:
        found = [x for x in ex.map(one, range(1, 255)) if x]
    macs = arp()
    for x in found:
        x['mac'] = macs.get(x['ip'], '')
    return found


def scan_network():
    """Panel icin: bulunan kameralar, model adlariyla."""
    found = discover()
    names = onvif.models([x['ip'] for x in found], 2.5) if found else {}
    for x in found:
        c = next((c for c in conf['kameralar'] if c['ip'] == x['ip']), None)
        x['ekli'] = c['ad'] if c else None
        x['model'] = (cam_info(c['id']).get('model') if c else None) or names.get(x['ip'])
    return found


def cam_info(i):
    try:
        return json.loads(db.get('kamera:' + i) or '{}')
    except ValueError:
        return {}


def learn(cam):
    """Model ve goruntu ayarini kameradan oku, sakla."""
    v = onvif.info(cam)
    v['t'] = time.time()
    v['hiz_sabit'] = cam_info(cam['id']).get('hiz_sabit', False)
    db.put('kamera:' + cam['id'], json.dumps(v, ensure_ascii=False))
    return v


def write_input(cam, stream, path):
    """Adres ve sifre dosyadan okunur; boylece surec listesinde ve sistem gunluklerinde gorunmez."""
    url = 'rtsp://%s:%s@%s:554/stream%d' % (quote(cam['kullanici'], safe=''), quote(cam['parola'], safe=''),
                                            cam['ip'], stream)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write("ffconcat version 1.0\nfile '%s'\noption rtsp_transport tcp\noption timeout 15000000\n"
                "option use_wallclock_as_timestamps 1\n" % url)


def scrub(s, cam):
    for x in (quote(cam['parola'], safe=''), cam['parola']):
        if x:
            s = s.replace(x, '***')
    return s


def explain(err):
    if '401' in err or 'nauthorized' in err:
        return 'Kamera kullanıcı adını veya şifreyi kabul etmedi.'
    if 'No route' in err or 'timed out' in err or 'refused' in err or 'unreachable' in err:
        return 'Kameraya ulaşılamıyor.'
    return 'Kameradan görüntü alınamadı.'


snap_slots = threading.Semaphore(3)
snap_locks = {}
snaps = {}


def snapshot(cam, fresh=False):
    key = cam['id']
    with snap_locks.setdefault(key, threading.Lock()), snap_slots:
        old = snaps.get(key)
        if old and not fresh and time.time() - old[0] < 20:
            return old[1]
        path = '%s/anlik-%s.ffconcat' % (WORK, secrets.token_hex(4))
        try:
            write_input(cam, 2, path)
            r = subprocess.run([FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
                                '-protocol_whitelist', WHITELIST, '-i', path, '-map', '0:v:0', '-frames:v', '1',
                                '-q:v', '5', '-f', 'mjpeg', '-'], capture_output=True, timeout=25)
        except subprocess.TimeoutExpired:
            raise Hata('Kamera zamanında yanıt vermedi.')
        finally:
            if os.path.exists(path):
                os.unlink(path)
        # H.264 cozucu, Tapo'nun ek verisi icin zararsiz uyarilar yazabilir; sonuca goruntu var mi diye bakilir.
        if not r.stdout.startswith(b'\xff\xd8'):
            raise Hata(explain(r.stderr.decode(errors='replace')))
        snaps[key] = (time.time(), r.stdout)
        if key != 'test':
            write_small(last_path(key), r.stdout)
        return r.stdout


def last_path(i):
    return '%s/_son/%s.jpg' % (THUMBS, i)


def write_small(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = '%s.%s' % (path, secrets.token_hex(3))
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, path)


def last_picture(cam):
    """Kamerayi beklemeden gosterilecek son goruntu: onceki anlik goruntu, yoksa son kaydin kucuk resmi."""
    paths = [last_path(cam['id'])]
    k = db.one('SELECT yol FROM kayit WHERE ad=? AND kucuk=1 ORDER BY bas DESC LIMIT 1', (slug(cam['ad']),))
    if k:
        paths.append(thumb_path(k))
    best = max((p for p in paths if os.path.exists(p)), key=os.path.getmtime, default=None)
    if not best:
        return None, 0
    with open(best, 'rb') as f:
        return f.read(), os.path.getmtime(best)


# ---------------------------------------------------------------- kucuk resimler
def thumb_path(rel):
    return os.path.join(THUMBS, rel + '.jpg')


def make_thumb(rel):
    if not conf.get('onizleme', True):
        return
    try:
        r = subprocess.run([FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-skip_frame', 'nokey', '-i', os.path.join(REC, rel),
                            '-map', '0:v:0', '-frames:v', '1', '-vf', 'scale=320:-2:flags=fast_bilinear', '-q:v', '6', '-f', 'mjpeg', '-'],
                           capture_output=True, timeout=60)
        ok = r.stdout.startswith(b'\xff\xd8')
        if ok:
            write_small(thumb_path(rel), r.stdout)
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    db.x('UPDATE kayit SET kucuk=? WHERE yol=?', (1 if ok else 2, rel))


def thumb_worker():
    """Resmi olmayan eski kayitlari, cihazi yormadan teker teker tamamla."""
    while True:
        try:
            k = conf.get('onizleme', True) and db.one('SELECT yol FROM kayit WHERE kucuk=0 ORDER BY bas DESC LIMIT 1')
            if k and os.path.exists(thumb_path(k)):
                db.x('UPDATE kayit SET kucuk=1 WHERE yol=?', (k,))
                continue
            if k:
                make_thumb(k)
        except Exception as e:
            log('kucuk resim hatasi:', repr(e))
            k = None
        time.sleep(3 if k else 20)


# ---------------------------------------------------------------- canli izleme
class Live(threading.Thread):
    """Kameranin akisini goruntuyu islemeden parcali MP4'e paketler; ayni akisi butun izleyicilere dagitir."""
    def __init__(self, cam, quality):
        super().__init__(daemon=True)
        self.cam, self.quality = dict(cam), quality
        self.key = (cam['id'], quality)
        self.viewers, self.init, self.p = {}, None, None       # viewers: (kuyruk, sira) -> anahtar kare bekliyor mu

    def emit(self, kind, data, is_key=False):
        with live_lock:
            for (q, idx), waiting in list(self.viewers.items()):
                if kind == 1:
                    if waiting and not is_key:
                        continue
                    if q.qsize() > 250:                         # yavas baglanti: sonraki anahtar kareye atla
                        self.viewers[(q, idx)] = True
                        continue
                    self.viewers[(q, idx)] = False
                elif kind == 0:
                    self.viewers[(q, idx)] = True
                q.put((idx, kind, data))

    @staticmethod
    def starts_with_key(mdat):
        i = 8
        while i + 5 <= len(mdat):
            t = mdat[i + 4] & 31
            if t in (1, 5):
                return t == 5
            i += 4 + int.from_bytes(mdat[i:i + 4], 'big')
        return False

    def pump(self, f):
        head = moof = b''
        while True:
            h = f.read(8)
            if len(h) < 8:
                return
            size, kind = int.from_bytes(h[:4], 'big'), h[4:]
            if not 8 <= size <= 20000000:
                return
            box = h + f.read(size - 8)
            if kind == b'ftyp':
                head = box
            elif kind == b'moov':
                self.init = head + box
                self.emit(0, self.init)
            elif kind == b'moof':
                moof = box
            elif kind == b'mdat':
                self.emit(1, moof + box, self.starts_with_key(box))

    def run(self):
        path = '%s/canli-%s.ffconcat' % (WORK, secrets.token_hex(4))
        while True:
            err = ''
            try:
                write_input(self.cam, self.quality, path)
                self.p = subprocess.Popen([FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'error', '-f', 'concat', '-safe', '0',
                                           '-protocol_whitelist', WHITELIST, '-i', path, '-map', '0:v:0', '-c', 'copy', '-f', 'mp4',
                                           '-movflags', 'empty_moov+default_base_moof+frag_keyframe', '-frag_duration', '400000',
                                           '-flush_packets', '1', 'pipe:1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                          preexec_fn=die_with_parent)
                tail = deque(maxlen=8)
                t = threading.Thread(target=lambda: [tail.append(l) for l in self.p.stderr], daemon=True)
                t.start()
                self.pump(self.p.stdout)
                self.p.kill()
                self.p.wait()
                t.join(2)
                err = b''.join(tail).decode(errors='replace')
            except OSError as e:
                err = repr(e)
            finally:
                if os.path.exists(path):
                    os.unlink(path)
            self.init = None
            with live_lock:
                if not self.viewers:
                    lives.pop(self.key, None)
                    return
            self.emit(2, explain(err).encode())
            time.sleep(30 if '401' in err else 4)


live_lock = threading.RLock()
lives = {}


def watch(cam, quality, q, idx):
    with live_lock:
        l = lives.get((cam['id'], quality))
        if not l:
            l = lives[(cam['id'], quality)] = Live(cam, quality)
            l.start()
        l.viewers[(q, idx)] = True
        if l.init:
            q.put((idx, 0, l.init))
    return l


def unwatch(l, q, idx):
    with live_lock:
        l.viewers.pop((q, idx), None)
        if not l.viewers:
            lives.pop(l.key, None)
            if l.p and l.p.poll() is None:
                l.p.kill()


# ---------------------------------------------------------------- kayit dizini
def parse_rec(rel, st):
    parts = rel.split('/')
    if len(parts) < 3 or parts[0] == SAVED or not DAY_RE.match(parts[-2]):
        return None
    m = NAME_RE.match(parts[-1])
    if not m or m[1] != parts[-2]:
        return None
    try:
        start = time.mktime(time.strptime('%s %s:%s:%s' % (m[1], m[2], m[3], m[4] or '00'), '%Y-%m-%d %H:%M:%S'))
    except ValueError:
        return None
    return {'bas': start, 'bit': min(max(st.st_mtime, start + 1), start + SEGMENT * 2), 'boyut': st.st_size,
            'ad': m[5], 'klasor': '/'.join(parts[:-2])}


def scan():
    new = {}
    for d, dirs, files in os.walk(REC):
        if d == REC and SAVED in dirs:
            dirs.remove(SAVED)
        for f in files:
            p = os.path.join(d, f)
            try:
                r = parse_rec(os.path.relpath(p, REC), os.lstat(p))
            except OSError:
                continue
            if r:
                new[os.path.relpath(p, REC)] = r
    return db.sync(new, lambda k: os.path.exists(os.path.join(REC, k)))


def saved_files():
    out = {}
    try:
        for e in os.scandir(REC + '/' + SAVED):
            if e.is_file(follow_symlinks=False):
                out[e.name] = e.stat()
    except OSError:
        pass
    return out


def used_bytes():
    return (db.one('SELECT sum(boyut) FROM kayit') or 0) + sum(s.st_size for s in saved_files().values() if s.st_nlink == 1)


def delete_rec(rel):
    db.remove(rel)
    for p in (os.path.join(REC, rel), thumb_path(rel)):
        try:
            os.unlink(p)
            os.rmdir(os.path.dirname(p))      # gun klasoru bossa kaldir
        except OSError:
            pass


def note_deleted(n, why):
    """Otomatik silmeyi gunde tek satirda topla."""
    day = time.mktime(time.strptime(time.strftime('%Y-%m-%d'), '%Y-%m-%d'))
    old = db.q("SELECT id,detay FROM olay WHERE tur='silindi' AND bas>=? AND ad=?", (day, why))
    if old:
        db.x('UPDATE olay SET detay=?, bit=? WHERE id=?', (str(int(old[0]['detay']) + n), time.time(), old[0]['id']))
    else:
        db.event(why, 'silindi', str(n), bit=time.time())


def cleanup():
    now, n = time.time(), 0
    for c in conf['kameralar']:
        if c.get('gun'):
            for r in db.q('SELECT yol FROM kayit WHERE ad=? AND bas<?', (slug(c['ad']), now - c['gun'] * 86400)):
                delete_rec(r['yol'])
                n += 1
    if n:
        log('suresi dolan kayit silindi:', n)
        note_deleted(n, 'Süresi doldu')
    used, free, n = used_bytes(), shutil.disk_usage(REC).free, 0
    while used > conf['limit_gb'] * GB or free < conf['min_bos_gb'] * GB:
        rows = db.q('SELECT yol,boyut FROM kayit ORDER BY bas LIMIT 50')
        if not rows:
            break
        for r in rows:
            if used <= conf['limit_gb'] * GB and free >= conf['min_bos_gb'] * GB:
                break
            delete_rec(r['yol'])
            used -= r['boyut']
            free += r['boyut']
            n += 1
    if n:
        log('yer acmak icin silindi:', n)
        note_deleted(n, 'Yer açıldı')
    first = db.one('SELECT min(bas) FROM kayit') or now
    db.x("DELETE FROM olay WHERE bas<? AND tur IN (%s)" % ','.join('?' * len(HAREKET)), (min(first, now - 30 * 86400),) + HAREKET)
    db.x('DELETE FROM olay WHERE bas<?', (now - 400 * 86400,))


def housekeeping():
    n = 0
    while True:
        try:
            if n % 72 == 0:
                scan()
            cleanup()
            b = db.backup_list()
            if not b or time.time() - b[0]['t'] > 86400:
                db.backup()
        except Exception as e:
            log('temizlik hatasi:', repr(e))
        n += 1
        time.sleep(300)


# ---------------------------------------------------------------- parcalari mp4 yap
jobs = queue.PriorityQueue()         # (islenecegi an, sira, dosya, bilgi)
job_no = itertools.count()


def finalize(ts, meta):
    st = os.stat(ts)
    if st.st_size < 30000:
        os.unlink(ts)
        return
    start = time.strptime(os.path.basename(ts)[:-3], '%Y-%m-%d_%H-%M-%S')
    if meta['mod'] == 'hareket' and not worth_keeping(meta['id'], meta['slug'], time.mktime(start), st.st_mtime):
        os.unlink(ts)
        return
    day = time.strftime('%Y-%m-%d', start)
    old = os.umask(0o022)
    try:
        folder = os.path.join(REC, meta['klasor'], day)
        os.makedirs(folder, exist_ok=True)
        tmp = ts[:-3] + '.mp4.tmp'
        r = subprocess.run([FFMPEG, '-nostdin', '-y', '-hide_banner', '-loglevel', 'error', '-i', ts, '-map', '0',
                            '-c', 'copy', '-movflags', '+faststart', '-f', 'mp4', tmp],
                           capture_output=True, timeout=900)
        ok = r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > st.st_size * 0.5
        ext, src = ('mp4', tmp) if ok else ('ts', ts)
        if not ok:
            log('mp4 yapilamadi, ham dosya saklaniyor:', r.stderr.decode(errors='replace')[-300:])
        names = [time.strftime(f, start) + '_' + meta['slug'] for f in ('%Y-%m-%d_%H-%M', '%Y-%m-%d_%H-%M-%S')]
        names += ['%s_%d' % (names[1], i) for i in range(2, 50)]
        for n in names:
            dst = os.path.join(folder, n + '.' + ext)
            if not os.path.exists(dst):
                break
        os.chmod(src, 0o644)
        os.utime(src, (st.st_mtime, st.st_mtime))
        os.rename(src, dst)
        for x in (ts, tmp):
            if os.path.exists(x):
                os.unlink(x)
        rel = os.path.relpath(dst, REC)
        rec = parse_rec(rel, os.stat(dst))
        if rec:
            db.add(rel, rec)
            make_thumb(rel)
    finally:
        os.umask(old)


def finalizer():
    while True:
        due, n, ts, meta = jobs.get()
        wait = due - time.time()
        if wait > 0:
            jobs.put((due, n, ts, meta))
            time.sleep(min(wait, 1))
            continue
        try:
            if os.path.exists(ts):
                if undecided(meta, os.path.getmtime(ts)):
                    jobs.put((time.time() + 10, n, ts, meta))
                    continue
                finalize(ts, meta)
        except Exception as e:
            log('parca isleme hatasi:', ts, repr(e))


# ---------------------------------------------------------------- kamera olaylari
class Watcher(threading.Thread):
    """Kameranin kendi hareket ve insan algilamasini dinler, olay gecmisine yazar."""
    JOIN = 15            # bu kadar saniye icinde tekrarlayan olay tek olay sayilir
    PATIENCE = 150       # bu kadar saniye hic yanit gelmezse baglanti kopmus sayilir; arada olaylar kamerada birikir
    RENEW = 480

    def __init__(self, cam):
        super().__init__(daemon=True)
        self.cam = dict(cam)
        self.stop_ev = threading.Event()
        self.open, self.ended = {}, {}
        self.blind = deque([[0, None]], maxlen=200)       # olay bilgisinin gelmedigi araliklar; ilk baglantiya kadar kor
        self.hata, self.ok = '', 0

    def ad(self):
        return slug(self.cam['ad'])

    def see(self, tur, on, now=None):
        now = now or time.time()
        if on and tur not in self.open:
            i, t = self.ended.get(tur, (None, 0))
            if i and now - t < self.JOIN:
                db.x('UPDATE olay SET bit=NULL WHERE id=?', (i,))
            else:
                i = db.event(self.ad(), tur, bas=now)
            self.open[tur] = i
        elif not on and tur in self.open:
            i = self.open.pop(tur)
            now = max(now, db.one('SELECT bas FROM olay WHERE id=?', (i,)) or 0)
            db.event_end(i, now)
            self.ended[tur] = (i, now)
            db.remark(self.ad(), now - 700, time.time())

    def lost(self, since):
        """Olay bilgisi `since` anindan beri gelmiyor."""
        for t in list(self.open):
            self.see(t, False)
        if self.blind[-1][1] is not None:
            self.blind.append([since, None])
            log(self.cam['ad'], 'olay baglantisi koptu:', self.hata)

    def covered(self, a, b):
        return not any(x < b and (y is None or y > a) for x, y in list(self.blind))

    def listen(self):
        """Tek abonelik boyunca dinle. Tapo C220 isteklerin cogunu hemen kapatiyor ama abonelik gecerli kaliyor:
        ayni abonelikle yeniden sorulur, ancak PATIENCE boyunca hic yanit gelmezse kopmus sayilir."""
        sub = onvif.subscribe(self.cam)
        try:
            born = self.ok = time.time()
            while not self.stop_ev.is_set():
                if time.time() - born > self.RENEW:          # kamera aboneligi 10 dakikada dusurur; once yenisini ac
                    old, sub, born = sub, onvif.subscribe(self.cam), time.time()
                    onvif.unsubscribe(self.cam, old)
                try:
                    seen = onvif.pull(self.cam, sub)
                except onvif.OnvifHata as e:
                    if str(e).startswith('401') or time.time() - self.ok > self.PATIENCE:
                        raise
                    self.stop_ev.wait(2)
                    continue
                self.ok = time.time()
                for tur, on, t in seen:
                    self.see(tur, on, t)
                if self.blind[-1][1] is None:
                    self.blind[-1][1] = self.ok
                    log(self.cam['ad'], 'olaylar dinleniyor')
                self.hata = ''
        finally:
            onvif.unsubscribe(self.cam, sub)

    def run(self):
        fails = 0
        while not self.stop_ev.is_set():
            self.ok = t0 = time.time()
            try:
                self.listen()
            except onvif.OnvifHata as e:
                self.hata = str(e)
            except Exception as e:
                self.hata = 'Olay bilgisi okunamadı.'
                log(self.cam['ad'], 'olay hatasi:', repr(e))
            if self.stop_ev.is_set():
                break
            self.lost(self.ok)
            fails = 1 if time.time() - t0 > 300 else fails + 1
            self.stop_ev.wait(300 if self.hata.startswith('401') else min(120, 2 ** min(fails, 7)))
        for t in list(self.open):
            self.see(t, False)


watchers = {}


def worth_keeping(cam_id, ad, a, b):
    """Harekete bagli kayitta parca, cevresinde olay varsa saklanir. Olay bilgisi alinamadiysa kayit atilmaz."""
    w = watchers.get(cam_id)
    if not w or not w.covered(a - 20, b + 10):
        return True
    return bool(db.marks(ad, a - 20, b + 10)[0])


def undecided(meta, end):
    """Kamera parcanin bitisinden beri yanit vermediyse olay gec gelebilir: karari ertele."""
    w = watchers.get(meta['id'])
    return meta['mod'] == 'hareket' and bool(w) and w.ok < end + 10 and time.time() < end + Watcher.PATIENCE + 60


# ---------------------------------------------------------------- kaydedici
def die_with_parent():
    if sys.platform == 'linux':
        ctypes.CDLL(None).prctl(1, signal.SIGKILL)


def clock_ok():
    return time.time() > 1797500000      # 2026-12-17; cihaz fissiz kalinca 2013'ten baslayabiliyor


def clock_from_camera(ip):
    try:
        s = socket.create_connection((ip, 554), 5)
        s.settimeout(5)
        s.sendall(('OPTIONS rtsp://%s:554/stream1 RTSP/1.0\r\nCSeq: 1\r\n\r\n' % ip).encode())
        m = re.search(r'Date: ([^\r\n]+)', s.recv(1000).decode(errors='replace'))
        s.close()
        t = parsedate_to_datetime(m[1].replace('Fri, Dec', 'Dec')).timestamp()
    except Exception:
        try:
            t = datetime.strptime(m[1].split(', ', 1)[1], '%b %d %Y %H:%M:%S GMT').timestamp() + 3 * 3600
        except Exception:
            return
    if t > 1797500000:
        time.clock_settime(time.CLOCK_REALTIME, t)
        log('saat kameradan ayarlandi')


class Recorder(threading.Thread):
    def __init__(self, cam):
        super().__init__(daemon=True)
        self.cam = dict(cam)
        self.stop_ev = threading.Event()
        self.durum, self.mesaj, self.son = 'basliyor', '', 0
        self.dir = WORK + '/' + cam['id']
        self.seen = set()
        self.kick = threading.Event()         # goruntu ayari degisti: yeni akisla yeniden basla
        self.kopuk = None

    def meta(self):
        return {'id': self.cam['id'], 'klasor': self.cam['klasor'], 'slug': slug(self.cam['ad']), 'mod': self.cam.get('mod', 'surekli')}

    def parts(self):
        return sorted(f for f in os.listdir(self.dir) if f.endswith('.ts'))

    def collect(self, all_parts=False):
        fs = self.parts()
        for f in fs if all_parts else fs[:-1]:
            if f not in self.seen:
                self.seen.add(f)
                m = self.meta()
                jobs.put((time.time() + (20 if m['mod'] == 'hareket' else 0), next(job_no), os.path.join(self.dir, f), m))
        self.seen &= set(fs)

    def follow_ip(self):
        """Kamera yeni IP aldiysa MAC adresinden bul."""
        mac = self.cam.get('mac')
        if not mac:
            return
        for x in discover():
            if x['mac'] == mac and x['ip'] != self.cam['ip']:
                log(self.cam['ad'], 'yeni IP:', x['ip'])
                self.cam['ip'] = x['ip']
                with lock:
                    for c in conf['kameralar']:
                        if c['id'] == self.cam['id']:
                            c['ip'] = x['ip']
                    save_conf()
                return

    def run(self):
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.collect(True)                 # onceki calismadan kalan parcalar
        waited = 0
        while not clock_ok() and not self.stop_ev.wait(5):
            self.durum, self.mesaj = 'bekliyor', 'Diskin saati ayarlanıyor.'
            waited += 5
            if waited >= 120:
                clock_from_camera(self.cam['ip'])
        fails = 0
        while not self.stop_ev.is_set():
            t0 = time.time()
            try:
                err = self.record()
            except Exception as e:
                err = repr(e)
                log(self.cam['ad'], 'kayit hatasi:', err)
            self.collect(True)
            if self.stop_ev.is_set():
                break
            if self.kick.is_set():
                self.kick.clear()
                continue
            fails = 0 if time.time() - t0 > 120 else fails + 1
            self.durum, self.mesaj = 'koptu', explain(err)
            if not self.kopuk:
                self.kopuk = db.event(slug(self.cam['ad']), 'koptu', self.mesaj)
            log(self.cam['ad'], 'koptu:', err[-300:])
            if '401' in err:
                wait = 300                 # yanlis sifreyle kamerayi kilitleme
            else:
                wait = min(60, 3 * 2 ** min(fails, 5))
                if fails and fails % 5 == 0:
                    try:
                        self.follow_ip()
                    except Exception as e:
                        log('IP arama hatasi:', repr(e))
            self.stop_ev.wait(wait)
        self.durum = 'durdu'
        if self.kopuk:
            db.event_end(self.kopuk)

    def record(self):
        src = self.dir + '/giris.ffconcat'
        write_input(self.cam, self.cam.get('kalite', 1), src)
        audio = ['-map', '0:a:0?', '-c:a', 'aac', '-aac_coder', 'fast', '-b:a', '32k'] if self.cam.get('ses') else []
        cmd = [FFMPEG, '-nostdin', '-hide_banner', '-loglevel', 'warning', '-f', 'concat', '-safe', '0',
               '-protocol_whitelist', WHITELIST, '-i', src, '-map', '0:v:0', '-c:v', 'copy'] + audio + [
               '-f', 'segment', '-segment_time', str(SEGMENT_HAREKET if self.cam.get('mod') == 'hareket' else SEGMENT), '-segment_atclocktime', '1', '-reset_timestamps', '1',
               '-strftime', '1', '-segment_format', 'mpegts', self.dir + '/%Y-%m-%d_%H-%M-%S.ts']
        tail = deque(maxlen=15)
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, preexec_fn=die_with_parent)

        def read_err():
            for l in p.stderr:
                l = scrub(l.decode(errors='replace').strip(), self.cam)
                if 'onotonic' not in l:
                    tail.append(l)
        t = threading.Thread(target=read_err, daemon=True)
        t.start()
        last, changed = None, time.time()
        try:
            while p.poll() is None and not self.kick.is_set() and not self.stop_ev.wait(3):
                fs = self.parts()
                cur = (fs[-1], os.path.getsize(os.path.join(self.dir, fs[-1]))) if fs else None
                if cur and cur != last:
                    last, changed = cur, time.time()
                    if cur[1] > 0:
                        self.durum, self.mesaj, self.son = 'kaydediyor', '', time.time()
                        if self.kopuk:
                            db.event_end(self.kopuk)
                            self.kopuk = None
                elif time.time() - changed > 45:
                    tail.append('timed out: veri gelmiyor')
                    break
                self.collect()
        finally:
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            t.join(2)
        return '\n'.join(tail)


recorders = {}


STREAM_KEYS = ('ip', 'kullanici', 'parola', 'kalite', 'ses', 'mod')      # degisirse kayit yeniden baslar


def sync_recorders():
    """Ad, klasor ve saklama suresi gibi degisiklikler kaydi kesmeden uygulanir."""
    with lock:
        want = {c['id']: dict(c) for c in conf['kameralar'] if c.get('aktif')}
        for group, keys in ((recorders, STREAM_KEYS), (watchers, STREAM_KEYS[:3])):
            old = []
            run = want if group is recorders or conf.get('olay_dinle', True) else {}
            for i, t in list(group.items()):
                if i in run and all(t.cam.get(k) == want[i].get(k) for k in keys):
                    t.cam = want[i]
                else:
                    old.append(group.pop(i))
                    old[-1].stop_ev.set()
            if group is recorders:
                for t in old:
                    t.join(20)
            for i, c in run.items():
                if i not in group:
                    group[i] = (Recorder if group is recorders else Watcher)(c)
                    group[i].start()


def quiet_learn(cam):
    try:
        learn(cam)
    except Exception as e:
        log(cam['ad'], 'ozellikleri okunamadi:', e)


def info_worker():
    """Model ve goruntu ayarlarini acilista ve 6 saatte bir tazele."""
    while True:
        for c in list(conf['kameralar']):
            if time.time() - cam_info(c['id']).get('t', 0) > 6 * 3600:
                quiet_learn(c)
        time.sleep(600)


# ---------------------------------------------------------------- kamera.local yayini
def mdns():
    labels = MDNS_NAME.split('.')
    qname = b''.join(bytes([len(x)]) + x.encode() for x in labels) + b'\0'
    while True:
        ip = lan_ip()
        if ip.startswith('127.'):
            time.sleep(15)
            continue
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
            s.bind(('', 5353))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton('224.0.0.251') + socket.inet_aton(ip))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
            s.settimeout(60)
            a = qname + struct.pack('>HHIH', 1, 0x8001, 120, 4) + socket.inet_aton(ip)
            # NSEC: yalniz A kaydi var (IPv6 sorgusu beklemesin)
            nsec = qname + struct.pack('>HHIH', 47, 0x8001, 120, len(qname) + 3) + qname + b'\x00\x01\x40'
            body = a + nsec
            reply = struct.pack('>HHHHHH', 0, 0x8400, 0, 1, 0, 1) + body
            s.sendto(reply, ('224.0.0.251', 5353))
            while True:
                try:
                    data, src = s.recvfrom(9000)
                except socket.timeout:
                    if lan_ip() != ip:
                        break
                    continue
                if len(data) < 12 or data[2] & 0x80 or qname not in data.lower():
                    continue
                if src[1] == 5353:
                    s.sendto(reply, ('224.0.0.251', 5353))
                else:                       # tek seferlik sorgu: soruyu geri yazarak dogrudan yanitla
                    q = qname + struct.pack('>HH', 1, 1)
                    s.sendto(data[:2] + struct.pack('>HHHHH', 0x8400, 1, 1, 0, 0) + q + a.replace(b'\x80\x01', b'\x00\x01', 1), src)
            s.close()
        except OSError as e:
            log('kamera.local yayini hatasi:', e)
            time.sleep(30)


# ---------------------------------------------------------------- sistem yuku
load = {'islemci': None, 'bellek': None}


def meter():
    old = None
    while True:
        try:
            with open('/proc/stat') as f:
                v = [int(x) for x in f.readline().split()[1:9]]
            cur = (sum(v), v[3] + v[4])                      # toplam, bosta (disk beklemesi dahil)
            if old and cur[0] > old[0]:
                load['islemci'] = round(100 * (1 - (cur[1] - old[1]) / (cur[0] - old[0])))
            old = cur
            with open('/proc/meminfo') as f:
                m = {l.split(':')[0]: int(l.split()[1]) for l in f}
            load['bellek'] = round(100 * (1 - m['MemAvailable'] / m['MemTotal']))
        except (OSError, KeyError, ValueError):
            return
        time.sleep(5)


# ---------------------------------------------------------------- web
sessions = {}            # cerez ozeti -> bitis; panel yeniden baslayinca oturumlar kapanmasin diye diske de yazilir
SESS = BASE + '/oturum.json'


def tok(t):
    return hashlib.sha256(t.encode()).hexdigest()


def save_sessions():
    with lock:
        fd = os.open(SESS + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(sessions, f)
        os.replace(SESS + '.tmp', SESS)


fail_times = deque()
picks = {}               # ZIP icin secilen kayitlar: kimlik -> (bitis, yollar)


def find_cam(i):
    for c in conf['kameralar']:
        if c['id'] == i:
            return c
    raise Hata('Kamera bulunamadı.')


def cam_from(d):
    """Formdan gelen bilgiyi dogrula; sifre bos ise kayitli sifreyi kullan."""
    old = find_cam(d['id']) if d.get('id') else None
    if old:
        d = dict(old, parola='', **{k: v for k, v in d.items() if v is not None and k != 'parola'}, **({'parola': d['parola']} if d.get('parola') else {}))
    ad = ' '.join(str(d.get('ad', '')).split())[:40]
    if not slug(ad):
        raise Hata('Kameraya bir ad ver.')
    for c in conf['kameralar']:
        if slug(c['ad']).lower() == slug(ad).lower() and c is not old:
            raise Hata('Bu adda bir kamera zaten var.')
    user, pw = str(d.get('kullanici', '')).strip(), str(d.get('parola', ''))
    if old and not pw:
        pw = old['parola']
    if not user or not pw:
        raise Hata('Kamera Hesabı kullanıcı adı ve şifresini yaz.')
    if any(ord(ch) < 32 for ch in user + pw):
        raise Hata('Kullanıcı adı veya şifrede geçersiz karakter var.')
    try:
        gun = max(0, min(3650, int(d.get('gun') or 0)))
    except (TypeError, ValueError):
        raise Hata('Saklama süresi sayı olmalı.')
    ip = clean_ip(d.get('ip'))
    return {'id': old['id'] if old else secrets.token_hex(4), 'ad': ad, 'ip': ip, 'mac': arp().get(ip) or (old or {}).get('mac', ''),
            'kullanici': user, 'parola': pw, 'klasor': clean_folder(d.get('klasor') or ad), 'ses': bool(d.get('ses')),
            'kalite': 2 if str(d.get('kalite')) == '2' else 1, 'gun': gun, 'aktif': bool(d.get('aktif', True)),
            'mod': 'hareket' if d.get('mod') == 'hareket' else 'surekli'}


page_cache = {}


def page():
    m = os.stat(HERE + '/panel.html').st_mtime_ns
    if page_cache.get('m') != m:
        with open(HERE + '/panel.html', 'rb') as f:
            b = f.read()
        page_cache.update(m=m, v=(b, gzip.compress(b, 9), '"%s"' % hashlib.md5(b).hexdigest()))
    return page_cache['v']


def safe_rel(rel):
    rel = unicodedata.normalize('NFC', str(rel))
    if db.has(rel):
        return rel
    p = rel.split('/')
    if len(p) == 2 and p[0] == SAVED and p[1] in saved_files():
        return rel
    raise Hata('Kayıt bulunamadı.')


def parse_t(s):
    try:
        return time.mktime(time.strptime(s, '%Y-%m-%dT%H:%M'))
    except (ValueError, TypeError):
        raise Hata('Tarih veya saat geçersiz.')


def where(q):
    """Aralikla kesisen kayitlarin SQL kosulu. tur=hareket|insan yalniz isaretliler, saat=N yalniz o saatte baslayanlar."""
    a, b = parse_t(q.get('bas')), parse_t(q.get('bit'))
    if b <= a:
        raise Hata('Bitiş, başlangıçtan sonra olmalı.')
    w, v = 'bas<? AND bit>? AND bas>?', [b, a, a - SEGMENT * 2]
    if q.get('kamera'):
        w, v = w + ' AND ad=?', v + [q['kamera']]
    if q.get('tur') in ('hareket', 'insan'):
        w += ' AND %s=1' % q['tur']
    if q.get('saat'):
        try:
            h = int(q['saat']) * 3600
        except ValueError:
            raise Hata('Saat geçersiz.')
        w, v = w + ' AND bas>=? AND bas<?', v + [h, h + 3600]
    return w, v


def query(q):
    w, v = where(q)
    return [(r.pop('yol'), r) for r in db.q('SELECT yol,bas,bit,boyut,ad,klasor,hareket,insan,kucuk FROM kayit WHERE %s ORDER BY ad,bas' % w, v)]


def hours(q):
    """Saatlik ozet: uzun aralikta bile liste kisa kalir, kayitlar saat acilinca istenir."""
    w, v = where(q)
    return db.q('SELECT CAST(bas/3600 AS INTEGER) AS saat, count(*) AS n, sum(boyut) AS boyut, sum(insan) AS insan, sum(hareket) AS hareket, '
                'count(DISTINCT ad) AS kamera FROM kayit WHERE %s GROUP BY saat ORDER BY saat' % w, v)


summary_lock = threading.Lock()
summary_cache = {'t': 0, 'v': None}


def summary(max_age=60):
    with summary_lock:
        now = time.time()
        if summary_cache['v'] and 0 <= now - summary_cache['t'] < max_age:
            return summary_cache['v']
        per = {r['ad']: r for r in db.q('SELECT ad, sum(boyut) AS boyut, min(bas) AS ilk, count(*) AS n FROM kayit GROUP BY ad')}
        n = sum(x['n'] for x in per.values())
        v = {'per': per, 'ilk': min((x['ilk'] for x in per.values()), default=None),
             'son24': db.one('SELECT sum(boyut) FROM kayit WHERE bas>?', (now - 86400,)) or 0, 'kullanilan': used_bytes()}
        # az kayit varken hesap ucuz, sonucu taze tut
        summary_cache.update(t=now if n > 2000 else 0, v=v)
        return v


def plan():
    """Gecmis gercek kullanima ve kameranin veri hizi sinirina gore saklama suresi icin ham bilgiler."""
    now, out = time.time(), []
    since = now - 7 * 86400
    for c in list(conf['kameralar']):
        ad, b = slug(c['ad']), cam_info(c['id'])
        x = db.q('SELECT min(bas) AS ilk, max(bit) AS son, sum(boyut) AS boyut, sum(bit-bas) AS sure FROM kayit WHERE ad=? AND bas>?', (ad, since))[0]
        span = max(0, (x['son'] or 0) - (x['ilk'] or 0))
        enough = span > 3600 and x['sure']
        ev = db.q("SELECT bas, coalesce(bit,?) AS bit FROM olay WHERE ad=? AND bas>? AND tur IN (%s) ORDER BY bas" % ','.join('?' * len(HAREKET)),
                  (now, ad, since) + HAREKET)
        slots = set()                                   # olay gorulen 2 dakikalik dilimler: harekete bagli kayitta saklanacak pay
        for e in ev:
            slots.update(range(int((e['bas'] - 10) // SEGMENT_HAREKET), int((min(e['bit'], e['bas'] + 86400) + 20) // SEGMENT_HAREKET) + 1))
        seen = now - min((e['bas'] for e in ev), default=now)
        stream = b.get('alt' if c.get('kalite') == 2 else 'ana') or {}
        out.append({'id': c['id'], 'ad': c['ad'], 'mod': c.get('mod', 'surekli'), 'kalite': c.get('kalite', 1), 'aktif': bool(c.get('aktif')),
                    'gun': c.get('gun') or 0,
                    'bayt_sn': x['boyut'] / x['sure'] if enough else None,          # kayit surerken ortalama
                    'olay_payi': min(1, len(slots) * SEGMENT_HAREKET / seen) if seen > 6 * 3600 else None,
                    'kbps': stream.get('kbps'), 'video': b.get('ana'), 'secenek': b.get('secenek')})
    du = shutil.disk_usage(REC)
    room = min(conf['limit_gb'] * GB, summary()['kullanilan'] + max(0, du.free - conf['min_bos_gb'] * GB))
    return {'kameralar': out, 'alan': room, 'hedef_gun': conf.get('hedef_gun', 30), 'olcum_gun': 7}


def status():
    now = time.time()
    with lock:
        cams = [dict(c) for c in conf['kameralar']]
    ozet = summary()
    per = ozet['per']
    out = []
    for c in cams:
        r = recorders.get(c['id'])
        p = per.get(slug(c['ad']), {})
        c.pop('parola')
        b, w = cam_info(c['id']), watchers.get(c['id'])
        c.update(mod=c.get('mod', 'surekli'), model=b.get('model'), surum=b.get('surum'), video=b.get('ana'), video_alt=b.get('alt'),
                 secenek=b.get('secenek'), hiz_sabit=bool(b.get('hiz_sabit')), olay_hata=w.hata if w else ('' if conf.get('olay_dinle', True) else 'Olay dinleme ayarlardan kapalı.'),
                 suan=sorted(w.open) if w else [])
        c.update(slug=slug(c['ad']), durum=r.durum if r else 'kapali', mesaj=r.mesaj if r else '',
                 boyut=p.get('boyut', 0), ilk=p.get('ilk'))
        out.append(c)
    used, first = ozet['kullanilan'], ozet['ilk']
    du = shutil.disk_usage(REC)
    rate = None
    if first and now - first > 3600:
        rate = ozet['son24'] / min(now - first, 86400) * 86400
    room = min(conf['limit_gb'] * GB, used + max(0, du.free - conf['min_bos_gb'] * GB))
    return {'kameralar': out, 'kullanilan': used, 'limit_gb': conf['limit_gb'], 'disk_bos': du.free,
            'disk_toplam': du.total, 'tahmini_gun': round(room / rate, 1) if rate else None, 'ilk': first,
            'adlar': sorted(set(per) | {slug(c['ad']) for c in cams}), 'saat': now, 'ip': lan_ip(), 'olay_dinle': conf.get('olay_dinle', True), 'onizleme': conf.get('onizleme', True), **load}


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    server_version = 'loCAM'
    sys_version = ''
    timeout = 60

    def log_message(self, *a):
        pass

    def head(self, code, ctype, length=None, extra=()):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        if length is not None:
            self.send_header('Content-Length', str(length))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()

    def js(self, obj, code=200, extra=()):
        b = json.dumps(obj, ensure_ascii=False).encode()
        extra = [('Cache-Control', 'no-store')] + list(extra)
        if len(b) > 4000 and 'gzip' in self.headers.get('Accept-Encoding', ''):
            b = gzip.compress(b, 1)
            extra.append(('Content-Encoding', 'gzip'))
        self.head(code, 'application/json; charset=utf-8', len(b), extra)
        self.wfile.write(b)

    def token(self):
        m = re.search(r'(?:^|;\s*)kp=([0-9a-f]{64})', self.headers.get('Cookie', ''))
        return m[1] if m else None

    def authed(self):
        t = self.token()
        exp = sessions.get(tok(t), 0) if t else 0
        return exp > time.time()

    def login(self):
        t = secrets.token_hex(32)
        for k in [k for k, v in list(sessions.items()) if v < time.time()]:
            sessions.pop(k, None)
        sessions[tok(t)] = time.time() + 30 * 86400
        save_sessions()
        self.js({'ok': True}, extra=[('Set-Cookie', 'kp=%s; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000' % t)])

    def do_GET(self):
        self.route(self.get)

    def do_POST(self):
        self.route(self.post)

    def route(self, fn):
        try:
            fn()
        except Hata as e:
            self.js({'hata': str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            self.close_connection = True
        except Exception as e:
            log('web hatasi:', self.path.split('?')[0], repr(e))
            self.close_connection = True
            try:
                self.js({'hata': 'Beklenmeyen bir hata oldu.'}, 500)
            except OSError:
                pass

    def get(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == '/':
            raw, gz, tag = page()
            csp = "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'"
            ex = [('Content-Security-Policy', csp), ('Cache-Control', 'no-cache'), ('ETag', tag), ('Vary', 'Accept-Encoding')]
            if self.headers.get('If-None-Match') == tag:
                self.send_response(304)
                for k, v in ex:
                    self.send_header(k, v)
                return self.end_headers()
            if 'gzip' in self.headers.get('Accept-Encoding', ''):
                raw = gz
                ex.append(('Content-Encoding', 'gzip'))
            self.head(200, 'text/html; charset=utf-8', len(raw), ex)
            return self.wfile.write(raw)
        if u.path == '/api/oturum':
            return self.js({'kurulum': 'parola' not in conf, 'giris': self.authed()})
        if not self.authed():
            return self.js({'hata': 'Giriş yap.'}, 401)
        if u.path == '/api/durum':
            return self.js(status())
        if u.path == '/api/klasorler':
            out = set(c['klasor'] for c in conf['kameralar'])
            out |= {r['klasor'] for r in db.q('SELECT DISTINCT klasor FROM kayit')}
            return self.js(sorted(out))
        if u.path == '/api/saatler':
            return self.js(hours(q))
        if u.path == '/api/kayitlar':
            sv = saved_files()
            inodes = {s.st_ino for s in sv.values()}
            rows = []
            for k, r in query(q)[:5000]:
                try:
                    keep = os.stat(os.path.join(REC, k)).st_ino in inodes if inodes else False
                except OSError:
                    continue
                rows.append(dict(r, yol=k, sakli=keep))
            return self.js(rows)
        if u.path == '/api/saklananlar':
            return self.js([{'yol': SAVED + '/' + n, 'boyut': s.st_size} for n, s in sorted(saved_files().items())])
        if u.path == '/api/plan':
            return self.js(plan())
        if u.path == '/api/olaylar':
            w, v = ['bas>?'], [time.time() - min(max(1, int(q.get('gun') or 7)), 400) * 86400]
            if q.get('kamera'):
                w.append('ad=?')
                v.append(q['kamera'])
            if q.get('tur') == 'sistem':
                w.append('tur NOT IN (%s)' % ','.join('?' * len(HAREKET)))
                v += HAREKET
            elif q.get('tur'):
                w.append('tur=?')
                v.append(q['tur'])
            return self.js(db.q('SELECT bas,bit,ad,tur,detay FROM olay WHERE %s ORDER BY bas DESC LIMIT 300' % ' AND '.join(w), v))
        if u.path == '/api/db':
            return self.js({'boyut': db.size(), 'kayit': db.one('SELECT count(*) FROM kayit'), 'olay': db.one('SELECT count(*) FROM olay'),
                            'resimsiz': db.one('SELECT count(*) FROM kayit WHERE kucuk=0'), 'yedekler': db.backup_list()})
        if u.path == '/db-indir':
            p = db.backup_path(q.get('ad'))
            if not p:
                raise Hata('Yedek bulunamadı.')
            with open(p, 'rb') as f:
                b = f.read()
            self.head(200, 'application/octet-stream', len(b), [('Content-Disposition', 'attachment; filename="%s"' % q['ad'])])
            return self.wfile.write(b)
        if u.path == '/kucuk':
            p = thumb_path(safe_rel(q.get('f', '')))
            if not os.path.exists(p):
                return self.js({'hata': 'Resim yok.'}, 404)
            with open(p, 'rb') as f:
                b = f.read()
            self.head(200, 'image/jpeg', len(b), [('Cache-Control', 'private, max-age=31536000, immutable')])
            return self.wfile.write(b)
        if u.path == '/anlik' and 'son' in q:
            b, t = last_picture(find_cam(q.get('id')))
            if not b:
                return self.js({'hata': 'Henüz görüntü yok.'}, 404)
            self.head(200, 'image/jpeg', len(b), [('Cache-Control', 'no-store'), ('X-Zaman', str(int(t)))])
            return self.wfile.write(b)
        if u.path == '/anlik':
            b = snapshot(find_cam(q.get('id')))
            self.head(200, 'image/jpeg', len(b), [('Cache-Control', 'no-store')])
            return self.wfile.write(b)
        if u.path == '/canli':
            return self.live(q)
        if u.path == '/video':
            return self.video(safe_rel(q.get('f', '')), 'indir' in q)
        if u.path == '/zip':
            if q.get('secim'):
                t = picks.get(q['secim'])
                if not t:
                    raise Hata('İndirme bağlantısının süresi doldu. Kayıtları yeniden seç.')
                rows = [(k, r) for k in t[1] for r in db.q('SELECT * FROM kayit WHERE yol=?', (k,))]
                return self.zip(rows, 'Secilen_kayitlar_' + time.strftime('%Y-%m-%d_%H-%M'), 'Secilen kayitlar')
            rows = query(q)
            a, b = q['bas'], q['bit']
            return self.zip(rows, 'Kayitlar_%s_%s' % (a.replace('T', '_').replace(':', '-'), b.replace('T', '_').replace(':', '-')),
                            'Istenen aralik: %s - %s' % (a.replace('T', ' '), b.replace('T', ' ')))
        self.js({'hata': 'Sayfa yok.'}, 404)

    def live(self, q):
        """Tum kameralar tek baglantida: [sira][tur][4 bayt uzunluk][veri]. Tur 0 baslik, 1 goruntu, 2 hata, 3 nabiz."""
        ids = [x for x in q.get('id', '').split(',') if x][:9]
        cams = [find_cam(i) for i in ids]
        if not cams:
            raise Hata('Kamera seçilmedi.')
        box, subs = queue.Queue(), []
        self.close_connection = True
        self.head(200, 'application/octet-stream', None, [('Cache-Control', 'no-store'), ('Connection', 'close')])
        try:
            for i, c in enumerate(cams):
                subs.append((watch(c, 1 if q.get('hd') == '1' else 2, box, i), i))
            while True:
                try:
                    i, kind, data = box.get(timeout=10)
                except queue.Empty:
                    i, kind, data = 0, 3, b''
                self.wfile.write(struct.pack('>BBI', i, kind, len(data)) + data)
        finally:
            for l, i in subs:
                unwatch(l, box, i)

    def video(self, rel, dl):
        p = os.path.join(REC, rel)
        name = os.path.basename(p)
        with open(p, 'rb') as f:
            size = os.fstat(f.fileno()).st_size
            a, b, code = 0, size - 1, 200
            m = re.match(r'bytes=(\d*)-(\d*)$', self.headers.get('Range', ''))
            if m and (m[1] or m[2]):
                a = int(m[1]) if m[1] else max(0, size - int(m[2]))
                b = min(int(m[2]), size - 1) if m[1] and m[2] else size - 1
                if a > b:
                    return self.head(416, 'text/plain', 0, [('Content-Range', 'bytes */%d' % size)])
                code = 206
            ex = [('Accept-Ranges', 'bytes')]
            if code == 206:
                ex.append(('Content-Range', 'bytes %d-%d/%d' % (a, b, size)))
            if dl:
                ex.append(('Content-Disposition', "attachment; filename*=UTF-8''" + quote(name)))
            self.head(code, 'video/mp4' if name.endswith('.mp4') else 'video/mp2t', b - a + 1, ex)
            f.seek(a)
            left = b - a + 1
            while left:
                d = f.read(min(262144, left))
                if not d:
                    self.close_connection = True
                    break
                self.wfile.write(d)
                left -= len(d)

    def zip(self, rows, name, about):
        if not rows:
            raise Hata('İndirilecek kayıt yok.')
        self.close_connection = True
        self.head(200, 'application/zip', None, [('Content-Disposition', 'attachment; filename="%s.zip"' % name), ('Connection', 'close')])
        fmt = lambda t: time.strftime('%d.%m.%Y %H:%M:%S', time.localtime(t))
        lines = ['Kamera kayitlari', about,
                 'Hazirlanma: ' + fmt(time.time()), 'Saatler Turkiye saatidir (UTC+3).', '']
        with zipfile.ZipFile(self.wfile, 'w', zipfile.ZIP_STORED, allowZip64=True) as z:
            for rel, r in rows:
                try:
                    f = open(os.path.join(REC, rel), 'rb')
                except OSError:
                    lines.append('EKSIK (dosya okunamadi): ' + rel)
                    continue
                h = hashlib.sha256()
                zi = zipfile.ZipInfo(r['ad'] + '/' + os.path.basename(rel), time.localtime(r['bas'])[:6])
                zi.external_attr = 0o644 << 16
                with f, z.open(zi, 'w', force_zip64=True) as o:
                    while True:
                        d = f.read(262144)
                        if not d:
                            break
                        h.update(d)
                        o.write(d)
                lines += ['%s/%s' % (r['ad'], os.path.basename(rel)), '  %s - %s' % (fmt(r['bas']), fmt(r['bit'])), '  SHA-256: ' + h.hexdigest()]
            z.writestr('bilgi.txt', '\r\n'.join(lines) + '\r\n')

    def video_settings(self, d):
        c = find_cam(d.get('id'))
        o = cam_info(c['id']).get('secenek') or {}
        try:
            w, h, kbps = int(d['w']), int(d['h']), int(d['kbps'])
        except (KeyError, TypeError, ValueError):
            raise Hata('Çözünürlük ve veri hızını seç.')
        if [w, h] not in (o.get('cozunurluk') or []) or not o.get('kbps') or not o['kbps'][0] <= kbps <= o['kbps'][1]:
            raise Hata('Kamera bu ayarı desteklemiyor.')
        old = cam_info(c['id']).get('ana') or {}
        try:
            now = onvif.set_video(c, w, h, kbps)
            fixed = now.pop('hiz_sabit', False)
            if fixed:
                db.put('kamera:' + c['id'], json.dumps(dict(cam_info(c['id']), hiz_sabit=True), ensure_ascii=False))
            learn(c)
            if fixed and (w, h) == (old.get('w'), old.get('h')):
                raise Hata('Bu kamera veri hızını dışarıdan değiştirmeye izin vermiyor. Çözünürlüğü değiştirebilirsin.')
        except onvif.OnvifHata as e:
            raise Hata(str(e))
        db.event(slug(c['ad']), 'ayar', '%sx%s %s kbps > %sx%s %s kbps' % (old.get('w'), old.get('h'), old.get('kbps'), now['w'], now['h'], now['kbps']),
                 bit=time.time())
        r = recorders.get(c['id'])
        if r and c.get('kalite', 1) == 1:
            r.kick.set()
        return self.js({'ok': True, 'video': now, 'hiz_sabit': fixed})

    def maintenance(self, what, d):
        try:
            if what == 'yedekle':
                return self.js({'ad': db.backup()})
            if what == 'kontrol':
                ok, used = db.repair()
                if not ok:
                    threading.Thread(target=scan, daemon=True).start()
                return self.js({'saglam': ok, 'yedek': used})
            if what == 'geri-yukle':
                db.backup()
                db.restore(d.get('ad'))
                db.close_open()
                threading.Thread(target=scan, daemon=True).start()
                return self.js({'ok': True})
            if what == 'tara':
                new, gone = scan()
                return self.js({'eklenen': new, 'cikarilan': gone})
        except Bozuk as e:
            raise Hata(str(e))
        self.js({'hata': 'Sayfa yok.'}, 404)

    def post(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > (1 << 20 if self.path == '/api/sec' and self.authed() else 65536):
            self.close_connection = True
            raise Hata('İstek çok büyük.')
        body = self.rfile.read(n)
        if self.headers.get('X-Panel') != '1':          # baska sitelerden gelen istekleri engeller
            return self.js({'hata': 'Geçersiz istek.'}, 403)
        try:
            d = json.loads(body or b'{}')
            assert isinstance(d, dict)
        except (ValueError, AssertionError):
            raise Hata('Geçersiz istek.')
        path = self.path
        if path in ('/api/giris', '/api/kurulum'):
            while fail_times and fail_times[0] < time.time() - 300:
                fail_times.popleft()
            if len(fail_times) >= 8:
                raise Hata('Çok fazla hatalı deneme. 5 dakika sonra tekrar dene.')
            if path == '/api/kurulum':
                with lock:
                    if 'parola' in conf:
                        raise Hata('Şifre zaten belirlenmiş.')
                    if not hmac.compare_digest(hashlib.sha256(str(d.get('kod', '')).encode()).hexdigest(), conf.get('kurulum_kodu', '-')):
                        fail_times.append(time.time())
                        raise Hata('Kurulum bağlantısı geçersiz.')
                    set_pw(d.get('parola'))
                    conf.pop('kurulum_kodu', None)
                    save_conf()
                return self.login()
            if not check_pw(d.get('parola')):
                fail_times.append(time.time())
                raise Hata('Şifre yanlış.')
            return self.login()
        if not self.authed():
            return self.js({'hata': 'Giriş yap.'}, 401)
        if path == '/api/cikis':
            sessions.pop(tok(self.token()), None)
            save_sessions()
            return self.js({'ok': True})
        if path == '/api/tara':
            return self.js(scan_network())
        if path == '/api/kamera-test':
            cam = cam_from(dict(d, ad=d.get('ad') or 'deneme-' + secrets.token_hex(2), klasor=d.get('klasor') or 'deneme'))
            b = snapshot(dict(cam, id='test'), True)
            self.head(200, 'image/jpeg', len(b), [('Cache-Control', 'no-store')])
            return self.wfile.write(b)
        if path == '/api/kamera':
            with lock:
                cam = cam_from(d)
                cams = conf['kameralar']
                for i, c in enumerate(cams):
                    if c['id'] == cam['id']:
                        cams[i] = cam
                        break
                else:
                    cams.append(cam)
                save_conf()
            snaps.pop(cam['id'], None)
            sync_recorders()
            if not cam_info(cam['id']).get('model'):
                threading.Thread(target=quiet_learn, args=(cam,), daemon=True).start()
            return self.js({'ok': True, 'id': cam['id']})
        if path == '/api/kamera-goruntu':
            return self.video_settings(d)
        if path == '/api/kamera-oku':
            c = find_cam(d.get('id'))
            try:
                learn(c)
            except onvif.OnvifHata as e:
                raise Hata(str(e))
            return self.js({'ok': True})
        if path.startswith('/api/db-'):
            return self.maintenance(path[8:], d)
        if path == '/api/kamera-aktif':
            with lock:
                find_cam(d.get('id'))['aktif'] = bool(d.get('aktif'))
                save_conf()
            sync_recorders()
            return self.js({'ok': True})
        if path == '/api/kamera-sil':
            with lock:
                conf['kameralar'].remove(find_cam(d.get('id')))
                save_conf()
            sync_recorders()
            return self.js({'ok': True})
        if path == '/api/sec':
            ks = d.get('yollar')
            if not isinstance(ks, list) or not 1 <= len(ks) <= 5000:
                raise Hata('Kayıt seç.')
            rows = [r for k in {k for k in ks if isinstance(k, str)} for r in db.q('SELECT yol,ad,bas FROM kayit WHERE yol=?', (k,))]
            ks = [r['yol'] for r in sorted(rows, key=lambda r: (r['ad'], r['bas']))]
            now = time.time()
            for k in [k for k, v in list(picks.items()) if v[0] < now]:
                picks.pop(k, None)
            i = secrets.token_hex(12)
            picks[i] = (now + 3600, ks)
            return self.js({'secim': i})
        if path == '/api/sakla':
            rel = safe_rel(d.get('yol'))
            if rel.startswith(SAVED + '/'):
                raise Hata('Bu kayıt zaten saklanıyor.')
            os.makedirs(REC + '/' + SAVED, mode=0o755, exist_ok=True)
            dst = os.path.join(REC, SAVED, os.path.basename(rel))
            if d.get('sakla'):
                if not os.path.exists(dst):
                    os.link(os.path.join(REC, rel), dst)
            elif os.path.exists(dst) and os.path.samefile(dst, os.path.join(REC, rel)):
                os.unlink(dst)
            return self.js({'ok': True})
        if path == '/api/ayar':
            try:
                g = int(d.get('limit_gb', conf['limit_gb']))
                hedef = int(d.get('hedef_gun', conf.get('hedef_gun', 30)))
            except (TypeError, ValueError):
                raise Hata('Sayı yaz.')
            if not 1 <= hedef <= 3650:
                raise Hata('Hedef en az 1 gün olmalı.')
            top = int(shutil.disk_usage(REC).total / GB - conf['min_bos_gb'])
            if 'limit_gb' in d and not 50 <= g <= top:
                raise Hata('50 ile %d GB arasında bir değer yaz.' % top)
            with lock:
                conf['limit_gb'] = g
                conf['hedef_gun'] = hedef
                for k in ('olay_dinle', 'onizleme'):
                    if k in d:
                        conf[k] = bool(d[k])
                save_conf()
            if 'olay_dinle' in d:
                sync_recorders()
            return self.js({'ok': True})
        if path == '/api/parola':
            if not check_pw(d.get('eski')):
                raise Hata('Şu anki şifre yanlış.')
            with lock:
                set_pw(d.get('yeni'))
                save_conf()
            sessions.clear()
            return self.login()
        self.js({'hata': 'Sayfa yok.'}, 404)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def open_db():
    global db
    db = Depo(BASE + '/locam.db', BASE + '/yedek', log)


def main():
    os.umask(0o077)
    os.makedirs(WORK, mode=0o700, exist_ok=True)
    if not os.path.isdir(REC):
        os.makedirs(REC)
        os.chmod(REC, 0o755)
    load_conf()
    if len(sys.argv) > 1 and sys.argv[1] == 'kurulum-kodu':
        code = secrets.token_urlsafe(12)
        conf['kurulum_kodu'] = hashlib.sha256(code.encode()).hexdigest()
        save_conf()
        print(code)
        return
    try:
        with open(SESS) as f:
            sessions.update(json.load(f))
    except (OSError, ValueError):
        pass
    srv = Server(('', PORT), H)
    open_db()
    db.close_open()
    db.event('', 'basladi', bit=time.time())
    threading.Thread(target=finalizer, daemon=True).start()
    threading.Thread(target=housekeeping, daemon=True).start()
    for f in (meter, thumb_worker, info_worker):
        threading.Thread(target=f, daemon=True).start()
    if '--mdns-yok' not in sys.argv:
        threading.Thread(target=mdns, daemon=True).start()
    sync_recorders()

    def bye(*a):
        raise SystemExit
    signal.signal(signal.SIGTERM, bye)
    log('panel hazir, port', PORT)
    try:
        srv.serve_forever()
    finally:
        for r in list(recorders.values()) + list(watchers.values()):
            r.stop_ev.set()
        for r in recorders.values():
            r.join(12)
        for w in watchers.values():          # abonelikleri birak; pull en fazla birkac saniye surer
            w.join(3)
        db.close()
        log('panel durdu')


if __name__ == '__main__':
    main()
