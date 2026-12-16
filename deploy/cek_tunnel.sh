#!/usr/bin/env bash
#
# cek_tunnel.sh — ukur kapan dan berapa lama tunnel cloudflared kosong.
#
#   bash deploy/cek_tunnel.sh                 # 24 jam terakhir
#   bash deploy/cek_tunnel.sh 72              # 72 jam terakhir
#   sudo bash deploy/cek_tunnel.sh 24 --jalur # + uji jalur WAN ke Cloudflare (mtr, ~1 menit;
#                                             sudo karena mtr -T bisa butuh root)
#
# Hanya membaca: tidak mengubah, me-restart, atau menulis apa pun.
# Kalau bagian riwayat kosong, ulangi dengan sudo (journal butuh grup adm).
#
# KENAPA INI ADA
#
# Error 1033 = Cloudflare tidak menemukan satu pun koneksi tunnel yang hidup.
# Kalau baru sebagian koneksi yang putus, statusnya hanya "Degraded" dan
# pengunjung tidak merasakan apa-apa. Jadi yang perlu diukur adalah JENDELA
# KOSONG: rentang waktu saat semua koneksi putus bersamaan. Jumlah baris
# error di log menyesatkan, karena 40 putus per jam bisa tanpa satu pun 1033,
# sementara satu jendela kosong 5 menit sudah cukup untuk banyak keluhan.
# Penjelasan lengkap: deploy/CLOUDFLARE_TUNNEL.md

set -uo pipefail

JAM=24
JALUR=0
for arg in "$@"; do
    case "$arg" in
        --jalur) JALUR=1 ;;
        -h|--help) sed -n '2,11p' "$0"; exit 0 ;;
        ''|*[!0-9]*) echo "Argumen tidak dikenal: $arg (pilihan: <jam> --jalur)" >&2; exit 1 ;;
        *) JAM="$arg" ;;
    esac
done

SERVICE="${CLOUDFLARED_SERVICE:-cloudflared}"

judul() { echo; echo "== $* =="; }
sembunyikan_token() {
    sed -E 's/(--token[ =])[^ ;]+/\1***/g; s/(TUNNEL_TOKEN=)[^ ;]+/\1***/g'
}
tgl() { date -d "@${1%.*}" '+%d %b %H:%M:%S'; }
durasi() {
    local s="${1%.*}"
    if (( s >= 60 )); then printf '%dm%02ds' $((s / 60)) $((s % 60)); else printf '%ds' "$s"; fi
}

# ─── 1. Versi & pengaturan ───────────────────────────────────────────
judul "1. Versi & pengaturan"
# Versi di disk dan versi yang sedang jalan bisa berbeda: upgrade paket hanya
# mengganti berkasnya, proses lama tetap jalan sampai direstart.
# Berkas yang dijalankan service (path= di ExecStart), bukan yang kebetulan
# pertama di PATH: salinan lama di /usr/local/bin bisa menyesatkan.
BIN="$(systemctl show "$SERVICE" -p ExecStart --value 2>/dev/null | grep -oE 'path=[^ ;]+' | head -1 | cut -d= -f2)"
[[ -x "$BIN" ]] || BIN="$(command -v cloudflared || true)"
VER_DISK=""
[[ -n "$BIN" ]] && VER_DISK="$("$BIN" --version 2>/dev/null | grep -oE '[0-9]{4}\.[0-9]+\.[0-9]+' | head -1)"
VER_JALAN="$(journalctl -u "$SERVICE" -b --no-pager -o cat 2>/dev/null \
    | grep -oE 'Version [0-9]{4}\.[0-9]+\.[0-9]+' | tail -1 | cut -d' ' -f2)"
echo "  versi di disk   : ${VER_DISK:-? (berkas cloudflared tidak ditemukan)}${BIN:+  ($BIN)}"
echo "  versi yang jalan: ${VER_JALAN:-? (log start sudah terotasi)}"

