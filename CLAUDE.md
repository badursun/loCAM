# loCAM: çalışma notları

- `app/panel.py`: tek süreçli sunucu, kaydedici, canlı yayın ve temizlik. `app/panel.html`: tüm arayüz, dış dosya yok.
- `app/depo.py`: SQLite. `kayit` tablosu dosyalardan yeniden kurulabilir (tarama), `olay` ve `bilgi` yalnızca burada. Günlük yedek `.kamera/yedek/`, 7 adet.
- `app/onvif.py`: model, görüntü ayarı, hareket/insan olayları (port 2020). C510W aynı durumu saniyede onlarca kez tekrarlar; kameralar az abonelik tutar, `unsubscribe` unutulursa yenisi ~10 dk reddedilir. C220 (1.4.4) aboneliği açıyor ama `PullMessages` bağlantısını hemen kapatıyor (2026-12-18, üç kamerada); istek biçimi değiştirmek fark etmedi, ilk denemede biri kısa süre çalışmıştı. Kamerayı yeniden başlatmak denenmedi.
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
- [ ] Lisans seçimi
- [ ] Saat dilimi ayarı (şu an sabit UTC+3: `panel.py` `TZ`, `panel.html` `Europe/Istanbul` ve `loc()`)
- [ ] `kamera.local`, port ve saklama alanı için ayar
- [ ] İngilizce README ve arayüz dili
- [ ] Temsili görüntülerle ekran görüntüsü
- [ ] Geçmiş dahil özel bilgi taraması
