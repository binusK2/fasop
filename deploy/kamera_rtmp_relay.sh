#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────
# kamera_rtmp_relay.sh — relay siaran KAMERA ACTION (DJI Osmo dkk.) ke sesi
# live FASOP. Dijalankan MediaMTX, BUKAN manual: runOnReady path
# "~^kamera/.+$" di deploy/mediamtx.yml memanggilnya begitu sebuah kamera
# mulai mengirim RTMP ke rtmp://<server>:1935/kamera/<kunci>.
#
# Argumen (diisi MediaMTX / setup_streaming.sh):
#   $1  path MediaMTX kamera   ($MTX_PATH, mis. kamera/3f9a…)
#   $2  port RTSP MediaMTX     ($RTSP_PORT)
#   $3  MEDIAMTX_AUTH_SECRET   (diisi setup_streaming.sh dari .env)
#
# Yang dikerjakan:
#   1. Minta Django membuka (atau melanjutkan) sesi live kamera itu
#      (POST /streaming/webhook/kamera-rtmp/ aksi=mulai) — balasannya
#      stream_key sesi, teks polos.
#   2. Salin video kamera ke path sesi, live-<stream_key>. Dari situ semuanya
#      sama dengan sesi kamera HP: penonton WHEP, Multi View, dan rekaman
#      (runOnReady blok all_others) jalan tanpa aturan khusus.
#      - Video DISALIN (-c:v copy), tidak ditranskode: kamera sudah mengirim
#        H.264, dan rekaman nanti mentranskode sekali lagi.
#      - Audio DITRANSKODE AAC -> Opus: RTMP membawa AAC, sedangkan WebRTC
#        (WHEP) di browser hanya menerima Opus/G711/G722. Tanpa ini penonton
#        mendapat gambar tanpa suara.
#   3. Kirim denyut tiap 10 detik selama salinan berjalan (aksi=denyut) —
#      dasar status "sedang menyiar" sesi. Balasan 410 = sesi sudah
#      diakhiri dari FASOP -> relay berhenti.
#
# Kalau video tidak tampil di browser padahal sesinya terbuka, kemungkinan
# kamera mengirim H.264 dengan B-frame (tidak didukung WebRTC; log MediaMTX
# menyebutnya). Ganti VIDEO_ARGS di bawah ke baris libx264 yang dikomentari.
# ─────────────────────────────────────────────────────────────────────────
set -u

PATH_KAMERA="${1:?path MediaMTX kamera wajib}"
PORT_RTSP="${2:?port RTSP wajib}"
SECRET="${3:?MEDIAMTX_AUTH_SECRET wajib}"

DJANGO="${FASOP_DJANGO_INTERNAL:-http://127.0.0.1:8000}"
WEBHOOK="$DJANGO/streaming/webhook/kamera-rtmp/?key=$SECRET"

VIDEO_ARGS=(-c:v copy)
# VIDEO_ARGS=(-c:v libx264 -preset veryfast -tune zerolatency -profile:v baseline -pix_fmt yuv420p)
AUDIO_ARGS=(-c:a libopus -b:a 64k -ar 48000)

lapor() {
    curl -sS -m 10 -X POST "$WEBHOOK" -H 'Content-Type: application/json' \
        -d "{\"path\":\"$PATH_KAMERA\",\"aksi\":\"$1\"}" "${@:2}"
}

# 1. Buka / lanjutkan sesi.
KUNCI_SESI="$(lapor mulai -f)" || {
    echo "kamera-rtmp: Django menolak $PATH_KAMERA (kamera tidak terdaftar/nonaktif, atau secret salah)" >&2
    exit 1
}
case "$KUNCI_SESI" in
    ''|*[!A-Za-z0-9_-]*)
        echo "kamera-rtmp: balasan Django bukan stream_key yang sah" >&2
        exit 1 ;;
esac

# 2. Salin ke path sesi. Kedua sisi memakai kredensial internal "mtx-internal"
#    — webhook auth Django mengizinkannya membaca kamera/<kunci> dan menulis
#    ke live-<stream_key> sesi rtmp yang masih live.
ffmpeg -nostdin -loglevel warning -rtsp_transport tcp \
    -i "rtsp://mtx-internal:$SECRET@127.0.0.1:$PORT_RTSP/$PATH_KAMERA" \
    -map 0:v:0 -map '0:a:0?' \
    "${VIDEO_ARGS[@]}" "${AUDIO_ARGS[@]}" \
    -f rtsp -rtsp_transport tcp "rtsp://mtx-internal:$SECRET@127.0.0.1:$PORT_RTSP/live-$KUNCI_SESI" &
FF=$!

# MediaMTX menghentikan skrip ini (SIGINT) begitu kamera berhenti mengirim —
# bawa ffmpeg ikut berhenti, jangan ditinggal yatim.
trap 'kill -INT "$FF" 2>/dev/null; wait "$FF" 2>/dev/null; exit 0' INT TERM

# 3. Denyut selama salinan hidup.
while kill -0 "$FF" 2>/dev/null; do
    sleep 10 & wait $!
    kill -0 "$FF" 2>/dev/null || break
    KODE="$(lapor denyut -o /dev/null -w '%{http_code}' 2>/dev/null || true)"
    if [ "$KODE" = "410" ] || [ "$KODE" = "403" ]; then
        echo "kamera-rtmp: sesi $PATH_KAMERA sudah diakhiri/ditolak FASOP ($KODE) — relay berhenti" >&2
        kill -INT "$FF" 2>/dev/null
        break
    fi
done
wait "$FF"
