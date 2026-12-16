# Cloudflare Tunnel (cloudflared) — Error 1033 & Putus-Sambung

Semua akses FASOP dari internet (aplikasi utama dan `media.` untuk WHIP/WHEP)
lewat satu tunnel `cloudflared` di server. Kalau tunnel kosong, seluruh FASOP
tidak bisa dibuka dari luar kantor. Akses lewat IP internal tidak terpengaruh.

## Membaca gejalanya

| Yang terlihat | Artinya |
|---|---|
| **Error 1033** di browser | Cloudflare menerima permintaan, tapi tunnel **tidak punya satu pun koneksi hidup**. Masalahnya di antara server dan Cloudflare, bukan di Django/nginx. |
| Tunnel **Degraded** di dashboard Zero Trust | Sebagian dari 4 koneksi putus. Halaman masih bisa dibuka, tapi permintaan yang sedang lewat koneksi yang putus gagal sebagai Bad Gateway. |
| **502 Bad Gateway** halaman Cloudflare | Tiga kemungkinan, bedakan lewat `journalctl -u cloudflared`:<br>1. Koneksi tunnel putus saat permintaan sedang lewat: log `failed to serve incoming request` bersama `connection with edge closed`. Kalau sering, biasanya berlanjut jadi 1033 (16 Des 2026).<br>2. cloudflared tidak bisa menghubungi nginx: log `Unable to reach the origin service`.<br>3. Tunnel yang sama dijalankan juga di mesin lain yang tidak punya FASOP, sehingga sebagian pengunjung diarahkan ke sana. Gejalanya 502 berselang-seling tanpa jejak di log server FASOP. Tab **Connectors** tunnel `fasop-tunnel` di dashboard harus hanya berisi server FASOP. |
| **502** halaman nginx, atau **504** | nginx menjawab, tapi gunicorn di belakangnya tidak. Periksa service FASOP, bukan tunnel. |

Jadi yang menentukan 1033 bukan berapa kali koneksi putus, melainkan berapa
kali **keempatnya putus bersamaan**, dan berapa lama sampai salah satu tersambung lagi.

## Keadaan sekarang (16 Des 2026)

- **Penyebab:** NAT provider di atas `wan2` kehilangan pemetaan port
  saat link tersendat, lalu edge Cloudflare me-reset setiap koneksi TCP yang
  datang dari port yang tidak dikenalnya. Bukti dan jalan pencariannya ada di
  "Penyebab" di bawah.
- **Perbaikan yang dipakai: QUIC.** `deploy/cloudflared-fasop.conf` memasang
  `TUNNEL_TRANSPORT_PROTOCOL=auto`. QUIC mengenali koneksi lewat connection ID,
  bukan alamat dan port, jadi tidak ikut putus saat port NAT berganti. Sejak
  16:37 WITA putus-sambung yang terasa di FASOP jauh berkurang.
