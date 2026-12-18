#!/usr/bin/env bash
# Degisen dosyalari cihaza yukler. Yalniz panel.html degistiyse panel yeniden baslamaz, kayit kesilmez.
# Kullanim: scripts/deploy.sh [--lan] [--dry-run]
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
[ -f .secret/deploy.env ] || { echo "Once .secret/deploy.env olustur (ornek: docs/deploy.env.example)."; exit 1; }
# shellcheck disable=SC1091
. .secret/deploy.env
DRY=
for a in "$@"; do case "$a" in --lan) SSH_HOST=$SSH_HOST_LAN;; --dry-run) DRY=1;; *) echo "Bilinmeyen secenek: $a"; exit 2;; esac; done
on() { ssh -F "$SSH_CONFIG" -o LogLevel=ERROR -o ConnectTimeout=15 "$SSH_HOST" "$@"; }

python3 -B -m unittest discover tests 2>&1 | tail -3
FILES=(app/panel.py:panel/panel.py app/onvif.py:panel/onvif.py app/depo.py:panel/depo.py app/panel.html:panel/panel.html device/baslat.sh:baslat.sh)
sh -n device/baslat.sh
if command -v node >/dev/null; then
  node -e 'new Function(require("fs").readFileSync("app/panel.html","utf8").match(/<script>([\s\S]*)<\/script>/)[1])'
fi

sum() { python3 -c 'import hashlib,sys; print(hashlib.md5(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }
remote=$(on "cd '$REMOTE_DIR' && md5sum panel/*.py panel/panel.html baslat.sh 2>/dev/null || true")
changed=() restart=
for pair in "${FILES[@]}"; do
  src=${pair%%:*} dst=${pair#*:}
  grep -q "^$(sum "$src")  $dst\$" <<<"$remote" && continue
  changed+=("$pair"); case "$dst" in *.py) restart=1;; esac
done
[ ${#changed[@]} -gt 0 ] || { echo "Cihaz guncel."; exit 0; }
printf 'Degisen: %s\n' "${changed[@]%%:*}"; echo "Panel yeniden baslar: ${restart:+evet (kayitta ~20 sn bosluk)}${restart:-hayir}" | sed 's/)1$/)/'
[ -z "$DRY" ] || exit 0

# Geri donus icin calisan surumun tamami tek klasorde durur
on "umask 077; rm -rf '$REMOTE_DIR/onceki' && cp -pr '$REMOTE_DIR/panel' '$REMOTE_DIR/onceki'"
for pair in "${changed[@]}"; do
  src=${pair%%:*} dst=$REMOTE_DIR/${pair#*:}
  on "umask 077; cat > '$dst.yeni'" < "$src"
  on "[ \"\$(md5sum < '$dst.yeni' | cut -d' ' -f1)\" = '$(sum "$src")' ] && chmod 700 '$dst.yeni' && mv '$dst.yeni' '$dst'"
done
[ -n "$restart" ] || { echo "Yuklendi."; exit 0; }

on sh -s -- "$REMOTE_DIR" <<'R'
B=$1
baslat() {
  O=$(cat $B/panel.pid 2>/dev/null); touch $B/durdur; [ -n "$O" ] && kill $O 2>/dev/null
  i=0; while [ -n "$O" ] && [ -d /proc/$O ] && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done
  rm -f $B/durdur; $B/baslat.sh
  i=0; while [ $i -lt 30 ]; do curl -s -m 3 http://127.0.0.1:8090/api/oturum | grep -q giris && return 0; i=$((i+1)); sleep 1; done; return 1
}
if ! baslat; then
  echo "Panel acilmadi, onceki surume donuluyor."; tail -5 $B/panel.log
  rm -rf $B/hatali; mv $B/panel $B/hatali; cp -pr $B/onceki $B/panel; baslat && echo "Onceki surum calisiyor."; exit 1
fi
N=$(python3 -c "import json;print(sum(bool(k.get('aktif')) for k in json.load(open('$B/ayar.json'))['kameralar']))")
i=0; n=0; while [ $i -lt 40 ]; do n=$(find $B/calisma -name '*.ts' -size +0 -newer $B/panel.pid | wc -l); [ $n -ge $N ] && break; i=$((i+1)); sleep 1; done
echo "Yuklendi. Kaydeden kamera: $n/$N"; [ $n -ge $N ]
R
