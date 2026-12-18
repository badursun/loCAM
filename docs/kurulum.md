# Kurulum

Örnek, My Cloud OS 5 yüklü WD My Cloud (ARMv7) içindir. Başka bir Linux cihazda yolları değiştir.

## 1. Klasör ve programlar
```bash
mkdir -p -m 700 /mnt/HD/HD_a2/.kamera/bin /mnt/HD/HD_a2/.kamera/panel
```
`ffmpeg` ve `ffprobe` dosyalarını `.kamera/bin/` altına koy, `chmod 700` ver ve `ffmpeg -version` ile çalıştığını gör.

## 2. Yükleme
`docs/deploy.env.example` dosyasını `.secret/deploy.env` olarak kopyala, SSH bilgilerini yaz. İlk kurulumda `app/` içindeki iki dosyayı `.kamera/panel/`, `device/baslat.sh` dosyasını `.kamera/` altına elle kopyala. Sonraki güncellemelerde `scripts/deploy.sh` yeterli.

## 3. İlk şifre
```bash
python3 -B /mnt/HD/HD_a2/.kamera/panel/panel.py kurulum-kodu
/mnt/HD/HD_a2/.kamera/baslat.sh
```
Çıkan kodla `http://kamera.local:8090/#kod=KOD` adresini aç ve panel şifresini belirle.

## 4. Açılışta başlatma
`baslat.sh` dakikada bir çalıştırılmalı. Panel çalışıyorsa bir şey yapmaz.

My Cloud OS 5 crontab dosyasını her açılışta yeniden oluşturur. Kalıcı olması için görev WD ayarlarına eklenir. Önce `/usr/local/config/config.xml` dosyasını yedekle:
```bash
X=/system_mgr/crond; N=$(xmldbc -g "$X/list/name#")
xmldbc -s "$X/list/name:$((N+1))" ofis_kamera
xmldbc -s "$X/ofis_kamera/count" 1
xmldbc -s "$X/ofis_kamera/item:1/method" 3
for k in 1 2 3 4 5; do xmldbc -s "$X/ofis_kamera/item:1/$k" "*"; done
xmldbc -s "$X/ofis_kamera/item:1/run" /mnt/HD/HD_a2/.kamera/baslat.sh
xmldbc -D /etc/NAS_CFG/config.xml && cp -f /etc/NAS_CFG/config.xml /usr/local/config/
```

## İsteğe bağlı
- `.kamera/ssh-anahtar.pub` varsa her açılışta `authorized_keys` içine geri yüklenir. WD bu dosyayı yeniden başlatmada siler.
- `.tailscale/acik` varsa `.tailscale/bin/tailscaled` kullanıcı modunda başlatılır.
- `.kamera/durdur` varsa panel başlatılmaz.