ENV_AKTIF="$(systemctl show "$SERVICE" -p Environment --value 2>/dev/null | sembunyikan_token)"
systemctl show "$SERVICE" -p ActiveState -p ActiveEnterTimestamp -p NRestarts \
    -p Restart -p RestartUSec -p DropInPaths 2>/dev/null | sed 's/^/  /'
echo "  Environment=$ENV_AKTIF"
echo "  ExecStart=$(systemctl show "$SERVICE" -p ExecStart --value 2>/dev/null \
    | sed -E 's/.*argv\[\]=([^;]*);.*/\1/' | sembunyikan_token)"

# cloudflared mencetak sendiri pengaturan yang benar-benar ia baca saat start
# (rahasia sudah disamarkan olehnya). Ini yang berlaku; Environment di atas
# baru berlaku setelah restart berikutnya.
STARTLOG="$(journalctl -u "$SERVICE" -b --no-pager -o cat 2>/dev/null \
    | grep -E 'Initial protocol|Environmental variables' | tail -2)"
[[ -n "$STARTLOG" ]] && sed 's/^/  start terakhir: /' <<<"$STARTLOG"

# 0 = drop-in belum dipasang, 1 = dipasang tapi proses belum direstart,
# 2 = berlaku.
DROPIN=0
if grep -q 'TUNNEL_RETRIES=' <<<"$ENV_AKTIF"; then
    DROPIN=1
    # Log start sudah terotasi = tidak bisa dipastikan; jangan menuduh belum restart.
    if [[ -z "$STARTLOG" ]] || grep -q 'TUNNEL_RETRIES:' <<<"$STARTLOG"; then DROPIN=2; fi
fi

# ─── 2. Status sekarang ──────────────────────────────────────────────
judul "2. Status sekarang"
READY=""
ADDR=""
for p in 20241 20242 20243 20244 20245; do
    r="$(curl -s --max-time 2 "http://127.0.0.1:$p/ready" 2>/dev/null)"
    if grep -q readyConnections <<<"$r"; then READY="$r"; ADDR="127.0.0.1:$p"; break; fi
done
if [[ -z "$READY" ]]; then
    # Versi lama memakai port acak; alamatnya ada di log start.
    ADDR="$(journalctl -u "$SERVICE" -b --no-pager -o cat 2>/dev/null \
        | grep -oE 'Starting metrics server on [^ ]+' | tail -1 \
        | sed -E 's/^Starting metrics server on //; s#/metrics$##')"
    [[ -n "$ADDR" ]] && READY="$(curl -s --max-time 2 "http://$ADDR/ready" 2>/dev/null)"
fi
if [[ -n "$READY" ]]; then
    SIAP="$(grep -oE '"readyConnections":[0-9]+' <<<"$READY" | cut -d: -f2)"
    echo "  Koneksi siap: ${SIAP:-?} (metrics $ADDR)"
    if [[ "${SIAP:-0}" -eq 0 ]]; then
        echo "  [!] SEKARANG KOSONG: setiap pengunjung FASOP dari internet mendapat error 1033."
    fi
else
    echo "  Endpoint /ready tidak terjangkau (cloudflared mati, atau metrics dimatikan)."
fi

# ─── 3. Riwayat ──────────────────────────────────────────────────────
judul "3. Riwayat $JAM jam terakhir"

