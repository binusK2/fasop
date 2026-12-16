#!/usr/bin/env bash
#
# setup_cloudflared.sh — pasang drop-in systemd cloudflared milik FASOP.
#
#   sudo bash deploy/setup_cloudflared.sh            # pasang/perbarui, belum direstart
#   sudo bash deploy/setup_cloudflared.sh --restart  # pasang lalu restart cloudflared
#
# Idempotent: kalau drop-in di server sudah sama dengan
# deploy/cloudflared-fasop.conf, tidak ada yang ditulis ulang.
#
# Nama service bukan "cloudflared"? Jalankan dengan
#   sudo CLOUDFLARED_SERVICE=<nama> bash deploy/setup_cloudflared.sh
#
# KENAPA INI ADA
#
# Error 1033 di browser berarti Cloudflare menerima permintaan, tapi tunnel
# tidak punya satu pun koneksi aktif ke server FASOP. Penyebab utamanya NAT
# provider di atas link wan2 yang melupakan sesi TCP saat link tersendat;
# QUIC (TUNNEL_TRANSPORT_PROTOCOL=auto) tahan terhadapnya, asal policy 48
# FortiGate tetap ada. Yang mengubah putus jadi 1033 adalah jeda menyambung ulang
# bawaan cloudflared: naik sampai acak 5 menit selama koneksi putus beruntun,
# walaupun jaringannya sudah pulih, sehingga koneksi yang putus bergantian
# menumpuk sampai keempatnya kosong. Drop-in ini memangkas jeda itu tanpa
# menyentuh ExecStart.
# Penjelasan lengkap: deploy/CLOUDFLARE_TUNNEL.md

set -euo pipefail

SERVICE="${CLOUDFLARED_SERVICE:-cloudflared}"
RESTART=0
for arg in "$@"; do
    case "$arg" in
        --restart) RESTART=1 ;;
        -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
        *) echo "Argumen tidak dikenal: $arg (pilihan: --restart)" >&2; exit 1 ;;
    esac
done

if [[ $EUID -ne 0 ]]; then
    echo "Jalankan dengan sudo: sudo bash $0 $*" >&2
    exit 1
fi

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUMBER="$PROJECT_ROOT/deploy/cloudflared-fasop.conf"
TUJUAN_DIR="/etc/systemd/system/${SERVICE}.service.d"
TUJUAN="$TUJUAN_DIR/fasop.conf"

if ! systemctl cat "${SERVICE}.service" >/dev/null 2>&1; then
    echo "Unit ${SERVICE}.service tidak ditemukan. Unit cloudflared yang ada:" >&2
    systemctl list-unit-files --no-legend | grep -i cloudflared >&2 || echo "  (tidak ada)" >&2
    echo "Ulangi dengan CLOUDFLARED_SERVICE=<nama tanpa .service>." >&2
    exit 1
fi

# Token tunnel tidak boleh tercetak di layar atau log mana pun.
sembunyikan_token() {
    sed -E 's/(--token[ =])[^ ;]+/\1***/g; s/(TUNNEL_TOKEN=)[^ ;]+/\1***/g'
}

echo "Service : ${SERVICE}.service"
echo "Drop-in : $TUJUAN"
echo

BERUBAH=0
if [[ -f "$TUJUAN" ]] && cmp -s "$SUMBER" "$TUJUAN"; then
    echo "  [skip] drop-in sudah sama dengan deploy/cloudflared-fasop.conf"
else
    mkdir -p "$TUJUAN_DIR"
    install -m 0644 "$SUMBER" "$TUJUAN"
    echo "  [+] drop-in dipasang"
    BERUBAH=1
fi
systemctl daemon-reload

# Argumen di ExecStart mengalahkan variabel lingkungan. Kalau ada yang
# bertentangan, drop-in diam-diam tidak berpengaruh, jadi sebutkan di sini.
EXEC="$(systemctl show "$SERVICE" -p ExecStart --value | sembunyikan_token)"
if grep -qE -- '--retries' <<<"$EXEC"; then
    echo
    echo "  [!] ExecStart sudah memuat --retries; nilai itu yang berlaku, bukan TUNNEL_RETRIES."
    echo "      Hapus dari ExecStart supaya drop-in ini berlaku."