- **Syaratnya di FortiGate: policy 48 "dmz to cloudflare tunnel"**
  (`vlan-dmz-30` → 198.41.192.0/24 + 198.41.200.0/24, TCP/UDP 7844, tanpa UTM)
  harus tetap di atas policy 7 "from vlan to internet". UTM policy 7 menolak
  setiap jabat tangan QUIC (`tls: no application protocol`). Kalau policy 48
  dihapus atau turun urutannya, tunnel diam-diam jatuh ke HTTP/2 dan
  putus-sambung kembali. `cek_tunnel.sh` menandainya ("Semua sambungan
  memakai HTTP/2"). Isi kolom komentar policy 48 di FortiGate supaya tidak
  dihapus orang yang tidak tahu gunanya.
- **Drop-in yang sama memangkas jeda sambung ulang** (`TUNNEL_RETRIES=1`),
  supaya putus yang masih tersisa tidak menumpuk jadi 1033.
- **NAT provider `wan2` sendiri tidak berubah.** IP publik statis tanpa CGNAT tetap
  perbaikan paling bersih, tapi berarti mengubah kontrak, jadi tidak dikejar
  sekarang.

## Penyebab (diukur 14–16 Des 2026)

- Koneksi tunnel putus **~40 kali per jam** (tunnel sehat: < 1/jam), ke semua
  IP edge di dua region. Jadi masalahnya bukan satu server Cloudflare.
- Kadang **keempatnya putus dalam rentang beberapa detik** (00:57:47, 01:23:30
  WITA). Itulah momen 1033.
- Ada `connection reset by peer` di tengah jabat tangan TLS. RST semacam itu
  biasanya dikirim perangkat di tengah jalan (firewall/ISP), bukan oleh Cloudflare.
- `mtr -T -P 7844` dari server: hop 2 bergantian antara link terestrial dan
  `customer...starlinkisp.net`, latensi terburuk 3–4,5 detik, 5,8% paket hilang
  di tujuan. **SD-WAN FortiGate membagi koneksi tunnel ke beberapa ISP, salah satunya Starlink.**
- **16 Des 2026: kuota Starlink sudah habis dan bandwidth-nya dibatasi**
  (keterangan pengguna; speedtest lewat jalur itu ±0,3 Mbit/s). SD-WAN
  `virtual-wan-link` berisi beberapa ISP lain selain Starlink. Koneksi tunnel
  yang ditaruh SD-WAN di Starlink tersendat sampai diputus edge, dan health-check
  SLA di link yang tercekik mudah naik-turun sehingga sesi dipindah antar-member.
  Sore harinya tunnel terlihat keluar lewat link lain dan tetap putus; lihat
  butir 16 Des 15:16 dan "Dua dugaan mekanisme" di bawah.
- Restart (14 Des 08:55) tidak mengubah polanya, begitu pula upgrade
  2026.3.0 → 2026.12.0 (16 Des 11:03:50): kurang dari 3 menit kemudian
  keempat koneksi putus lagi dalam 5 detik (11:06:24–11:06:29, semuanya
  `connection with edge closed`) dan dashboard Cloudflare sempat "Down".
  Prosesnya sendiri sehat (tidak restart, jabat tangan selalu berhasil), dan
  saat diperiksa sesudahnya internet, TCP 7844, dan nginx semuanya normal.
  Keempat koneksi itu menuju empat alamat edge berbeda di dua lokasi (CGK dan
  SIN), jadi yang memutus semuanya sekaligus ada di jalur lokal: FortiGate,
  perpindahan link SD-WAN, atau link WAN yang sesaat putus. Cocokkan jamnya
  dengan event log SD-WAN.
- **15 Des 2026 lebih parah:** 11 kali putus dalam 5 menit setelah restart
  14:33:33 (setara ±130/jam), semuanya `connection with edge closed`, dan dua
  kali tunnel kosong (lihat tabel di bawah).
- **16 Des 15:16–15:23 WITA: tunnel sudah tidak lewat Starlink, tapi tetap putus.**
  - Session list FortiGate menunjukkan keempat koneksi tunnel FASOP keluar lewat
    member `wan2` (SOURCE-NAT alamat privat `wan2`).
  - Tunnel server DMZ lain juga lewat member itu: n8n 30.111, Grafana 30.110,
    dan 30.117. Starlink Mini `port7` hanya dipakai
    satu laptop Wi-Fi pada saat itu.
  - Meski begitu tunnel FASOP tetap putus ±25 kali dalam 30 menit.
  - Tunnel n8n (`fasop-2-docker`, mesin lain dan tunnel lain) putus di detik
    yang sama, 07:19:03Z dan 07:20:52Z. Tunnel itu bahkan kosong sama sekali
    07:21:14–07:23:29Z karena belum memakai drop-in.
  - Dua mesin dan dua tunnel yang putus bersamaan berarti pemutusnya ada di
    **jalur bersama**: link `wan2`, atau FortiGate sendiri. Alamat `wan2`
    privat, jadi masih ada NAT lain di atas FortiGate yang tidak terlihat dari
    sana.
  - `tracepath` ke edge menunjukkan PMTU 1500, dan putus serentak antar-mesin
    memang bukan pola masalah MTU.
- **Log SD-WAN FortiAnalyzer, 16 Des 14:32–15:31 WITA** (health-check `Google`, ping):
  - `port7` mati 32 kali dalam satu jam, total 768 detik, terlama 89 detik.
    `wan2` hanya mati sekali, 8 detik.
  - Member SD-WAN menurut `diagnose sys sdwan member` (16 Des 15:39):

    | Member | Interface | Alamat | Prioritas | Bobot | Catatan |
    |---|---|---|---|---|---|
    | 1 | `port2` | privat | 2 | 40 | health-check **mati** (100% loss) |
    | 2 | `wan2` | privat, NAT provider di atasnya | 1 | 50 | SOURCE-NAT semua tunnel DMZ; **satu-satunya link hidup** |
    | 4 | `port11` | publik | 3 | 10 | **Starlink** ber-IP publik (tempat port forward masuk); kuota habis, health-check **mati** |

  - `port7` adalah **Starlink Mini yang baru dipasang** 16 Des
    (keterangan pengguna), dan dialah member 5 di log: ia keluar SLA dalam
    1 detik setelah `port7` mati (15 dari 32 kali). Log menunjukkannya masih
    member sampai 15:31:26, tapi di `diagnose sys sdwan member` dan
    `health-check` sekitar 15:39–15:41 ia sudah tidak ada. Jadi ia dikeluarkan
    dari SD-WAN di antara kedua jam itu.
  - Catatan konfigurasi: `port3` juga ber-IP di 192.168.1.0/24, subnet yang sama
    dengan `port7`. FortiGate hanya mengizinkan itu kalau `allow-subnet-overlap`
    dinyalakan. Jalur ke gateway Starlink Mini jadi ambigu, dan
    ini perlu dicek sebagai kemungkinan penyebab `port7` naik-turun.
  - Putusnya tunnel bertepatan dengan **member 2 keluar SLA**, bukan dengan
    `port7` mati. Contohnya 14:40:13 member 2 keluar SLA, dan pukul 14:40:14
    permintaan pertama sudah gagal. Sebaliknya, pada 14:43–14:52 `port7` mati tiga
    kali sementara member 2 tetap dalam SLA, dan tunnel tidak putus sekali pun.
    Putus 15:19:00, 15:20:45, dan 15:20:55 semuanya jatuh di jendela terpanjang
    member 2 di luar SLA (15:18:27–15:21:20). Masing-masing terjadi ±30 detik
    setelah perubahan status member: member 2 keluar SLA 15:18:27, dan `port7`
    mati 15:20:14.
  - Dalam satu jam itu member 2 keluar SLA 57 kali (total 23 menit, terlama
    173 detik). Kedua member sama-sama di luar SLA 43 kali, total 15,5 menit.
  - Pada 15:28–15:39, `diagnose sys sdwan intf-sla-log wan2` mencatat pemakaian
    `wan2` 15–37 Mbit/s turun dan 2,6–6,3 Mbit/s naik. Kapasitas kontraknya
    belum diketahui.
- **`diagnose sys sdwan sla-log Google 2`, 16 Des 15:31–15:41** (`wan2`, probe
  tiap 0,5 detik, angka loss dihitung atas jendela ±50 detik). Normalnya latensi
  52,6 ms, jitter < 0,5 ms, dan loss 0%. Dalam 10 menit itu ada:
  - 15:31:53–15:32:17: sekitar sepertiga probe hilang selama ±25 detik (loss
    naik ke 16%), latensi sampai 90 ms, jitter 32 ms. Log SD-WAN mencatat
    member 2 keluar SLA pada 15:31:57;
  - 15:35:35–15:35:50: latensi naik rata dari 59 ke 103 ms tanpa loss, lalu turun
    lagi. Ini pola antrean yang mengisi, artinya link penuh sesaat;
  - 15:36:50–15:37:10: jitter sampai 22 ms;
  - 15:38:12–15:38:36: loss naik ke 6%, latensi 70 ms, jitter 22 ms.

  `wan2` tidak pernah putus total dalam 10 menit itu, tapi ia kini memikul
  seluruh kantor sendirian (`port2` mati, kuota Starlink `port11` habis), dan
  setiap beberapa menit penuh atau kehilangan paket.
- **Dua dugaan mekanisme, belum diputuskan:**
  1. `wan2` sendiri yang memutus koneksi: penuh atau loss sampai edge menutup
     koneksinya.
  2. SD-WAN **memindahkan sesi tunnel antar-member** setiap status SLA berubah
     (`wan2` ↔ Starlink Mini). IP sumbernya berganti di tengah koneksi, dan
     koneksi TCP yang IP-nya berubah pasti putus. Pola ±30 detik setelah
     perubahan status member di atas cocok dengan ini, begitu pula catatan
     14 Des (mtr: hop 2 bergantian antara link terestrial dan Starlink).

  Uji pembedanya: sejak `port7` dikeluarkan, tidak ada lagi member lain yang
  hidup, jadi pemindahan sesi tidak mungkin terjadi.
- **Hasil uji (journal 15:30–15:48): dugaan 2 gugur.**
  - Tunnel tetap putus setelah `port7` keluar dari SD-WAN (paling lambat
    15:39): satu koneksi pada 15:40:46, tiga koneksi pada 15:48:07–15:48:19.
  - Putusnya terjadi **di detik yang sama** dengan awal loss `wan2`, bukan
    ±30 detik sesudahnya: 15:31:54 (loss mulai 15:31:53) dan 15:38:11 (loss
    mulai 15:38:12). Koneksi TCP tidak mati dalam satu detik hanya karena
    sebagian paket hilang.
  - Yang 15:40:46 terjadi saat ping `wan2` bersih: 52,6 ms, jitter 0,2 ms,
    loss 0%.
  - Jadi koneksinya **diputus** di jalur `wan2`, tidak sekadar terganggu
    lossnya. Calon terkuat adalah NAT di atas `wan2` (alamat `wan2` privat,
    berarti provider melakukan NAT lagi) yang kehilangan state sesi atau
    berganti alamat. Biasanya hanya sebagian dari empat koneksi yang putus.
    Itu cocok dengan NAT berpool banyak alamat atau jalur provider yang
    dibagi per sesi, tapi belum dibuktikan. Uji RST/FIN di bagian Mengukur
    menunjukkan siapa yang menutup koneksinya.
  - Drop-in bekerja: sambung ulang 8–15 detik. Dalam 18 menit itu hanya satu
    jendela kosong (1033), 15:30:47–15:31:02.
- **Uji RST/FIN + ping + IP publik, 16 Des 15:54–16:04: koneksinya di-RST oleh
  edge Cloudflare.**
  - 16:00:10–16:00:36: ping ke 1.1.1.1 hilang 8 kali dalam ±25 detik, dan satu
    `curl` gagal. IP publik sebelum dan sesudahnya tetap sama.
  - 16:00:12–16:00:16: keempat koneksi tunnel menerima **RST dari edge**
    (`In ... 198.41.x.x.7844 > 192.168.30.50: Flags [R.]`). Keempatnya ke
    empat server edge berbeda di dua region, semuanya dalam 4 detik, dan tunnel
    kosong (1033) sampai tersambung ulang. Tidak ada FIN/RST dari server
    lebih dulu.
  - Empat server Cloudflare berbeda tidak me-reset koneksi bersamaan atas
    kemauan sendiri. Edge mengirim RST saat menerima paket untuk koneksi yang
    tidak dikenalnya, yaitu ketika paket koneksi lama tiba-tiba datang dari
    alamat atau **port** lain. IP publiknya tetap, jadi yang berubah adalah
    pemetaan port NAT. **State NAT hilang saat link `wan2` tersendat.**
  - NAT-nya ada dua lapis: FortiGate (192.168.30.50 → alamat privat `wan2`)
    dan provider (alamat privat `wan2` → IP publik). FortiGate hanya membuang rutenya
    kalau health-check `wan2` dinyatakan mati, dan itu terjadi sekali dalam
    satu jam (8 detik) sementara tunnel putus puluhan kali. Jadi calon utamanya
    **NAT provider**. Untuk memastikan, lihat log SD-WAN 16:00:05–16:00:40:
    kalau `wan2` tidak berubah jadi `dead`, FortiGate tidak menyentuh rutenya.

## Kenapa 1033-nya bisa berlangsung menit-an

Ini temuan tambahan, dari membaca kode sumber cloudflared
(`supervisor/tunnel.go`, `supervisor/supervisor.go`, `retry/backoffhandler.go`).
Setiap koneksi yang putus menunggu **dua kali** sebelum dicoba lagi:

| Lapis | Jeda (acak, mulai dari 0) | Plafon |
|---|---|---|
| per koneksi | 0–2, 0–4, 0–8 … detik | 2^`retries` detik |
| supervisor | 0–20, 0–40, 0–80 … detik | 10 × 2^`retries` detik |

Hitungan supervisor baru kembali ke awal setelah **semua** koneksi tersambung
dan bertahan selama masa tenggang acak. Selama WAN goyang, hitungannya terus
naik. Dengan bawaan `--retries 5`, plafonnya **320 detik**.

Log produksi 15 Des 2026 menunjukkan bagaimana jeda ini sendiri menghasilkan
1033 (proses cloudflared baru, dinyalakan 14:33:33):

| Waktu | Kejadian |
|---|---|
| 14:34:20, 14:34:43 | koneksi 2 dan 1 putus, kembali dalam **5 dan 3 detik** |
| 14:34:54 | koneksi 2 putus lagi; baru kembali 14:35:54 (**60 detik**) |
| 14:35:07, 14:35:17 | koneksi 3 dan 1 putus; kembali setelah 49 dan 43 detik |
| 14:35:38 | koneksi 0, yang terakhir, putus → **tunnel kosong, 1033** |
| 14:35:53–14:36:00 | keempatnya tersambung bersamaan (penunggu supervisor berbunyi) |
| 14:37:22–14:38:39 | pola yang sama terulang; tunnel kosong lagi sejak 14:38:39 |

Dua hal penting dari log itu:

- **Koneksi putus bergantian, bukan bersamaan.** 1033 terjadi karena koneksi
  yang putus tidak segera kembali, lalu menumpuk sampai yang terakhir ikut putus.
- **Tidak satu pun percobaan sambung ulang yang gagal.** Begitu cloudflared
  mencoba, jaringannya ada. Jendela kosong 15 detik itu sepenuhnya waktu tunggu,
  bukan waktu WAN mati. Dengan jeda pendek, koneksi pertama sudah kembali jauh
  sebelum koneksi terakhir putus.

Dengan `--retries 1`, jedanya acak 0–2 detik per koneksi + 0–20 detik di
supervisor, dan tidak naik lagi. Koneksi tetap dicoba tanpa batas: semua versi
sejak 2022.10 memakai `retryForever` untuk koneksi HA (sudah dicek di
sumbernya). Biayanya hanya 4 jabat tangan TLS tiap ~20 detik selama WAN
benar-benar mati.

## Perbaikan di server: memperpendek 1033

```bash
sudo bash deploy/setup_cloudflared.sh --restart
```

Skrip ini memasang `deploy/cloudflared-fasop.conf` sebagai drop-in
`/etc/systemd/system/cloudflared.service.d/fasop.conf`:

- `TUNNEL_RETRIES=1`: plafon jeda di atas.
- `TUNNEL_EDGE_IP_VERSION=4`: tetap lewat IPv4. Bawaannya berubah dari `4` ke
  `auto` sejak 2026.5.0, sedangkan aturan SD-WAN FortiGate di bawah hanya
  mencakup alamat IPv4 edge Cloudflare. Lihat "Upgrade cloudflared".
- `TUNNEL_TRANSPORT_PROTOCOL=auto`: QUIC lebih dulu, HTTP/2 hanya kalau QUIC
  gagal. QUIC tahan reset NAT di `wan2`; syaratnya policy 48 FortiGate (lihat
  "Keadaan sekarang"). Pada 14–16 Des nilainya `http2`, karena QUIC ditolak UTM
  policy 7 sebelum penyebab itu ditemukan.
- `Restart=always`, `RestartSec=2s`, `StartLimitIntervalSec=0`: proses yang mati
  langsung dinyalakan lagi, dan systemd tidak pernah menyerah.

`--restart` memutus FASOP dari internet beberapa detik, jadi pilih waktu sepi.
Tanpa `--restart`, drop-in sudah terpasang tapi `TUNNEL_*` baru berlaku saat
cloudflared start berikutnya.

Kenapa drop-in, bukan menyunting `ExecStart`: `cloudflared service install`
menulis ulang unit utamanya, dan pada unit hasil `--token` baris itu memuat
token tunnel. (Di server FASOP, `ExecStart` memakai
`--config /etc/cloudflared/config.yml`. Sampai 16 Des di sana juga tertulis
`--protocol http2`, yang harus dihapus supaya QUIC dipakai; lihat "Memasang
QUIC secara permanen".) Variabel lingkungan mengalahkan `config.yml`, tapi
kalah oleh argumen `ExecStart`. Skrip memperingatkan kalau `ExecStart` memuat
`--retries` atau `--protocol http2`, dan kalau ada drop-in lain yang menimpa
`ExecStart`.

**Ini mengurangi 1033, tidak menghentikan putusnya.** Karena koneksi putus
bergantian, jeda pendek seharusnya mencegah sebagian besar jendela kosong. Tapi
setiap kali satu koneksi putus, request yang sedang lewat di koneksi itu tetap
gagal (`Incoming request ended abruptly` di log 14:38:26), jadi pengguna tetap
sesekali gagal memuat halaman sampai jalur WAN diperbaiki.

## Upgrade cloudflared

Rilis terbaru saat ditulis: **2026.12.0** (3 Des 2026); daftar lengkapnya di
https://github.com/cloudflare/cloudflared/releases. `ExecStart` memakai
`--no-autoupdate`, jadi cloudflared tidak pernah memperbarui dirinya sendiri.
Cloudflare hanya mendukung versi yang umurnya kurang dari setahun dari rilis
terbaru, dan `cek_tunnel.sh` memperingatkan versi yang lebih tua dari itu.

Server FASOP: **2026.12.0** sejak 16 Des 2026 11:03:50 WITA, dari `.deb`
GitHub (tidak ada repo apt), amd64. Sebelumnya 2026.3.0; berkas lamanya
disimpan di `/root/cloudflared-2026.3.0` untuk rollback. Setelah restart,
keempat koneksi tersambung dalam 3 detik lewat IPv4 dengan HTTP/2. Server punya
alamat IPv6 Tailscale tapi tanpa rute IPv6 ke internet, jadi `auto` tetap
memakai IPv4. Upgrade ini tidak menghentikan putus: koneksi sudah putus lagi
kurang dari 3 menit setelahnya (lihat "Penyebab").

**Satu perubahan bawaan yang terasa di sini:** sejak 2026.5.0 (TUN-10383),
`--edge-ip-version` berubah dari `4` ke `auto`. Dengan `auto`, cloudflared
memakai IPv6 lebih dulu kalau server punya alamat IPv6 global, dan baru pindah
ke IPv4 setelah IPv6 gagal. Aturan SD-WAN untuk tunnel hanya mencakup alamat
IPv4, jadi drop-in FASOP mengunci `TUNNEL_EDGE_IP_VERSION=4`. Kalau upgrade
dilakukan sebelum drop-in terpasang, cek dulu apakah server punya rute IPv6 ke
internet:

```bash
ip -6 route get 2606:4700:a0::1    # salah satu alamat IPv6 edge Cloudflare
```

`Network is unreachable` berarti `auto` tetap memakai IPv4 dan tidak ada yang
berubah: cloudflared mengurutkan alamat edge dengan aturan RFC 6724 milik Go
(`net.LookupIP`), yang menaruh tujuan tak terjangkau di urutan terakhir, dan
hanya berpindah keluarga alamat kalau yang utama IPv6. Jangan menilai dari
`ip -6 addr show scope global` saja: server FASOP punya alamat IPv6 Tailscale
(`fd7a:115c:a1e0::/48`, jaringan privat Tailscale) yang tercantum "scope
global" padahal tidak bisa dipakai ke internet.

Upgrade belum tentu mengurangi putus, karena `connection with edge closed`
datang dari jalur WAN. Jalankan `cek_tunnel.sh` sebelum dan sesudahnya pada jam
yang sebanding, supaya hasilnya bisa dibandingkan.

1. Catat versi dan cara pasangnya. Pakai `/usr/bin/cloudflared`, berkas yang
   dijalankan service, bukan `cloudflared` di PATH:
   ```bash
   /usr/bin/cloudflared --version
   apt-cache policy cloudflared      # menyebut pkg.cloudflare.com = dari repo Cloudflare
   dpkg --print-architecture         # amd64 / arm64
   ```
2. Simpan berkas lama untuk rollback:
   ```bash
   V=$(/usr/bin/cloudflared --version | grep -oE '[0-9]{4}\.[0-9]+\.[0-9]+' | head -1)
   sudo cp -p /usr/bin/cloudflared /root/cloudflared-$V
   ```
3. Pasang versi baru. Pilih satu sesuai langkah 1:
   ```bash
   # dari repo Cloudflare
   sudo apt-get update && sudo apt-get install --only-upgrade cloudflared

   # selain itu: .deb resmi dari GitHub (ganti amd64 sesuai arsitektur)
   curl -fL -o /tmp/cloudflared.deb \
     https://github.com/cloudflare/cloudflared/releases/download/2026.12.0/cloudflared-linux-amd64.deb
   sudo dpkg -i /tmp/cloudflared.deb
   ```
   Paketnya ±20 MB. Mengunduh tidak memutus tunnel, tapi di link yang sedang
   jenuh ia ikut berebut bandwidth dan bisa makan beberapa menit (±9 menit pada
   0,3 Mbit/s), jadi unduh juga di waktu sepi.

   Paket resmi hanya berisi berkas `/usr/bin/cloudflared` dan man page (dicek di
   `Makefile` dan `postinst.sh` cloudflared). Ia tidak membawa unit systemd dan
   tidak me-restart apa pun, jadi `cloudflared.service`, drop-in FASOP, dan
   `config.yml` tidak tersentuh. `cloudflared update` tidak bisa dipakai di sini:
   ia menolak jalan kalau cloudflared dipasang lewat paket.
4. Jalankan versi baru. Restart memutus FASOP dari internet beberapa detik, jadi
   pilih waktu sepi. Kalau drop-in baru dipasang, cukup satu restart untuk
   keduanya.
   ```bash
   sudo systemctl restart cloudflared
   journalctl -u cloudflared --since "-2min" --no-pager | grep -E "Version|Initial protocol|Registered tunnel"
   ```
   Harus muncul `Version 2026.12.0`, `Initial protocol quic`, dan empat baris
   `Registered tunnel connection`. Tanpa restart, proses lama tetap jalan dengan
   versi lama; `cek_tunnel.sh` menandai keadaan ini.

Rollback, kalau versi baru bermasalah:

```bash
sudo cp -p /root/cloudflared-<versi-lama> /usr/bin/cloudflared
sudo systemctl restart cloudflared
```

Kalau dipasang dari repo apt, `apt-get upgrade` berikutnya akan menaikkannya
lagi; tahan dengan `sudo apt-mark hold cloudflared` selama masalahnya diselidiki.

## Perbaikan di FortiGate: menghentikan putusnya

Untuk tim jaringan. Server FASOP adalah 192.168.30.50 di `vlan-dmz-30`. Lihat
juga catatan port forward di `DEPLOY_CHECKLIST.md`.

**Peta link WAN** (16 Des 15:40, lihat tabel di bagian Penyebab):
- member 1 `port2`: health-check mati, 100% loss;
- member 2 `wan2` (alamat privat, NAT provider di atasnya): jalur semua tunnel
  DMZ, dan saat ini **satu-satunya link yang hidup**;
- member 4 `port11`: Starlink ber-IP publik, kuota habis, health-check mati;
- `port7`: Starlink Mini, baru dipasang 16 Des. Sempat
  menjadi member 5, lalu dikeluarkan dari SD-WAN antara 15:31 dan 15:39.

Selama `port2` mati dan kuota `port11` habis, **tidak ada link lain untuk
memindahkan tunnel**. Seluruh kantor menumpang di `wan2`. Starlink tidak
dipakai untuk tunnel: link-nya sering naik-turun, dan IP sumbernya berbeda
dari `wan2`.

**16 Des 15:48: pemindahan antar-link bukan penyebab utamanya.** Tunnel tetap
putus walaupun hanya `wan2` yang hidup (lihat "Hasil uji" di bagian Penyebab).
Langkah 1 tetap dipasang supaya tunnel tidak terlempar ke Starlink saat link itu
dimasukkan lagi. Tapi yang menghentikan putusnya ada di jalur `wan2` sendiri.

**Yang perlu diselidiki tim jaringan:**

- **provider `wan2`** (bahan eskalasi di bawah). Minta IP publik langsung
  untuk `wan2`: tanpa NAT di atas FortiGate, tidak ada state sesi yang bisa
  hilang di sana;
- kenapa `port2` mati: link-nya putus, atau memang jaringan internal tanpa
  akses internet yang tidak seharusnya ada di health-check. Kalau
  ia link internet yang bisa dipulihkan, kantor punya link terestrial kedua;
- `port3` satu subnet dengan Starlink Mini `port7` (192.168.1.0/24). Jalur ke
  gateway Starlink Mini jadi ambigu; pisahkan
  subnetnya sebelum `port7` dimasukkan lagi ke SD-WAN;
- kapasitas kontrak `wan2` dibanding pemakaian 15–37 Mbit/s turun dan
  2,6–6,3 Mbit/s naik, dan apakah link itu penuh saat latensinya naik
  (sla-log 15:35:35, bagian Penyebab);
- kenapa member keluar SLA: loss, latensi, atau jitter. Riwayat sekitar 10 menit
  terakhir ada di `diagnose sys sdwan sla-log Google <nomor member>`, jadi
  jalankan sesaat setelah tunnel putus. `diagnose sys sdwan health-check`
  menampilkan keadaan semua member saat ini. Perintah lain,
  `diagnose sys sdwan intf-sla-log <interface>`, hanya mencatat pemakaian
  bandwidth per 10 detik, bukan kualitasnya;
- apakah NAT di atas `wan2` (alamatnya privat) membuang sesi atau berganti IP
  publik tiap beberapa menit. Uji `ping` + IP publik di bagian Mengukur
  membedakannya.

**Bahan eskalasi ke provider `wan2`** (alamat link, IP publik, dan daftar jam
kejadian) sengaja tidak disimpan di sini, karena repo ini publik. Buktinya
dirangkum di bagian Penyebab: uji 16 Des 16:00:10–16:00:36, ping hilang lalu
keempat koneksi TCP ke empat server edge berbeda di-RST dalam 4 detik,
sementara IP publiknya tetap. Permintaannya: periksa state NAT/CGNAT di sisi
provider, atau IP publik statis tanpa CGNAT.

**Lihat dulu tunnel sedang lewat link mana.** Speedtest yang bagus tidak
membuktikan apa pun tentang tunnel: SD-WAN membagi trafik per sesi, jadi
speedtest dan keempat koneksi tunnel bisa keluar lewat link berbeda. Pada 16 Des
satu speedtest di kantor mendapat 0,3 Mbit/s dan speedtest berikutnya 35/50
Mbit/s, sementara tunnel tetap putus. Di CLI FortiGate:
```
get system session list | grep 7844
```
CLI FortiOS hanya menerima **satu** `| grep` per perintah, dan pola tanpa tanda
kutip; dua grep berantai hanya mencetak bantuan `Usage: grep`. Ambil baris yang
SOURCE-nya `192.168.30.50` dan DESTINATION-nya berakhiran `:7844`.
Normalnya ada 4 baris, satu per koneksi tunnel. Kolom `SOURCE-NAT` adalah IP
publik yang dipakai koneksi itu, dan IP itulah yang menunjukkan link-nya. Kalau
ada koneksi yang keluar lewat IP publik Starlink, itulah penyebabnya. Kalau
keempatnya lewat link terestrial dan tetap putus, cari penyebabnya di event log
SD-WAN atau di IPS (langkah 2–3).

0. **Selama kuota Starlink habis, keluarkan Starlink dari pembagian beban.**
   Jadikan cadangan saja (prioritas terendah, hanya dipakai kalau semua link
   lain mati) atau nonaktifkan member-nya sampai kuota pulih. Ini langkah
   tercepat dan menolong semua layanan di kantor, bukan hanya FASOP. Starlink
   Mini `port7` diperlakukan sama: masukkan lagi ke SD-WAN hanya setelah aturan
   langkah 1 terpasang, supaya tunnel tidak ikut terlempar ke sana.
1. **Kunci trafik tunnel ke link terestrial.** Buat aturan SD-WAN
   (*Network → SD-WAN → SD-WAN Rules*) di **atas** aturan load-balance mana pun:
   - Source: 192.168.30.50/32
   - Destination: 198.41.192.0/24 dan 198.41.200.0/24 (edge Cloudflare Tunnel, region1 & region2)
   - Protocol semua: QUIC memakai UDP, HTTP/2 memakai TCP. Alamat tujuannya
     sudah khusus edge Cloudflare Tunnel, jadi port tidak perlu dibatasi.
   - Strategi **Manual**, `wan2` (member 2) di urutan pertama. Link lain hanya
     dipakai kalau `wan2` mati, bukan setiap kali ia keluar SLA. Jangan pakai
     **Best Quality** atau **Lowest Cost (SLA)** untuk aturan ini: keduanya
     memindahkan sesi setiap kali status SLA berubah, dan koneksi tunnel yang IP
     sumbernya berganti pasti putus (dugaan 2 di bagian Penyebab).
   - Source boleh seluruh `vlan-dmz-30` (192.168.30.0/24), supaya tunnel n8n,
     Grafana, dan 30.117 ikut terkunci.

   Sketsa CLI (FortiOS 7.x). Sesuaikan nama objek dan nomor member hasil `show system sdwan`:
   ```
   config firewall address
       edit "srv-fasop"
           set subnet 192.168.30.50 255.255.255.255
       next
       edit "cf-tunnel-r1"
           set subnet 198.41.192.0 255.255.255.0
       next
       edit "cf-tunnel-r2"
           set subnet 198.41.200.0 255.255.255.0
       next
   end
   config system sdwan
       config service
           edit 0
               set name "cloudflared-fasop"
               set mode manual
               set src "srv-fasop"
               set dst "cf-tunnel-r1" "cf-tunnel-r2"
               set priority-members 2
           next
       end
   end
   ```
   Pindahkan aturan itu ke urutan teratas (`move <id> before <id>`).
2. **Keluarkan tujuan itu dari IPS, Application Control, dan SSL inspection.**
   RST di tengah jabat tangan TLS adalah gejala khas pemeriksaan semacam itu.
   Sudah dilakukan 16 Des 2026 lewat policy 48 "dmz to cloudflare tunnel",
   dan itulah yang membuka QUIC (lihat "Kalau jalur WAN tidak bisa
   diperbaiki").
3. **Cocokkan jam jendela kosong** dari `cek_tunnel.sh` (di bawah) dengan
   event log SD-WAN (perubahan status member/SLA) dan forward traffic log ke
   198.41.192.0/24 dan 198.41.200.0/24 port 7844.
4. **Restart cloudflared setelah aturannya berlaku**, supaya keempat koneksi
   dibuka ulang lewat link yang benar. Koneksi lama tetap di jalur lamanya sampai putus.

## Mengukur

```bash
bash deploy/cek_tunnel.sh 24            # 24 jam terakhir (pakai sudo kalau riwayatnya kosong)
sudo bash deploy/cek_tunnel.sh 24 --jalur   # + mtr ke edge, deteksi Starlink (~1 menit)
```

Skrip ini hanya membaca. Isinya:

- versi di disk dan versi yang sedang jalan (beda = belum direstart setelah
  upgrade), serta pengaturan yang benar-benar dibaca cloudflared saat start;
- jumlah koneksi siap saat ini (endpoint metrics `/ready`);
- **jendela kosong**: kapan semua koneksi putus bersamaan, berapa lama, dan
  apakah karena restart. Ini daftar jam saat pengunjung mendapat 1033;
- putus per jam, lama sambung ulang, dan pesan error terbanyak;
- protokol tiap sambungan dan berapa kali QUIC jatuh ke HTTP/2. Semuanya
  seharusnya `quic`; `http2` berarti QUIC ditolak lagi (periksa policy 48);
- dengan `--jalur`: apakah jalurnya masih lewat Starlink.

Patokan: **putus < 1/jam, jendela kosong 0**. Bandingkan hasil sebelum dan
sesudah tiap perbaikan dengan rentang jam yang sama.

### Jalur bersama, atau khusus server FASOP?

Bandingkan dengan tunnel lain yang keluar lewat jaringan yang sama, misalnya
tunnel n8n di 30.111 (Docker):

```bash
docker logs --since 40m cloudflared-n8n 2>&1 | grep -E "connection with edge closed|Registered tunnel"
```

Jam di log Docker memakai UTC (`Z`); journal server FASOP mencetak keduanya.
Kalau putusnya di detik yang sama dengan tunnel FASOP, pemutusnya ada di jalur
bersama (link WAN, NAT di atas FortiGate, atau FortiGate sendiri), dan server
maupun cloudflared FASOP tidak bersalah. Hasil 16 Des: putus di detik yang sama.

### Link yang putus, atau hanya sesi TCP yang dibuang?

Jalankan di server FASOP sebagai root, biarkan terminalnya terbuka 10 menit:

```bash
timeout 600 tcpdump -ni any -tttt 'tcp port 7844 and tcp[tcpflags] & (tcp-rst|tcp-fin) != 0' > /tmp/rst.log 2>&1 &
ping -O -i 1 -w 600 1.1.1.1 | while read -r l; do echo "$(date +%T) $l"; done > /tmp/ping.log 2>&1 &
for i in $(seq 120); do echo "$(date +%T) $(curl -s -m 4 https://1.1.1.1/cdn-cgi/trace | grep '^ip=' || echo GAGAL)"; sleep 5; done > /tmp/ip.log 2>&1 &
```

Setelah 10 menit, cocokkan dengan jam putus tunnel:

```bash
cat /tmp/rst.log                                               # siapa yang menutup koneksi
grep -E "no answer|Unreachable" /tmp/ping.log | head -20      # ping yang hilang
awk '$2 != p { print; p = $2 }' /tmp/ip.log                    # IP publik, hanya saat berganti
journalctl -u cloudflared --since "-11min" --no-pager | grep "connection with edge closed"
```

| Hasil di jam putus | Artinya |
|---|---|
| ping hilang beberapa detik | link-nya benar-benar putus sesaat |
| ping mulus, IP publik berganti | NAT di atas FortiGate berganti alamat, sehingga semua koneksi TCP lama mati |
| ping mulus, IP tetap | sesi TCP dibuang perangkat di tengah: session flush SD-WAN, IPS, atau tabel NAT penuh |

`/tmp/rst.log` hanya berisi paket RST/FIN port 7844, dan di luar restart
mestinya kosong. Di detik putus:

| Yang terlihat | Artinya |
|---|---|
| RST datang **dari** 198.41.x.x | edge menolak koneksinya. Biasanya karena paket tiba dari alamat atau port NAT yang tidak dikenalnya: NAT di atas `wan2` kehilangan state sesi atau berganti alamat |
| FIN datang dari 198.41.x.x | edge menutup koneksi dengan rapi; cari penyebabnya di sisi Cloudflare (jarang) |
| RST/FIN **dari** 192.168.30.50 lebih dulu, tanpa apa pun dari edge | cloudflared menyerah karena tidak ada jawaban: paketnya hilang diam-diam di jalur |
| kosong sama sekali | tidak ada RST/FIN yang sampai ke server; penutupan terjadi di lapisan HTTP/2 (GOAWAY), bukan TCP |

`tcpdump` biasanya sudah terpasang di Ubuntu server (`apt install tcpdump` kalau belum).

## Kalau jalur WAN tidak bisa diperbaiki

Kasus 16 Des 2026: IP publik statis tanpa CGNAT untuk `wan2`
berarti perubahan kontrak. Tidak ada setelan FortiGate yang bisa membuat NAT
provider berhenti melupakan sesi, jadi pilihannya menghindari NAT itu atau
membuat tunnel tahan terhadapnya. Urutannya dari yang paling murah:

0. **Pastikan FortiGate tidak ikut memutus.** Lihat log SD-WAN pada jam putus
   (mis. 16 Des 16:00:05–16:00:40). Kalau `wan2` sempat `alive->dead`,
   FortiGate membuang satu-satunya rute internet. Selama `wan2` satu-satunya
   link, naikkan `failtime` health-check-nya supaya tersendat beberapa detik
   tidak dianggap mati. Kalau `wan2` tidak pernah `dead` di jam itu, FortiGate
   tidak berperan.
1. **QUIC — dipakai sejak 16 Des 2026.** TCP (HTTP/2) pasti putus begitu
   pemetaan port NAT berubah. QUIC mengenali koneksi lewat *connection ID*,
   bukan alamat dan port, dan memang dirancang tetap hidup saat NAT berganti
   port (RFC 9000 §9).

   **Bukti dari tunnel Grafana** (192.168.30.110, QUIC, lewat `wan2` yang
   sama), log cloudflared-nya 16 Des 07:38–08:05 UTC:
   - Koneksi `connIndex=1` (edge 198.41.200.73) melayani permintaan tanpa
     putus sepanjang jendela itu, termasuk 08:00:12–16 UTC saat keempat
     koneksi HTTP/2 FASOP di-RST edge, dan saat putus FASOP 07:38:11 dan
     07:48:07. Tidak ada satu pun `Connection terminated` untuk koneksi itu.
   - Ledakan `Incoming request ended abruptly: context canceled` di log itu
     adalah permintaan yang dibatalkan browser (panel Grafana membatalkan
     query MSSQL lama saat refresh). Ia juga muncul di jam tanpa putus FASOP,
     jadi bukan tanda tunnel putus.
   - **Masalah lain di sana:** `connIndex=2` dan `3` gagal tersambung ulang
     tiap 2–3 menit dengan `failed to dial to edge with quic: CRYPTO_ERROR
     0x178 (remote): tls: no application protocol`, jadi tunnel Grafana hanya
     punya 2 dari 4 koneksi. Sesekali lolos: hari itu koneksi QUIC Grafana
     tercatat `Registered` 4 kali (04:40, 05:35, 07:11, 08:21 UTC). Versinya
     2026.11.2, jadi bukan karena versi lama.

   **Hasil uji di FASOP, 16 Des 08:25 UTC (16:25 WITA): QUIC ditolak.**
   - Sembilan percobaan QUIC ke sembilan edge berbeda (region1 dan region2)
     gagal semua dengan `tls: no application protocol` yang sama, ±1 detik
     masing-masing.
   - Precheck: `UDP Connectivity ... QUIC connection failed` untuk kedua
     region, `TCP Connectivity ... HTTP/2 connection successful`,
     `suggested_protocol=http2`.
   - `Switching to fallback protocol http2` 11 detik setelah percobaan
     pertama, lalu keempat koneksi `Registered` dengan `protocol=http2`.
     Tunnel tidak mati, tapi dalam mode `auto` sambung ulang bisa membuang
     ±10 detik mencoba QUIC dulu. Karena itu uji ini harus dibatalkan
     (perintah di bawah) sampai penolakannya ditemukan.
   - Dua cloudflared terbaru di dua server ditolak dengan cara yang sama, jadi
     penyebabnya di jalur jaringan, bukan di cloudflared. UDP-nya sampai dan
     ada yang menjawab dengan alert TLS. Itu ciri perangkat yang mengambil alih
     handshake QUIC (proxy atau inspeksi yang hanya mengenal HTTP/3), bukan
     pemblokiran UDP biasa, yang hanya membuat percobaan habis waktu.

   **Mencari siapa yang menolak.** Di FortiGate, cari policy keluar yang
   dipakai tunnel (policy 43 adalah port forward masuk, bukan ini):
   ```
   diagnose sys session filter clear
   diagnose sys session filter dport 7844
   diagnose sys session filter src 192.168.30.110
   diagnose sys session list | grep policy_id
   ```
   Ulangi dengan `src 192.168.30.50` untuk FASOP. Lalu
   `show firewall policy <id>` dan lihat `ssl-ssh-profile`, `ips-sensor`,
   `application-list`. Kalau profil SSL-nya bukan `no-inspection`, lihat
   isinya, satu grep per perintah:
   ```
   show full-configuration firewall ssl-ssh-profile "<nama>" | grep quic
   show full-configuration firewall ssl-ssh-profile "<nama>" | grep inspect-all
   ```
   - `set quic inspect`, atau `inspect-all` selain `disable`: FortiGate
     kemungkinan besar pelakunya. Buat policy khusus di atasnya untuk
     `vlan-dmz-30` ke 198.41.192.0/24 dan 198.41.200.0/24 port 7844 (TCP dan
     UDP), tanpa SSL inspection, IPS, maupun Application Control, lalu ulangi
     uji QUIC.
   - Tidak ada inspeksi sama sekali: penolakannya terjadi di jaringan provider,
     dan QUIC tidak bisa dipakai lewat `wan2`. Lanjut ke pilihan 2 atau 3.

   **Hasil 16 Des:** semua sesi port 7844 dari FASOP (30.50) dan Grafana
   (30.110) lewat **policy 7** "from vlan to internet", policy bersama untuk
   VLAN client, DMZ, dan tamu. Isinya `utm-status enable`,
   `ssl-ssh-profile "certificate-inspection"`, `av-profile "default"`,
   `ips-sensor "high_security"`, `application-list "OFFICE INET"`. Jadi kedua
   tunnel melewati empat lapis pemeriksaan. Cara tercepat memastikan apakah
   salah satunya yang menolak QUIC adalah policy khusus tanpa UTM untuk
   trafik tunnel, di atas policy 7:
   ```
   config firewall address
       edit "cf-tunnel-r1"
           set subnet 198.41.192.0 255.255.255.0
       next
       edit "cf-tunnel-r2"
           set subnet 198.41.200.0 255.255.255.0
       next
   end
   config firewall service custom
       edit "cloudflared-7844"
           set tcp-portrange 7844
           set udp-portrange 7844
       next
   end
   config firewall policy
       edit 0
           set name "dmz to cloudflare tunnel"
           set srcintf "vlan-local"
           set dstintf "virtual-wan-link"
           set action accept
           set srcaddr "vlan-dmz-30 address"
           set dstaddr "cf-tunnel-r1" "cf-tunnel-r2"
           set schedule "always"
           set service "cloudflared-7844"
           set logtraffic all
           set nat enable
       next
   end
   ```
   - Tanpa `utm-status enable`, policy ini tidak memakai SSL inspection, AV,
     IPS, maupun Application Control. Trafik tunnel terenkripsi ujung ke ujung
     ke Cloudflare, jadi keempat pemeriksaan itu memang tidak bisa melihat
     isinya.
   - Policy baru masuk di urutan paling bawah. Pindahkan ke atas policy 7
     (GUI: seret, atau CLI `move <id-baru> before 7`), kalau tidak ia tidak
     pernah terpakai.
   - Sesi lama tetap di policy 7. Restart cloudflared supaya koneksinya dibuka
     ulang, lalu cek dengan `diagnose sys session list | grep policy_id`
     (filter seperti di atas): `policy_id` harus id policy baru.
   - Ulangi uji QUIC. Kalau keempat koneksi `Registered` dengan
     `protocol=quic`, salah satu pemeriksaan di policy 7 pelakunya.
     Policy ini juga menyingkirkan kemungkinan IPS ikut me-reset koneksi
     HTTP/2 (IPS bisa mengirim RST atas nama server); IPS/Application Control
     log di FortiAnalyzer dengan filter `dstport=7844` menjawabnya.

   **Hasil 16 Des 08:37 UTC (16:37 WITA): penyebabnya UTM di policy 7.**
   Policy di atas terpasang sebagai policy 48. Setelah restart, precheck
   melaporkan `UDP Connectivity ... QUIC connection successful` untuk kedua
   region dan `suggested_protocol=quic`, dan keempat koneksi `Registered`
   dengan `protocol=quic` dalam 3 detik. `diagnose sys session list` menunjukkan
   keenam sesi port 7844 FASOP di `policy_id=48`. Pemeriksaan mana dari
   keempatnya (SSL certificate-inspection, AV, IPS, Application Control) yang
   menolak tidak diuji satu per satu. Tunnel Grafana dan n8n otomatis memakai
   policy 48 untuk koneksi barunya.

   Hasilnya langsung terasa: putus-sambung jauh berkurang dibanding HTTP/2
   (±40–50 putus per jam). Pantau dengan `sudo bash deploy/cek_tunnel.sh 24`.
   Baris "Protokol saat tersambung" seharusnya hanya berisi `quic`. Kalau
   muncul `http2`, ada koneksi yang jatuh ke HTTP/2. Kalau itu terus terjadi
   padahal policy 48 utuh, pertimbangkan `TUNNEL_TRANSPORT_PROTOCOL=quic` tanpa
   fallback. Konsekuensinya: kalau QUIC ditolak lagi, tunnel mati total, bukan
   jatuh ke HTTP/2.

   **Memasang QUIC secara permanen.** Uji 16 Des berjalan lewat drop-in
   sementara `zz-uji-quic.conf`, yang menimpa `ExecStart`. Setelah perubahan
   repo ini masuk `main`, pindahkan ke tempat resminya (sebagai root di server
   FASOP):
   ```bash
   cd /home/fasop/fasop && git pull origin main
   sed -i -E 's/ --protocol[ =](http2|h2mux)//' "$(systemctl show cloudflared -p FragmentPath --value)"
   rm -f /etc/systemd/system/cloudflared.service.d/zz-uji-quic.conf
   bash deploy/setup_cloudflared.sh --restart
   journalctl -u cloudflared --since "-2min" --no-pager | grep -E "Initial protocol|Registered tunnel"
   ```
   - Baris `sed` menghapus `--protocol http2` dari unit utama. Argumen
     `ExecStart` mengalahkan drop-in, jadi tanpa langkah ini `auto` dari
     `fasop.conf` tidak pernah berlaku.
   - Hasil yang benar: `Initial protocol quic`, lalu empat baris
     `Registered tunnel connection ... protocol=quic`.
   - Restart memutus FASOP dari internet beberapa detik.

   **Kembali ke HTTP/2**, kalau QUIC suatu saat ditolak lagi dan policy 48
   tidak bisa segera dibetulkan: ubah `TUNNEL_TRANSPORT_PROTOCOL` di
   `deploy/cloudflared-fasop.conf` menjadi `http2`, lalu jalankan
   `setup_cloudflared.sh --restart`. Mode `auto` sebenarnya sudah jatuh ke
   HTTP/2 sendiri, tapi baru setelah ±10 detik per sambungan, jadi langkah ini
   hanya mempercepatnya.

   Uji awalnya, sebagai catatan: drop-in sementara
   `/etc/systemd/system/cloudflared.service.d/zz-uji-quic.conf` berisi
   `Environment=TUNNEL_TRANSPORT_PROTOCOL=auto`, `ExecStart=` kosong, lalu
   `ExecStart=` yang sama dengan unit utama tapi dengan `--protocol auto`.
   Membatalkannya cukup menghapus file itu, `systemctl daemon-reload`, lalu
   restart.
2. **Replica lewat jalur kedua.** Satu tunnel boleh punya lebih dari satu
   connector (replica), dan Cloudflare memakai connector mana pun yang masih
   hidup. Replica di jalur yang sama tidak menolong, karena keduanya putus
   bersamaan. Yang menolong adalah replica yang keluar lewat **link lain**,
   misalnya Starlink Mini `port7`:
   - beri server IP kedua, jalankan replica dengan `--edge-bind-address`
     (`TUNNEL_EDGE_BIND_ADDRESS`) ke IP itu;
   - buat aturan SD-WAN per source IP: IP utama ke `wan2`, IP kedua ke link lain.

   Gangguan `wan2` dan link kedua jarang terjadi bersamaan, jadi tunnel tidak
   pernah kosong (1033 hilang). Permintaan yang sedang lewat koneksi yang putus
   tetap bisa 502, dan sebagian trafik FASOP akan memakai kuota link kedua.
3. **Link kecil ber-IP publik statis, khusus server DMZ.** Ini menghilangkan
   penyebabnya tanpa menyentuh kontrak `wan2`. Pilih paket bisnis dengan IP
   publik statis tanpa CGNAT. Bandwidth-nya tidak perlu besar, karena trafik
   tunnel hanya halaman FASOP dan n8n. Kunci trafik tunnel ke link itu dengan
   aturan SD-WAN Manual (langkah 1 di bagian FortiGate), dengan `wan2` sebagai
   cadangan. `port11` (Starlink ber-IP publik) bisa memegang peran ini kalau
   kuotanya pulih, tapi Starlink sendiri sering naik-turun, jadi ukur dulu
   dengan `cek_tunnel.sh` sebelum dijadikan jalur utama.

## Yang bisa diabaikan di log

- Baris `precheck ...` (sejak 2026.5.0, dicetak sekali saat start) adalah
  uji jalur sebelum tersambung. Normalnya `UDP Connectivity ... QUIC
  connection successful` dan `suggested_protocol=quic`. **Yang ini jangan
  diabaikan:** `QUIC connection failed` berarti QUIC ditolak lagi, biasanya
  karena policy 48 FortiGate hilang atau turun di bawah policy 7. Tunnel tetap
  tersambung lewat HTTP/2, tapi kembali rentan putus.
- `Tunnel connection curve preferences: [X25519MLKEM768 ...]`: informasi
  jabat tangan TLS tiap kali koneksi dibuka, bukan error.

- `ping_group_range` / `ICMP proxy feature is disabled`: fitur ping lewat WARP,
  tidak dipakai FASOP.
- Satu `connection with edge closed` sesekali: wajar, cloudflared menyambung lagi.
  Yang tidak wajar adalah puluhan per jam.
