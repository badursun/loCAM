"""Kameranin kendi ozellikleri icin kucuk ONVIF istemcisi: model, goruntu ayari ve hareket/insan olaylari."""
import base64, calendar, hashlib, http.client, os, re, socket, time, urllib.error, urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urlparse
from xml.sax.saxutils import escape

PORT = 2020
EV = 'http://www.onvif.org/ver10/events/wsdl/'
TURLER = {'IsMotion': 'hareket', 'IsPeople': 'insan', 'IsLineCross': 'cizgi', 'IsIntrusion': 'bolge',
          'IsTamper': 'kurcalama', 'IsTPSmartEvent': 'akilli'}
ENV = ('<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
       'xmlns:a="http://www.w3.org/2005/08/addressing" xmlns:tds="http://www.onvif.org/ver10/device/wsdl" '
       'xmlns:trt="http://www.onvif.org/ver10/media/wsdl" xmlns:tev="http://www.onvif.org/ver10/events/wsdl" '
       'xmlns:tt="http://www.onvif.org/ver10/schema"><s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/'
       'wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"><UsernameToken><Username>%s</Username><Password Type="http://docs.'
       'oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">%s</Password><Nonce EncodingType="'
       'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">%s</Nonce><Created xmlns="'
       'http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">%s</Created></UsernameToken></Security>'
       '%s</s:Header><s:Body>%s</s:Body></s:Envelope>')


class OnvifHata(Exception):
    pass


def strip(x):
    for e in x.iter():
        e.tag = e.tag.rsplit('}', 1)[-1]
    return x


