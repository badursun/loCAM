# Installation

The commands below are for a WD My Cloud running My Cloud OS 5 (ARMv7). On another Linux device, change the paths here, at the top of `device/baslat.sh`, and through `KP_ROOT`.

## 1. Prepare the device

1. Turn on SSH and sign in as root.
2. Create the folders:
   ```bash
   mkdir -p -m 700 /mnt/HD/HD_a2/.kamera/bin /mnt/HD/HD_a2/.kamera/panel
   ```
3. Put static `ffmpeg` and `ffprobe` builds for your processor in `.kamera/bin/`, and check that they run:
   ```bash
   chmod 700 /mnt/HD/HD_a2/.kamera/bin/*
   /mnt/HD/HD_a2/.kamera/bin/ffmpeg -version
   ```

## 2. Copy loCAM

Copy the files in `app/` to `.kamera/panel/`, and `device/baslat.sh` to `.kamera/`. Then:

```bash
chmod 700 /mnt/HD/HD_a2/.kamera/baslat.sh
```

## 3. Choose the panel password

```bash
python3 -B /mnt/HD/HD_a2/.kamera/panel/panel.py kurulum-kodu
/mnt/HD/HD_a2/.kamera/baslat.sh
```

The first command prints a one-time code. Open `http://kamera.local:8090/#kod=CODE` and choose a password. If the name does not resolve, use the device's IP address.

## 4. Add cameras

1. In the Tapo app, open **camera settings > Advanced Settings > Camera Account** and create an account.
2. In the panel, choose **Kamera ekle** (add camera), then **Ağda kamera bul** (find cameras).
3. Pick the camera, enter the account and choose a folder.
4. Choose **Bağlantıyı dene** (test connection). Save when you see a picture.

Give cameras a fixed IP address in your router if you can.

## 5. Start after a restart

`baslat.sh` should run every minute. It does nothing while loCAM is running.

On most Linux devices a crontab line is enough:

```
* * * * * /mnt/HD/HD_a2/.kamera/baslat.sh
```

My Cloud OS 5 rebuilds its crontab at every start, so the job has to go into the WD settings. Back up `/usr/local/config/config.xml` first, then:

```bash
X=/system_mgr/crond; N=$(xmldbc -g "$X/list/name#")
xmldbc -s "$X/list/name:$((N+1))" ofis_kamera
xmldbc -s "$X/ofis_kamera/count" 1
xmldbc -s "$X/ofis_kamera/item:1/method" 3
for k in 1 2 3 4 5; do xmldbc -s "$X/ofis_kamera/item:1/$k" "*"; done
xmldbc -s "$X/ofis_kamera/item:1/run" /mnt/HD/HD_a2/.kamera/baslat.sh
xmldbc -D /etc/NAS_CFG/config.xml && cp -f /etc/NAS_CFG/config.xml /usr/local/config/
```

Restart the device once and check that recording resumes.

## Updating

Copy `docs/deploy.env.example` to `.secret/deploy.env` and fill in your SSH details. After that, `scripts/deploy.sh` runs the tests, uploads what changed and verifies that every camera records again.

## Optional files

| File | Effect |
|---|---|
| `.kamera/ssh-anahtar.pub` | This public key is added to root's `authorized_keys` at every start. My Cloud OS 5 otherwise forgets it |
| `.tailscale/acik` | Starts `.tailscale/bin/tailscaled` in userspace mode, for remote access |
| `.kamera/durdur` | loCAM is not started while this file exists |

## Forgotten panel password

1. Create `.kamera/durdur` and stop the process whose number is in `.kamera/panel.pid`.
2. Remove the `parola` entry from `.kamera/ayar.json`.
3. Delete `.kamera/durdur` and repeat step 3 above.