Z="$(date +%z)"
OFF=$(( (10#${Z:1:2} * 3600 + 10#${Z:3:2} * 60) * ${Z:0:1}1 ))

HASIL="$(journalctl -u "$SERVICE" --since "-${JAM}h" --no-pager -o short-unix 2>/dev/null | awk -v off="$OFF" -v sekarang="$(date +%s)" '
function idx_of() {
    if (match($0, /connIndex=[0-9]+/)) return substr($0, RSTART + 10, RLENGTH - 10)
    return ""
}
function jam_ke(t) { return int((t + off) / 3600) }
function semua_putus(  k) { for (k in up) up[k] = 0; nup = 0 }
function catat_jendela(t, berlangsung,   d, j) {
    d = t - mulai
    nw++
    printf "W %d %d %d %d\n", mulai, d, sebab_restart, berlangsung
    total += d
    if (d > maxd) maxd = d
    if (d < 10) b10++; else if (d < 30) b30++; else if (d < 60) b60++; else if (d < 300) b300++; else blebih++
    j = jam_ke(mulai); jn[j]++; jk[j] += d; adajam[j] = 1
}
function cek(t) {
    if (nup <= 0 && !kosong) { kosong = 1; mulai = t; sebab_restart = 0 }
    else if (nup > 0 && kosong) { kosong = 0; catat_jendela(t, 0) }
}
BEGIN {
    # Log dibaca dari tengah jalan, jadi keadaan awal tidak diketahui.
    # Anggap keempat koneksi HA hidup; start proses mengosongkannya lagi.
    for (i = 0; i < 4; i++) up[i] = 1
    nup = 4
}
{ t = $1 + 0; if (awal == "") awal = t; akhir = t }

# Baris systemd tentang unit ini: proses berhenti / mati.
$3 ~ /^systemd\[/ {
    if ($0 ~ /Stopping|Main process exited|Failed with result|Killing process/) {
        semua_putus(); cek(t); if (kosong) sebab_restart = 1
    }
    next
}

/Initial protocol/ { restart++; semua_putus(); cek(t); if (kosong) sebab_restart = 1; next }

# QUIC gagal lalu jatuh ke HTTP/2 untuk satu koneksi (mode auto).
/Switching to fallback protocol/ { fallback++; next }

/Registered tunnel connection/ {
    i = idx_of(); reg++
    if (i != "") {
        if (!(i in up) || !up[i]) { up[i] = 1; nup++ }
        if (i in turun) {
            rd = t - turun[i]; nrd++; sumrd += rd
            if (rd > maxrd) maxrd = rd
            if (rd > 30) rd30++
            delete turun[i]
        }
        delete selesai[i]
    }
    if (match($0, /ip=[0-9.]+/)) edgeip = substr($0, RSTART + 3, RLENGTH - 3)
    if (match($0, /protocol=[a-z0-9]+/)) proto[substr($0, RSTART + 9, RLENGTH - 9)]++
    cek(t); next
}

# Satu kejadian putus menulis beberapa baris berurutan ("Lost connection with
# the edge", "Serve tunnel error", "Retrying connection", lalu "Connection
# terminated" dari supervisor), dan tidak selalu lengkap. Yang dihitung adalah
# PERPINDAHAN koneksi dari hidup ke putus, bukan jumlah barisnya.
/Serve tunnel error|Lost connection with the edge|Connection terminated|Unregistered tunnel connection/ {
    i = idx_of()
    if ($0 ~ /Serve tunnel error/ && match($0, /error="[^"]*"/)) {
        e = substr($0, RSTART + 7, RLENGTH - 8)
        gsub(/[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+(:[0-9]+)?/, "IP", e)
        err[e]++
    }
    if (i == "") { cek(t); next }
    # Berhenti normal saat restart, bukan putus: "Unregistered tunnel
    # connection", atau "Connection terminated" TANPA error= (yang dicetak
    # proses lama saat systemctl restart).
    normal = ($0 ~ /Unregistered tunnel connection/ || ($0 ~ /Connection terminated/ && $0 !~ /error=/))
    if ((i in up) && up[i]) {
        up[i] = 0; nup--
        # Lama sambung ulang hanya diukur untuk putus sungguhan; tersambung
        # lagi setelah restart sudah tercatat sebagai jendela kosong.
        if (!normal) { turun[i] = t; putus++; jp[jam_ke(t)]++; adajam[jam_ke(t)] = 1 }
        cek(t)
        if (kosong && normal) sebab_restart = 1
        if ($0 ~ /Connection terminated/) selesai[i] = 1
        next
    } else if ($0 ~ /Serve tunnel error/ && (i in selesai)) {
        # Sudah putus dan sudah melewati satu putaran tunggu supervisor:
        # ini percobaan sambung ulang yang gagal.
        gagal++
    }
    if ($0 ~ /Connection terminated/) selesai[i] = 1
    cek(t); next
}

END {
    if (awal == "") exit
    # Jendela yang belum tertutup berlangsung sampai SEKARANG, bukan sampai
    # baris log terakhir: tunnel yang kosong biasanya justru diam.
    if (kosong) catat_jendela((sekarang > akhir ? sekarang : akhir), 1)
    printf "S awal %d\nS akhir %d\nS putus %d\nS gagal %d\nS restart %d\nS reg %d\n", awal, akhir, putus, gagal, restart, reg
    printf "S fallback %d\n", fallback
    for (p in proto) printf "P %s %d\n", p, proto[p]
    printf "S kosong_n %d\nS kosong_total %d\nS kosong_max %d\n", nw, total, maxd
    printf "S b10 %d\nS b30 %d\nS b60 %d\nS b300 %d\nS blebih %d\n", b10, b30, b60, b300, blebih
    printf "S rd_n %d\nS rd_avg %d\nS rd_max %d\nS rd_30 %d\n", nrd, (nrd ? sumrd / nrd : 0), maxrd, rd30
    if (edgeip != "") printf "S edgeip %s\n", edgeip
    for (j in adajam) printf "H %d %d %d %d\n", j, jp[j], jn[j], jk[j]
    for (e in err) printf "E %d\t%s\n", err[e], e
}')"

nilai() { awk -v k="$1" '$1 == "S" && $2 == k { print $3 }' <<<"$HASIL"; }

if [[ -z "$HASIL" ]] || [[ -z "$(nilai awal)" ]]; then
    echo "  Tidak ada log cloudflared dalam $JAM jam terakhir."
    echo "  Ulangi dengan sudo, atau periksa nama service (CLOUDFLARED_SERVICE=...)."
else
    AWAL="$(nilai awal)"; AKHIR="$(nilai akhir)"
    PUTUS="$(nilai putus)"; KOSONG_N="$(nilai kosong_n)"; KOSONG_TOT="$(nilai kosong_total)"
    # Dibagi rentang yang diminta, bukan rentang baris log: tunnel yang sehat
    # jarang menulis log, jadi rentang barisnya pendek dan angkanya membengkak.
    PER_JAM=$(( PUTUS / JAM ))
    echo "  Log dari $(tgl "$AWAL") s.d. $(tgl "$AKHIR")"
    echo
    printf "  %-24s: %s kali (~%s/jam; tunnel sehat < 1/jam)\n" "Koneksi putus" "$PUTUS" "$PER_JAM"
    printf "  %-24s: %s\n" "Percobaan sambung gagal" "$(nilai gagal)"
    printf "  %-24s: %s kali\n" "Proses cloudflared start" "$(nilai restart)"
    PROTO="$(awk '$1 == "P" { printf "%s%s %s", sep, $2, $3; sep = ", " }' <<<"$HASIL")"
    FALLBACK="$(nilai fallback)"
    printf "  %-24s: %s%s\n" "Protokol saat tersambung" "${PROTO:-(tidak ada sambungan baru)}" \
        "$( (( ${FALLBACK:-0} > 0 )) && echo " (jatuh dari QUIC ke HTTP/2: $FALLBACK kali)")"
    printf "  %-24s: rata-rata %s, terlama %s, >30 detik: %s dari %s\n" "Lama sambung ulang" \
        "$(durasi "$(nilai rd_avg)")" "$(durasi "$(nilai rd_max)")" "$(nilai rd_30)" "$(nilai rd_n)"
    echo
    echo "  JENDELA KOSONG (semua koneksi putus = pengunjung mendapat 1033):"
    echo "    $KOSONG_N kali, total $(durasi "$KOSONG_TOT"), terlama $(durasi "$(nilai kosong_max)")"
    echo "    <10 dtk: $(nilai b10)   10-30 dtk: $(nilai b30)   30-60 dtk: $(nilai b60)   1-5 mnt: $(nilai b300)   >5 mnt: $(nilai blebih)"

    if (( KOSONG_N > 0 )); then
        echo
        echo "  Jendela kosong terlama:"
        grep '^W ' <<<"$HASIL" | sort -k3,3nr | head -15 | while read -r _ mulai d restart berlangsung; do
            ket=""
            (( restart )) && ket=" (ada stop/restart cloudflared)"
            (( berlangsung )) && ket="$ket (MASIH BERLANGSUNG)"
            printf "    %s  %8s%s\n" "$(tgl "$mulai")" "$(durasi "$d")" "$ket"
        done
    fi

    if grep -q '^H ' <<<"$HASIL"; then
        echo
        echo "  Per jam (hanya jam yang ada kejadiannya):"
        echo "    jam              putus  kosong  lama kosong"
        grep '^H ' <<<"$HASIL" | sort -k2,2n | while read -r _ j p n k; do
            printf "    %-15s %6d %7d %12s\n" "$(date -d "@$(( j * 3600 - OFF ))" '+%d %b %H:00')" "$p" "$n" "$(durasi "$k")"
        done
    fi

    if grep -q '^E ' <<<"$HASIL"; then
        echo
        echo "  Penyebab putus terbanyak (pesan error cloudflared):"
        grep '^E ' <<<"$HASIL" | cut -c3- | sort -t$'\t' -k1,1nr | head -6 \
            | awk -F'\t' '{ printf "    %5d  %s\n", $1, substr($2, 1, 110) }'
    fi
fi

# ─── 4. Jalur WAN (opsional) ─────────────────────────────────────────
STARLINK=""
if (( JALUR )); then
    judul "4. Jalur WAN ke edge Cloudflare (TCP 7844)"
    EDGE="$(nilai edgeip 2>/dev/null)"
    EDGE="${EDGE:-198.41.200.193}"
    if ! command -v mtr >/dev/null; then
        echo "  mtr belum terpasang: sudo apt install -y mtr-tiny"
    else
        echo "  mtr -T -P 7844 -c 60 ke $EDGE (sekitar 1 menit)..."
        MTR="$(mtr -T -P 7844 -c 60 -r -w "$EDGE" 2>&1)"
        sed 's/^/  /' <<<"$MTR"
        if grep -qi starlink <<<"$MTR"; then
            STARLINK=1
            echo
            echo "  [!] Jalur tunnel MASIH lewat Starlink."
        else
            STARLINK=0
        fi
    fi
fi

# ─── Kesimpulan ──────────────────────────────────────────────────────
judul "Kesimpulan"
if [[ -n "$VER_DISK" && -n "$VER_JALAN" && "$VER_DISK" != "$VER_JALAN" ]]; then
    echo "- Berkas cloudflared sudah $VER_DISK, tapi proses yang jalan masih $VER_JALAN."
    echo "  Versi baru berlaku setelah restart: sudo systemctl restart cloudflared"
fi
# Cloudflare hanya mendukung versi yang umurnya kurang dari setahun dari rilis
# terbaru. Nomor versinya tahun.bulan.patch, jadi umurnya bisa dihitung.
VER="${VER_JALAN:-$VER_DISK}"
if [[ -n "$VER" ]]; then
    VTH="${VER%%.*}"; VBL="${VER#*.}"; VBL="${VBL%%.*}"
    UMUR=$(( ($(date +%Y) - VTH) * 12 + 10#$(date +%m) - VBL ))
    if (( UMUR > 12 )); then
        echo "- cloudflared $VER sudah berumur ~$UMUR bulan, di luar masa dukungan Cloudflare"
        echo "  (kurang dari setahun). Cara upgrade ada di deploy/CLOUDFLARE_TUNNEL.md."
    fi
fi
if (( DROPIN == 0 )); then
    echo "- Drop-in FASOP belum dipasang (TUNNEL_RETRIES tidak ada di Environment)."
    echo "  Jeda sambung ulang masih bawaan, bisa sampai acak 5 menit. Pasang:"
    echo "    sudo bash deploy/setup_cloudflared.sh --restart"
elif (( DROPIN == 1 )); then
    echo "- Drop-in sudah dipasang, tapi cloudflared belum direstart sejak itu, jadi belum berlaku:"
    echo "    sudo bash deploy/setup_cloudflared.sh --restart"
fi
if [[ -n "${PUTUS:-}" ]] && (( PER_JAM >= 5 )); then
    echo "- Koneksi putus ~${PER_JAM}/jam. Itu masalah jalur WAN, bukan cloudflared;"
    echo "  drop-in mengurangi 1033, tidak menghentikan putusnya."
    echo "  Langkah FortiGate ada di deploy/CLOUDFLARE_TUNNEL.md."
fi
# Jendela kosong > 1 menit yang bukan karena restart: kalau drop-in sudah
# berlaku, jeda cloudflared paling lama ~22 detik, jadi sisanya berarti WAN
# memang mati selama itu. Tanpa drop-in, jeda bawaan bisa jadi penyebabnya.
PANJANG="$(grep '^W ' <<<"$HASIL" | awk '$3 > 60 && $4 == 0 { n++ } END { print n + 0 }')"
if (( PANJANG > 0 )); then
    if (( DROPIN == 2 )); then
        echo "- $PANJANG jendela kosong > 1 menit padahal drop-in berlaku. Jeda cloudflared sendiri"
        echo "  paling lama ~22 detik, jadi WAN masih bermasalah selama sebagian besar jendela itu."
        echo "  Cocokkan jamnya dengan event log SD-WAN di FortiGate."
    else
        echo "- $PANJANG jendela kosong > 1 menit. Sebagian besar kemungkinan jeda sambung ulang"
        echo "  bawaan cloudflared, bukan lamanya WAN mati; pasang drop-in lalu ukur ulang."
    fi
fi
if [[ "$STARLINK" == 1 ]]; then
    echo "- Trafik tunnel masih lewat Starlink: aturan SD-WAN untuk port 7844 belum berlaku."
fi
# Hanya QUIC yang tahan reset NAT di wan2 (16 Des 2026). Koneksi HTTP/2
# berarti QUIC ditolak lagi atau dimatikan, dan putus-sambung akan kembali.
N_QUIC="$(awk '$1 == "P" && $2 == "quic" { print $3 }' <<<"$HASIL")"
N_H2="$(awk '$1 == "P" && $2 == "http2" { print $3 }' <<<"$HASIL")"
if (( ${N_H2:-0} > 0 )); then
    if (( ${N_QUIC:-0} > 0 )); then
        echo "- $N_H2 sambungan memakai HTTP/2, $N_QUIC QUIC. Koneksi HTTP/2 kembali rentan reset NAT;"
        echo "  kalau terus terjadi, pertimbangkan TUNNEL_TRANSPORT_PROTOCOL=quic (tanpa fallback)."
    else
        echo "- Semua sambungan memakai HTTP/2, padahal hanya QUIC yang tahan reset NAT di wan2. Periksa:"
        echo "  policy 48 FortiGate masih di atas policy 7, ExecStart tanpa --protocol http2,"
        echo "  dan TUNNEL_TRANSPORT_PROTOCOL=auto di Environment (bagian 1 di atas)."
    fi
fi
if [[ -n "${KOSONG_N:-}" ]] && (( KOSONG_N == 0 )); then
    echo "- Tidak ada jendela kosong dalam rentang ini: tidak ada 1033 dari sisi tunnel."
    echo "  Kalau pengguna tetap melihat 1033, catat jam persisnya lalu ulangi dengan rentang itu."
fi
if [[ "$(nilai restart 2>/dev/null)" =~ ^[0-9]+$ ]] && (( $(nilai restart) > 1 )); then
    echo "- cloudflared start $(nilai restart) kali. Setiap restart = beberapa detik 1033;"
    echo "  cari penyebabnya: journalctl -u $SERVICE --since '-${JAM}h' | grep -E 'systemd|Initial protocol'"
fi
echo
echo "Patokan sehat: putus < 1/jam, jendela kosong 0."