fi
if grep -qE -- '--protocol[ =](http2|h2mux)' <<<"$EXEC"; then
    echo
    echo "  [!] ExecStart memaksa --protocol http2; itu mengalahkan TUNNEL_TRANSPORT_PROTOCOL=auto,"
    echo "      jadi tunnel tidak pernah mencoba QUIC. Hapus dari unit utamanya:"
    echo "        sed -i -E 's/ --protocol[ =](http2|h2mux)//' \"\$(systemctl show $SERVICE -p FragmentPath --value)\""
    echo "      lalu jalankan ulang skrip ini dengan --restart."
fi
# Drop-in lain yang menimpa ExecStart, mis. sisa uji QUIC 16 Des 2026
# (zz-uji-quic.conf). Dibaca SETELAH fasop.conf, jadi isinya yang menang.
for lain in "$TUJUAN_DIR"/*.conf; do
    [[ -f "$lain" && "$lain" != "$TUJUAN" ]] || continue
    if grep -q '^ExecStart=' "$lain"; then
        echo
        echo "  [!] $lain menimpa ExecStart; setelan di sana yang berlaku, bukan hanya fasop.conf."
        echo "      Kalau itu sisa uji, hapus: rm $lain"
    fi
done
if grep -qE -- '--edge-ip-version[ =](6|auto)' <<<"$EXEC"; then
    echo
    echo "  [!] ExecStart memaksa --edge-ip-version 6/auto; itu mengalahkan TUNNEL_EDGE_IP_VERSION=4."
fi

echo
echo "Nilai yang dipakai systemd sekarang:"
systemctl show "$SERVICE" -p Restart -p RestartUSec -p StartLimitIntervalUSec -p Environment \
    | sembunyikan_token | sed 's/^/  /'

# Alamat metrics cloudflared dibaca dari log start terakhirnya. Versi baru
# memakai localhost:20241..20245; versi lama memakai port acak.
alamat_metrics() {
    journalctl -u "$SERVICE" --since "${1:--1d}" --no-pager -o cat 2>/dev/null \
        | grep -oE 'Starting metrics server on [^ ]+' | tail -1 \
        | sed -E 's/^Starting metrics server on //; s#/metrics$##'
}

koneksi_siap() {
    local addr="$1"
    [[ -n "$addr" ]] || return 1
    curl -s --max-time 3 "http://$addr/ready" | grep -oE '"readyConnections":[0-9]+' | cut -d: -f2
}

echo
if (( RESTART )); then
    echo "Restart ${SERVICE}... FASOP dari internet tidak bisa dibuka (error 1033)"
    echo "selama cloudflared mati, biasanya beberapa detik."
    MULAI="$(date '+%Y-%m-%d %H:%M:%S')"
    systemctl restart "$SERVICE"
    ADDR=""
    for _ in $(seq 1 30); do
        sleep 1
        [[ -n "$ADDR" ]] || ADDR="$(alamat_metrics "$MULAI" || true)"
        SIAP="$(koneksi_siap "$ADDR" || true)"
        if [[ -n "${SIAP:-}" && "$SIAP" -gt 0 ]]; then
            echo "  [ok] $SIAP koneksi tunnel tersambung (metrics $ADDR)."
            break
        fi
    done
    if [[ -z "${SIAP:-}" || "${SIAP:-0}" -eq 0 ]]; then
        echo "  [!] Setelah 30 detik belum ada koneksi siap. Lihat:"
        echo "      journalctl -u $SERVICE --since '$MULAI' --no-pager | tail -50"
    fi
    echo
    echo "Variabel yang benar-benar terbaca cloudflared (dicetak cloudflared sendiri):"
    journalctl -u "$SERVICE" --since "$MULAI" --no-pager -o cat 2>/dev/null \
        | grep -E 'Environmental variables|Initial protocol' | tail -2 | sed 's/^/  /' \
        || true
elif (( BERUBAH )); then
    echo "Restart=/StartLimit sudah berlaku. TUNNEL_* baru berlaku setelah cloudflared"
    echo "direstart. Restart memutus FASOP dari internet beberapa detik, jadi pilih"
    echo "waktu sepi lalu jalankan:"
    echo "  sudo bash deploy/setup_cloudflared.sh --restart"
else
    echo "Tidak ada perubahan."
fi

echo
echo "Ukur hasilnya setelah beberapa jam: bash deploy/cek_tunnel.sh 24"
