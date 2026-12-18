# loCAM

**Local + Camera.** Tapo ve benzeri RTSP kameralarını, zaten evde veya ofiste duran küçük bir ağ diskine (NAS) kaydeder. Bulut, abonelik ve sürekli açık bir bilgisayar gerekmez.

Yalnızca Python 3.9 standart kütüphanesi ve `ffmpeg` kullanır. 512 MB RAM'li bir WD My Cloud üzerinde altı kamerayla çalışıyor.

## Özellikler
- Görüntü işlenmeden kopyalanır, işlemci yükü düşük kalır.
- Anlaşılır dosya adları: `Kameralar/Giriş/2026-12-18/2026-12-18_14-30_Giris.mp4`
- Tarih ve saat aralığına göre arama, izleme, seçerek veya ZIP olarak indirme. ZIP içinde her kaydın saati ve SHA-256 kodu bulunur.
- Kameranın kendi hareket ve insan algılamasıyla işaretli kayıtlar, olay geçmişi ve isteğe bağlı harekete bağlı kayıt.
- Çözünürlük ve veri hızını panelden değiştirme, kaydetmeden önce kaç gün saklanacağını gösterme (ONVIF).
- Alan dolunca en eski kayıtları siler, "Sakla" denenlere dokunmaz.
- Tarayıcıda canlı izleme, tüm kameralar tek bağlantıda.
- Bağlantı koparsa yeniden bağlanır, IP'si değişen kamerayı MAC adresinden bulur.
- Telefon ve bilgisayar arayüzü, gizlilik perdesi, işlemci ve disk durumu.
- Yerel ağda `kamera.local` adıyla yayınlanır.

## Gereksinimler
- Root SSH erişimi olan, Python 3.9 veya üstü bir Linux cihaz
- Cihazın mimarisine uygun statik `ffmpeg` ve `ffprobe`
- RTSP destekleyen kamera. Tapo'da **Gelişmiş Ayarlar > Kamera Hesabı** açılmalı. Pilli modellerin çoğu RTSP desteklemez.

## Kurulum
[docs/kurulum.md](docs/kurulum.md)

## Geliştirme
```bash
python3 -m unittest discover tests   # kamera ve ffmpeg gerekmez
scripts/deploy.sh --dry-run          # cihazda neyin değişeceğini gösterir
scripts/deploy.sh                    # yükler
```
Yalnızca `panel.html` değiştiyse panel yeniden başlamaz ve kayıt kesilmez. `panel.py` değişince kayıtta yaklaşık 20 saniyelik boşluk olur. Yeni sürüm açılmazsa betik öncekine döner.

## Güvenlik
- Panele şifreyle girilir. Kamera şifreleri cihazda yalnızca root'un okuyabildiği dosyada durur ve panelde gösterilmez.
- Panel HTTP kullanır. İnternete açma, uzaktan erişim için Tailscale gibi bir VPN kullan.
- Görüntü ve ses kaydının bulunduğun yerdeki yasal kurallarına uymak sana aittir.
