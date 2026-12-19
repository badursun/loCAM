# loCAM: çalışma notları

- `app/panel.py`: tek süreçli sunucu, kaydedici, canlı yayın ve temizlik. `app/panel.html`: tüm arayüz, dış dosya yok.
- `app/depo.py`: SQLite. `kayit` tablosu dosyalardan yeniden kurulabilir (tarama), `olay` ve `bilgi` yalnızca burada. Günlük yedek `.kamera/yedek/`, 7 adet.
- `app/onvif.py`: model, görüntü ayarı, hareket/insan olayları (port 2020). C510W aynı durumu saniyede onlarca kez tekrarlar; kameralar az abonelik tutar, `unsubscribe` unutulursa yenisi ~10 dk reddedilir. C220 (1.4.4) `PullMessages` isteklerinin çoğunu (~%70) hemen kapatıyor ama abonelik geçerli kalıyor: aynı abonelikle yeniden sor, yeni abonelik açma (`Watcher.listen`).
- Görüntü ayarı: C225 çözünürlüğü uyguluyor, veri hızını hatasız yok sayıyor (`hiz_sabit`, ilk denemede öğrenilir). 1520p → 1080p ölçülen hızı 1,68'den 0,70 Mbps'e indirdi (45 sn'lik örnek). C220 çözünürlüğü uyguluyor (üç kamerada, 2026-12-19), veri hızı denenmedi. C510W hiç denenmedi.
- Harekete bağlı kayıt: akış sürekli alınır, 2 dakikalık parça çevresinde olay yoksa silinir. Olay bağlantısı yoksa parça **saklanır** (`worth_keeping`).
- Kamera ayarları üst üste açılan panellerde (`sheet()`); alttakiler solda başlıklı şerit olur.
- `device/baslat.sh`: cihazda cron ile çalışır. `scripts/deploy.sh`: tek yükleme yolu.
- Cihaza ve bize özel her şey `.secret/` altında. Oradaki `NOTLAR.md` dosyasını oku, içeriğini repoya taşıma.

## Kurallar
- Python 3.9 standart kütüphanesi. Yeni bağımlılık ekleme, cihazda 512 MB RAM var.
- Canlı cihaz gerçek kayıt yapıyor. `panel.py` yüklemesi kaydı ~20 sn keser: değişiklikleri biriktir, yüklemeden önce `--dry-run` ve testler.
- Kayıtlar delil olabilir. Silme kodu yalnızca `NAME_RE` kalıbına uyan dosyalara dokunmalı.
- Kamera şifresi komut satırına, günlüğe veya API yanıtına yazılmaz (`write_input`, `scrub`).
- Arayüz: köşe yuvarlatma yok, animasyon yok (tek istisna: ağ tarama çubuğu), nötr gri + sarı vurgu, Türkçe ve sade metin. Açık, koyu ve telefon görünümünü kontrol et.
- iPhone: yazı kutuları en az 16px, canlı izleme `ManagedMediaSource` ile.

## Public yapmadan önce
- [x] Lisans: MIT (2026-12-19)
- [x] Saat dilimi: İstanbul olarak kalıyor, public'i engellemez (2026-12-19; sabit UTC+3: `panel.py` `TZ`, `panel.html` `Europe/Istanbul` ve `loc()`)
- [ ] `kamera.local`, port ve saklama alanı için ayar
- [x] İngilizce README, issue ve PR standartları
- [ ] İngilizce arayüz (sonraya bırakıldı)
- [ ] GitHub'da Private vulnerability reporting'i aç (`SECURITY.md` ona yönlendiriyor)
- [x] `loCAM.png`: üretilmiş görsel, üzerindeki adlarla birlikte bilinçli seçildi (2026-12-19)
- [ ] Temsili görüntülerle ekran görüntüsü
- [ ] Geçmiş dahil özel bilgi taraması
- [ ] Settings > General > Social preview: `docs/images/social-preview.jpg` yükle (API'si yok)