def call(cam, body, path='/onvif/service', action='', to='', timeout=12, port=PORT):
    nonce, now = os.urandom(16), time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    digest = base64.b64encode(hashlib.sha1(nonce + now.encode() + cam['parola'].encode()).digest()).decode()
    head = ('<a:Action>%s</a:Action>' % escape(action) if action else '') + ('<a:To>%s</a:To>' % escape(to) if to else '')
    xml = ENV % (escape(cam['kullanici']), digest, base64.b64encode(nonce).decode(), now, head, body)
    req = urllib.request.Request('http://%s:%d%s' % (cam['ip'], port, path), xml.encode(), {'Content-Type': 'application/soap+xml; charset=utf-8'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(1 << 20)
    except urllib.error.HTTPError as e:
        raw = e.read(1 << 16)
        low = raw.lower()
        if e.code == 401 or b'notauthorized' in low or b'not authorized' in low:
            raise OnvifHata('401 Kamera kullanıcı adını veya şifreyi kabul etmedi.')
        raise OnvifHata('Kamera isteği reddetti (HTTP %d).' % e.code)
    except (OSError, http.client.HTTPException) as e:
        raise OnvifHata('Kamera yanıt vermedi (%s).' % type(e).__name__)
    if b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:
        raise OnvifHata('Kameradan beklenmeyen yanıt geldi.')
    try:
        root = strip(ET.fromstring(raw))
    except ET.ParseError:
        raise OnvifHata('Kameranın yanıtı okunamadı.')
    if root.find('.//Fault') is not None:
        raise OnvifHata('Kamera isteği reddetti: ' + ' '.join(''.join(root.find('.//Fault').itertext()).split())[:120])
    return root


def text(e, path, conv=str, default=None):
    f = e.find(path) if e is not None else None
    try:
        return conv(float(f.text) if conv is int else f.text.strip())
    except (AttributeError, TypeError, ValueError):
        return default


def encoder(cam, token='main'):
    for c in call(cam, '<trt:GetVideoEncoderConfigurations/>').iter('Configurations'):
        if c.get('token') == token:
            return c
    raise OnvifHata('Kamera görüntü ayarını bildirmedi.')


def plain(c):
    return {'w': text(c, 'Resolution/Width', int), 'h': text(c, 'Resolution/Height', int),
            'fps': text(c, 'RateControl/FrameRateLimit', int), 'kbps': text(c, 'RateControl/BitrateLimit', int),
            'kodek': text(c, 'Encoding')}


def info(cam):
    d = call(cam, '<tds:GetDeviceInformation/>')
    out = {'model': text(d, './/Model'), 'surum': text(d, './/FirmwareVersion'), 'ana': plain(encoder(cam)), 'alt': None}
    try:
        out['alt'] = plain(encoder(cam, 'minor'))
    except OnvifHata:
        pass
    o = call(cam, '<trt:GetVideoEncoderConfigurationOptions><trt:ConfigurationToken>main</trt:ConfigurationToken>'
                  '</trt:GetVideoEncoderConfigurationOptions>')
    res = {(text(r, 'Width', int), text(r, 'Height', int)) for r in o.iter('ResolutionsAvailable')}
    fps = [text(r, 'Max', int) for r in o.iter('FrameRateRange')]
    kb = [(text(r, 'Min', int), text(r, 'Max', int)) for r in o.iter('BitrateRange')]
    kb = [x for x in kb if x[0] and x[1]]
    out['secenek'] = {'cozunurluk': sorted([list(r) for r in res if r[0] and r[1]], reverse=True),
                      'fps': max([f for f in fps if f] or [0]) or None,
                      'kbps': [min(x[0] for x in kb), max(x[1] for x in kb)] if kb else None}
    return out


def set_video(cam, w, h, kbps):
    """Yalniz cozunurluk ve veri hizini degistir, digerlerini kameradaki gibi geri yaz; sonra okuyup dogrula.

    Bazi kameralar (Tapo C225) istegi kabul eder, cozunurlugu uygular ama veri hizini degistirmez: hiz_sabit doner."""
    c = encoder(cam)
    old = plain(c)
    g = lambda p, d='': escape(text(c, p, str, d) or d)
    body = ('<trt:SetVideoEncoderConfiguration><trt:Configuration token="main"><tt:Name>%s</tt:Name><tt:UseCount>%s</tt:UseCount>'
            '<tt:Encoding>%s</tt:Encoding><tt:Resolution><tt:Width>%d</tt:Width><tt:Height>%d</tt:Height></tt:Resolution><tt:Quality>%s'
            '</tt:Quality><tt:RateControl><tt:FrameRateLimit>%s</tt:FrameRateLimit><tt:EncodingInterval>%s</tt:EncodingInterval>'
            '<tt:BitrateLimit>%d</tt:BitrateLimit></tt:RateControl><tt:H264><tt:GovLength>%s</tt:GovLength><tt:H264Profile>%s</tt:H264Profile>'
            '</tt:H264><tt:Multicast><tt:Address><tt:Type>IPv4</tt:Type><tt:IPv4Address>%s</tt:IPv4Address></tt:Address><tt:Port>%s</tt:Port>'
            '<tt:TTL>%s</tt:TTL><tt:AutoStart>false</tt:AutoStart></tt:Multicast><tt:SessionTimeout>%s</tt:SessionTimeout></trt:Configuration>'
            '<trt:ForcePersistence>true</trt:ForcePersistence></trt:SetVideoEncoderConfiguration>') % (
        g('Name', 'main'), g('UseCount', '1'), g('Encoding', 'H264'), w, h, g('Quality', '3'), g('RateControl/FrameRateLimit', '25'),
        g('RateControl/EncodingInterval', '1'), kbps, g('H264/GovLength', '25'), g('H264/H264Profile', 'Main'),
        g('Multicast/Address/IPv4Address', '0.0.0.0'), g('Multicast/Port', '0'), g('Multicast/TTL', '0'), g('SessionTimeout', 'PT60S'))
    call(cam, body)
    for wait in (0, 0.7, 1.5):
        time.sleep(wait)
        now = plain(encoder(cam))
        if (now['w'], now['h'], now['kbps']) == (w, h, kbps):
            return now
    if (now['w'], now['h']) == (w, h) and kbps != old['kbps'] and now['kbps'] == old['kbps']:
        return dict(now, hiz_sabit=True)
    raise OnvifHata('Kamera ayarı uygulamadı. Şu anki: %sx%s, %s kbps.' % (now['w'], now['h'], now['kbps']))


def subscribe(cam):
    r = call(cam, '<tev:CreatePullPointSubscription><tev:InitialTerminationTime>PT600S</tev:InitialTerminationTime></tev:CreatePullPointSubscription>',
             action=EV + 'EventPortType/CreatePullPointSubscriptionRequest')
    to = text(r, './/Address', str, '')
    u = urlparse(to)
    if not u.path:
        raise OnvifHata('Kamera olay bildirimini açmadı.')
    return to, u.path + ('?' + u.query if u.query else ''), u.port or 80     # sunucu adi yerine hep bizim bildigimiz IP kullanilir


def unsubscribe(cam, sub):
    """Kameralar az sayida abonelik tutar; birakilmazsa yenisi suresi dolana kadar reddedilir."""
    try:
        call(cam, '<u:Unsubscribe xmlns:u="http://docs.oasis-open.org/wsn/b-2"/>', path=sub[1], to=sub[0], port=sub[2], timeout=4,
             action='http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest')
    except OnvifHata:
        pass


def pull(cam, sub, wait=8):
    """[(tur, acik mi, an)] listesi; ayni durumun tekrarlari tek sayilir. An, kameranin bildirdigi saat; tutarsizsa simdi."""
    r = call(cam, '<tev:PullMessages><tev:Timeout>PT%dS</tev:Timeout><tev:MessageLimit>50</tev:MessageLimit></tev:PullMessages>' % wait,
             path=sub[1], action=EV + 'PullPointSubscription/PullMessagesRequest', to=sub[0], port=sub[2], timeout=wait + 10)
    out, now = [], time.time()
    for m in r.iter('NotificationMessage'):
        t = now
        for x in m.iter('Message'):
            try:
                u = calendar.timegm(time.strptime((x.get('UtcTime') or '')[:19], '%Y-%m-%dT%H:%M:%S'))
                t = u if now - 600 < u < now else now
            except ValueError:
                pass
        for i in m.iter('SimpleItem'):
            if i.get('Name') in TURLER:
                x = (TURLER[i.get('Name')], (i.get('Value') or '').lower() in ('true', '1'))
                if not out or out[-1][:2] != x:
                    out.append(x + (t,))
    return out


def models(ips=(), wait=3.0):
    """Sifre istemeden model adi (WS-Discovery). Yanit vermeyen kameralar listede olmaz."""
    msg = ('<?xml version="1.0" encoding="UTF-8"?><e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" xmlns:w="http://schemas.'
           'xmlsoap.org/ws/2004/08/addressing" xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" xmlns:dn="http://www.onvif.org/'
           'ver10/network/wsdl"><e:Header><w:MessageID>uuid:%s</w:MessageID><w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
           '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header><e:Body><d:Probe><d:Types>'
           'dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>') % '-'.join(os.urandom(n).hex() for n in (4, 2, 2, 2, 6))
    out, end = {}, time.time() + wait
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for to in ('239.255.255.250',) + tuple(ips):
            try:
                s.sendto(msg.encode(), (to, 3702))
            except OSError:
                pass
        while time.time() < end:
            s.settimeout(max(0.05, end - time.time()))
            try:
                d, (ip, _) = s.recvfrom(16384)
            except OSError:
                break
            m = re.search(rb'onvif://www\.onvif\.org/hardware/([\w.%-]{1,40})', d)
            if m:
                out[ip] = m[1].decode().replace('%20', ' ')
    return out
