#!/bin/sh
# Her dakika cron'dan calisir: SSH anahtarini geri yukler, Tailscale ve kamera paneli calismiyorsa baslatir.
PATH=/usr/sbin:/usr/bin:/sbin:/bin
D=/mnt/HD/HD_a2; B=$D/.kamera; T=$D/.tailscale
[ -f $B/panel/panel.py ] || exit 0
umask 077

# Sistem alani RAM'de: anahtar her yeniden baslatmada silinir
if [ -s $B/ssh-anahtar.pub ]; then
  A=/home/root/.ssh; mkdir -p $A; chmod 700 $A
  grep -qxF "$(cat $B/ssh-anahtar.pub)" $A/authorized_keys 2>/dev/null || cat $B/ssh-anahtar.pub >> $A/authorized_keys
  chmod 600 $A/authorized_keys
fi

calisiyor() { P=$(cat "$1" 2>/dev/null); [ -n "$P" ] && grep -q "$2" /proc/$P/cmdline 2>/dev/null; }
gunluk() { [ -f "$1" ] && [ "$(stat -c %s "$1")" -gt 2000000 ] && mv -f "$1" "$1.1"; return 0; }

# Kullanici modu: sistemin ag ve guvenlik duvari ayarlarina dokunmaz
if [ -f $T/acik ] && ! calisiyor $T/tailscaled.pid tailscaled; then
  gunluk $T/tailscaled.log; mkdir -p /var/run/tailscale
  nohup $T/bin/tailscaled --tun=userspace-networking --statedir=$T/durum --socket=/var/run/tailscale/tailscaled.sock >> $T/tailscaled.log 2>&1 < /dev/null &
  echo $! > $T/tailscaled.pid
fi

if [ ! -f $B/durdur ] && ! calisiyor $B/panel.pid panel.py; then
  gunluk $B/panel.log; cd $B/panel || exit 1
  nohup python3 -B $B/panel/panel.py >> $B/panel.log 2>&1 < /dev/null &
  echo $! > $B/panel.pid
fi
