# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**FASOP** is a production Django 6.0 web application for PT. PLN (Persero) UIP3B Sulawesi. It manages telecommunications and SCADA equipment assets, preventive/corrective maintenance workflows, fault tickets, and real-time power system monitoring (OPSIS).

Tech stack: Django 6.0 + Python 3.12, PostgreSQL (primary), MSSQL via pyodbc (SCADA historian), Bootstrap 5, Chart.js 4 — no Node.js/npm build step.

Live Streaming (`streaming/` app) additionally depends on external, non-pip infrastructure — not installed by `pip install -r requirements.txt`, see "Live Streaming — External Infrastructure" below: **MediaMTX** (media server binary), **coturn** (TURN/STUN server), **ffmpeg** (server-side recording transcode), and (in the FASOP production deployment) **Cloudflare Tunnel** (`cloudflared`) to expose MediaMTX's WebRTC endpoint.

---

## Common Commands

```bash
# Setup
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then fill in values
python manage.py migrate
python manage.py runserver

# After model changes
python manage.py makemigrations
python manage.py migrate

# After static file changes (production)
python manage.py collectstatic --noinput

# OPSIS data collection (normally run as cron, every minute)
python manage.py collect_live   # MW/MVAR from MSSQL → SnapLive
python manage.py collect_freq   # Hz/second from MSSQL → SnapFreq

# Unlock an axes-locked user account
python manage.py axes_reset_user --username <username>

# Run Django tests
python manage.py test

# Production restart
sudo systemctl restart gunicorn && sudo systemctl reload nginx
```

---

## Architecture

### App Structure

Each of the 19 in-house `INSTALLED_APPS` Django apps follows a standard layout (`models.py`, `views.py`, `forms.py`, `urls.py`, `templates/<app>/`). Key apps:

| App | Responsibility |
|---|---|
| `devices/` | Core asset inventory (Device, FiberOptic, SiteLocation), dashboard, wiring diagram editor, device audit trail (DeviceLog/DeviceEvent), single-session + login auditing (`signals.py`) |
| `maintenance/` | Preventive/corrective maintenance, Berita Acara (BA), digital signature workflow, PDF export (WeasyPrint, `pdf_weasy.py`) |
| `gangguan/` | Fault ticket CRUD, status workflow, public status page (token-based, no login) |
| `opsis/` | Real-time power monitoring dashboard, MSSQL historian, data collection cron commands; EWS Defense Scheme (`/opsis/ews/`) — margin nilai ukur realtime terhadap ambang setting rele, peralatan & pemetaan tabel/kolom MSSQL-nya didaftarkan dari Admin (lihat "OPSIS — EWS Defense Scheme") |
| `health_index/` | Equipment health scoring (0–100), computed (not stored) from 9 weighted factors |
| `inspection/` | Inservice inspection for Operator role, plus the daily-results page (`/inspection/harian/`) and its Excel archive — column schema per equipment type lives in `inspection/laporan.py` |
| `gudang/` | Warehouse / spare parts inventory; stock level is computed from `MutasiSparepart`, not a stored field |
| `device_mon/` | Realtime equipment status monitoring — `/device-mon/` is a **rekap of every source on one screen** (see "Device Monitor — Rekap Semua Sumber" below); RTU UP/DOWN via MSSQL (`collect_rtu` cron) at `/device-mon/rtu/`, plus Zabbix host status at `/device-mon/zabbix/<kode>/` — **can be more than one Zabbix server** (`ZabbixInstance`, e.g. "Zabbix Telkom" + "Zabbix Prosis"), see "Device Monitor — Instansi Zabbix" below: pull periodically via Zabbix API (`zabbix_api.py`, cron `sync_zabbix`) + push realtime via webhook (`/device-mon/zabbix/<kode>/webhook/`, per-instance token); `ZabbixHost` optionally linked to `devices.Device`; WhatsApp blast is **opt-in per host** from Admin (`wa_alert` + `wa_min_severity` threshold) — see "Early Warning WhatsApp" below; full setup in `deploy/ZABBIX_INTEGRATION.md`. Both sources live in one app deliberately — "realtime equipment status" belongs together regardless of data source |
| `scada_av/` | SCADA/RTU availability and RCD success rate; wraps the `spectrum7_av/` calculation library |
| `notifikasi/` | In-app notification center (per-user + broadcast); other apps push notifications via `notif_ke_user()` / `notif_ke_am()` helpers |
| `jadwal/` | Monthly preventive-maintenance visit scheduling per location, with HI/age/device-count priority ranking |
| `common_enemy/` | Cross-cutting multi-site issue tickets (SCADA/telkom/prosis), auto-numbered `CE-YYYYMM-XXXX` |
| `dokumentasi/` | Relay setting & wiring-diagram document repository with uploader→checker approval workflow; plus **Tabel Data** (`/dokumentasi/tabel/`) — free-form tables (IP RTU list, settings, …) defined by the user, not by a model per dataset — see "Dokumentasi — Tabel Data" |
| `auditlog/` | Custom (not django-auditlog) superuser audit log; entries are created by explicit `log_action()` calls in views, not signals |
| `streaming/` | Field maintenance live streaming (WebRTC WHIP/WHEP via MediaMTX, `deploy/mediamtx.yml`); Teknisi broadcasts, Teknisi/AM view, only AM can join as Pengawas for 2-way talkback; teknisi's video is recorded (server-side ffmpeg transcode, see below) and pengawas's talkback audio is recorded as a **separate** clip (`LiveSession.talkback_recording_path`) rather than mixed into one file; recordings kept 7 days (`purge_old_recordings` cron). Sesi juga bisa bersumber dari **kamera CCTV Ezviz** atau **kamera action lewat RTMP** (sesinya terbuka otomatis, lihat "Live Streaming — Sumber Kamera Action (RTMP)") alih-alih kamera teknisi, dan semua sesi live bisa ditonton sekaligus di **Multi View** (`/streaming/multi-view/`) — lihat "Live Streaming — Sumber Ezviz & Multi View" |
| `up2bmakassar/` | Kinerja SCADATEL (`/kinerja-scadatel/`) — availability harian titik Telemetering/Telesignal, log RC, dan SOE log, dibaca **read-only** dari OFDB (`dbup2bmakasar` di MSSQL, `ofdb.py`); lihat "Kinerja SCADATEL — OFDB" di bawah |
| `kwh_meter/` | **kWh Meter** (`/kwh-meter/`) — sistem aset yang sengaja TERPISAH dari Peralatan (`devices.Device`): dashboard aset sendiri, daftar/CRUD meter, foto peralatan, pemilik aset (pilihan dari site admin), dan input pembacaan stand (**sementara disembunyikan**, `KWH_PEMBACAAN_AKTIF`). Lokasi memakai master `devices.SiteLocation` lewat FK. Dipakai role **Meter** (hanya app ini) serta Teknisi & superuser (menu tambahan di bagian Peralatan) — lihat "kWh Meter — Sistem Aset Terpisah" |
| `panel/` | **Panel** (`/panel/`, menu di bagian Peralatan) — catatan pelengkap panel: untuk peralatan apa, merk/type, Asset ID, lokasi. **Sengaja bukan `devices.Device`**: tidak dihitung sebagai aset dan tidak punya pemeliharaan, inspeksi, maupun Health Index; jangan menyambungkannya ke sana tanpa diminta. Lihat = semua yang login, ubah = `require_can_edit`, hapus = soft delete |
| `p2p/` | **Point to Point SCADA** (`/p2p-scada/`, menu di bagian Dokumentasi) — commissioning point-to-point per gardu induk: satu P2P berisi lembar formulir baku FR.01–FR.04 OPS.09 (TM / TSS / TSD / RCD) per bay, diisi di layar yang meniru formulir kertas dan diekspor ke Excel dengan format baku yang sama, plus PDF dan TTD digital Pengawas UP2B — lihat "Point to Point SCADA" |
| `lm_scada/` | **LM SCADA** (`/lm-scada/`, menu di bagian Lead Measure) — dua formulir mandiri yang dipilih saat membuat LM baru: **LM BASIC** (kesiapan bay SCADA per gardu induk: Validitas TSD, Akurasi TM, Rekaman Kontrol PMT per bay) dan **Corrective LM** (penelusuran satu sinyal, bisa merujuk LM BASIC asalnya); format layar dan Excel mengikuti draft baku, plus PDF dan TTD digital per formulir (pelaksana yang dipilih → Asisten Manager) — lihat "LM SCADA — Lead Measure" |
| `lead_measure/` | **Lead Measure per bidang** (`/lead-measure/`, menu di bagian Lead Measure bersama LM SCADA) — **Dashboard LM** (progress, grafik kumulatif, per ULTG, rekap bulan/semester, target per LM per tahun) terpisah dari halaman data **LM Telekomunikasi** (REC48 / DCMON / VOICE) dan **LM Prosis** (SO DSMT / SCAN KIT / SO DFR). Realisasi = jumlah pekerjaan Preventive termasuk form offline, dengan status TTD AM; dihitung, bukan disimpan — lihat "Lead Measure — Dashboard, LM Telekomunikasi & LM Prosis" |
| `api/` | REST API — integrasi internal n8n/Google Sheets (kunci global `API_KEY`, bisa menulis) **dan** endpoint baca untuk konsumen luar (kunci per-konsumen `devices.KunciApi`, lihat "API Eksternal") (no models — not in `INSTALLED_APPS`, but `urls.py` is still wired into `fasop/urls.py` at `/api/v1/`) |
| `fasop/` | Root settings, URL routing, Hashids helper, URL converters |

`spectrum7_av/` is a custom (in-house, not vendored) SCADA availability calculation library — RTU/RCD/SOE metrics from OFDB historian exports. It is not a Django app and isn't in `INSTALLED_APPS`; only `scada_av/calculator.py` imports it.

All app URLs are included in `fasop/urls.py`. Django Admin is at `/secure-panel/`.

### URL ID Obfuscation (Hashids)

Integer PKs are **never** exposed in URLs directly. They are encoded with Hashids using `SECRET_KEY` as the salt.

```python
from fasop.hashids_helper import encode, decode

hid = encode(pk)      # int → 6+ char string for URLs
pk  = decode(hid)     # string → int (returns None if invalid)
```

The `HashIdConverter` (`fasop/converters.py`) is registered as the `hid` URL type:
```python
path('device/<hid:hid>/', views.device_detail, name='device_detail')
```

Always use `encode()`/`decode()` when building or reading URLs that contain PKs.

### Two-Database Architecture

- **PostgreSQL** — primary database for all application data plus collected OPSIS snapshots (`SnapLive`, `SnapFreq`).
- **MSSQL** — read-only SCADA historian (`opsis/mssql.py`). Never write to MSSQL.

MSSQL connection is established per-request in `opsis/mssql.py` with a TCP reachability pre-check (`_tcp_ping()`) before querying. If `MSSQL_HOST` is unset, or the host is unreachable, the relevant function (e.g. `get_live_data()`) returns dummy/empty data instead of raising — there is no generic fallback-to-PostgreSQL query path, each function degrades independently.

### Middleware Stack (order matters)

```
SecurityMiddleware → HtmlContentSecurityPolicyMiddleware → PermissionsPolicyMiddleware
→ HeaderTambahanMiddleware        # X-Robots-Tag noindex, CORP, X-Permitted-Cross-Domain-Policies
→ SessionMiddleware → CommonMiddleware → CsrfViewMiddleware
→ AuthenticationMiddleware → AxesMiddleware → MessageMiddleware
→ XFrameOptionsMiddleware
→ ForcePasswordChangeMiddleware   # force new password on first login
→ OpsisMaintenanceMiddleware      # /opsis/* → halaman pemeliharaan bila sakelarnya aktif
→ OpsisAccessMiddleware           # restricts opsis role to /opsis/ only
→ OperatorAccessMiddleware        # restricts operator role to /inspection/ only
→ DispatcherAccessMiddleware      # restricts dispatcher role to telecom testing + /opsis/ + /device-mon/
→ VendorAccessMiddleware          # restricts vendor role to Asesmen Optik
→ MeterAccessMiddleware           # restricts meter role to /kwh-meter/
→ KunciTulisMiddleware            # management role: lihat-saja (tolak semua POST + halaman form)
→ SingleSessionMiddleware         # one active session per user (except Operator)
```

All custom role/access middleware lives in `devices/middleware.py`; the three response-header middleware (CSP, Permissions-Policy, `HEADER_TAMBAHAN`) live in `fasop/security_headers.py` — see "Header Keamanan" below.

### Role-Based Access

Roles are stored in `UserProfile` (ForeignKey to User). Middleware enforces route-level restrictions; view-level checks use decorators from `devices/permissions.py`.

| Role | Access scope |
|---|---|
| Superuser | Everything |
| Teknisi | Create/edit devices and maintenance; **soft-delete** Peralatan & Pemeliharaan (see below) |
| Asisten Manager (AM) | Approve maintenance, manage locations, **full OPSIS access** (see below) |
| Viewer | Read-only |
| Management | **Lihat semua menu** (termasuk Approval, Form Offline, Foto Lapangan, Inspeksi, kWh Meter, Live Streaming, Respons Pembangkit/Logsheet) — tanpa approval, tanda tangan, tambah, ubah, maupun hapus. Lihat "Role Management" di bawah |
| Operator | `/inspection/` only; shared session allowed |
| Opsis | `/opsis/` only |
| Opsis View | `/opsis/` only, lihat-saja (multi-sesi) |
| Dispatcher | Telecom testing, plus OPSIS & Device Monitoring (view-only) |
| Meter | `/kwh-meter/` only — input & kelola kWh Meter (sidebar sendiri) |

**Akses OPSIS didefinisikan sekali di `UserProfile`, bukan di tiap view.** Sebagian
besar halaman `/opsis/*` hanya butuh login, tapi tiga tingkat di bawah ini
dibatasi role — dan tuple role-nya dulu disalin di lima tempat lintas dua app,
sehingga sekali lupa memperbaruinya, menu tampil tapi halamannya menolak:

| Properti (`UserProfile`) | Menjaga | Role |
|---|---|---|
| `bisa_lihat_opsis` | Respons Pembangkit (`/opsis/respon/`), Logsheet (`/opsis/logsheet/`) | Opsis, Opsis View, AM |
| `bisa_tulis_opsis` | Input HOP, penanda "data tidak sesuai", mode Atur Peta | Opsis, AM |
| `bisa_sunting_ews` | Sunting ambang setting rele di `/opsis/ews/` | Teknisi, AM |

View memakai pembungkusnya di `devices/permissions.py` (`can_view_opsis` /
`can_write_opsis` / `can_edit_ews`) yang menangani user tanpa profile; template
membaca propertinya langsung. Jangan menuliskan ulang tuple role di view atau
template — `logsheet/views.py` juga mengimpor helper yang sama supaya halaman
Logsheet tidak pernah berbeda aturan dengan Respons Pembangkit.

`OpsisAccessMiddleware` adalah hal yang berbeda: ia MEMBATASI role Opsis/Opsis
View supaya hanya bisa keluar-masuk `/opsis/*`, bukan menentukan siapa yang
boleh masuk. AM tidak terkena middleware itu dan tetap punya akses penuh ke
seluruh FASOP.

### Role Management — lihat semua, ubah tidak ada

Tiga konsep di `UserProfile` yang sengaja terpisah, masing-masing satu tuple:

| Tuple → properti | Arti | Isi |
|---|---|---|
| `KUNCI_TULIS_ROLE` → `tulis_dikunci` | semua penulisan ditolak di server (`KunciTulisMiddleware`) | management |
| `LIHAT_SEMUA_ROLE` → `bisa_lihat_semua` | membuka halaman info yang biasanya dibatasi role, untuk dilihat saja | management |
| `HANYA_LIHAT_ROLE` → `hanya_lihat` | lencana "VIEW ONLY", `is_viewer_only()` | viewer + management |

Management ditambahkan ke tuple LIHAT (`OPSIS_ROLE_LIHAT`, `KWH_ROLE_LIHAT`,
`can_access_streaming`) dan **tidak pernah** ke tuple TULIS/approval
(`SOFT_DELETE_ROLE`, `OPSIS_ROLE_TULIS`, `OPSIS_ROLE_EWS`, `ASESMEN_ROLE_ISI`,
`KWH_ROLE_KELOLA`, pengawas/mulai streaming) — dijaga `devices/tests_management.py`.
Halaman yang dulu hanya untuk satu role dibuka lewat pembungkus "atau lihat
semua": `require_can_edit_atau_lihat_semua` (Foto Lapangan), `require_can_lihat_kwh`
(dashboard/daftar/detail kWh), `inspection.views.require_inspeksi_lihat`, dan
`can_lihat_semua()` di gerbang inline (Approval, Form Offline, dashboard
Inspeksi). Formnya sendiri tetap dijaga aturan tulis yang lama.

**Penolakan dipegang middleware, bukan tombol.** Banyak view tulis FASOP hanya
dijaga `@login_required` (`maintenance_edit`, `maintenance_update_status`,
`ba_create`, `ba_upload`, `gudang:mutasi_create`, `scada_av_upload`, aksi
gudang bongkar, …) — Viewer pun sebenarnya bisa memakainya. Karena itu
`KunciTulisMiddleware` (di `devices/middleware.py`) menolak **setiap** metode
tak-aman untuk role terkunci, kecuali nama view di `BOLEH_TULIS` (aksi akun
sendiri: logout, ganti password, tutup pengumuman, profil, tandai notifikasi
dibaca, heartbeat penonton streaming), dan menolak GET ke `HALAMAN_FORM`
(form yang hanya dijaga login). JSON 403 untuk `/api/`/XHR, `403.html` untuk
lainnya. Konsekuensinya:

- **View tulis baru otomatis tertutup** bagi Management tanpa perlu diingat.
- **Fitur baru yang memang boleh dipakai Management (aksi akun sendiri) wajib
  ditambahkan ke `BOLEH_TULIS`** — kalau tidak, ia menjawab 403. Tes menolak
  nama view yang salah ketik di kedua daftar.
- **Form baru yang hanya dijaga `@login_required` ditambahkan ke
  `HALAMAN_FORM`**, supaya Management tidak membuka form yang pasti ditolak
  saat disimpan. Form yang sudah dijaga role tidak perlu.
- **Viewer sengaja tidak dikunci** (tidak di `KUNCI_TULIS_ROLE`) — perilakunya
  sama seperti sebelum Management lahir. Menguncinya cukup menambahkan
  `'viewer'` ke tuple itu.

**Tombol tulis disembunyikan di template**: tautan ke view yang hanya dijaga
login memakai `{% if not user_tulis_dikunci %}` (Viewer tetap melihatnya
seperti dulu); tautan ke view yang dijaga role memakai `user_can_edit` /
`user_can_delete` / `user_can_soft_delete` / `user_bisa_kelola_kwh` sesuai
penjaga view-nya. Modal & form tersembunyi ikut dibungkus, bukan hanya
pemicunya. `test_halaman_menu_tanpa_aksi_tulis` membuka setiap menu sidebar
Management dan gagal kalau ada form POST atau tautan ke halaman ubah yang
tersisa; `test_semua_tautan_sidebar_terbuka` menuntut setiap menu 200.

### Status Operasi Peralatan (`devices/status_operasi.py`)

Empat status di `Device.status_operasi` (ditetapkan pengguna, Des 2026), didefinisikan
**sekali** di `devices/status_operasi.py`: label, arti, warna, dan aturan HAR-nya.

| Kode | Label | Di lapangan | HAR rutin & inspeksi | Health Index |
|---|---|---|---|---|
| `operasi` | Operasi | menyala dan digunakan | ya | dinilai |
| `standby_on` | Standby ON | menyala, fungsinya belum digunakan | ya | dinilai, tanpa potongan |
| `standby_off` | Standby OFF | terpasang, dimatikan, alatnya masih baik | tidak | **tidak ikut rata-rata/rekap** |
| `tidak_operasi` | Tidak Operasi (Rusak) | rusak, belum dibongkar | tidak | dipotong |

- **Populasi pemeliharaan wajib lewat `masuk_har(qs)`**, bukan
  `status_operasi='operasi'`. Pemakainya: jadwal kunjungan (daftar, detail, prioritas,
  dashboard, rekap PDF), inspeksi (`inspection.laporan.perangkat_operasi`), Lead
  Measure (`lead_measure.umum.aset_dihitung`), coverage, dan PM per branch. Rekap HI
  memakai `ikut_rata_hi(qs)`. Dijaga `devices/tests_status_operasi.py`.
- **"Dibongkar" bukan status kelima.** Ia dikenali dari `ItemBongkar` tipe `perangkat`
  yang belum `dipasang_kembali`, tampil sebagai lencana ungu, dan mengeluarkan
  perangkat dari HAR apa pun statusnya. Daftar panjang memakai
  `dengan_tanda_dibongkar(qs)`; tanpa itu `Device.sudah_dibongkar` satu query per baris.
- **Pembongkaran/penggantian perangkat mengubah status menurut alasannya**
  (`status_setelah_dibongkar()`): rusak/kinerja → `tidak_operasi`, selain itu →
  `standby_off`. Dipasang kembali → `operasi`, dan semua item bongkar perangkatnya
  ditutup (`tutup_bongkaran()`). Bongkar/pasang KOMPONEN tidak menyentuh status.
  Menghapus kejadian pembongkaran dari riwayat **tidak** menghapus item bongkarnya;
  tutup dari Gudang → Peralatan Bongkar.
- Form pemeliharaan hanya **memperingatkan** untuk perangkat di luar HAR, tidak
  mengunci. Rekap Berita Acara asesmen: "tidak normal" = hanya `tidak_operasi`.
- **Lencana status selalu `devices/_status_operasi.html`**, grafik memakai
  `daftar_status()` lewat `status_json`. Pola lama `== 'operasi'` / else merah membuat
  Standby tampil "Tidak Operasi" (dijaga tes).
- API tulis (`/api/v1/devices/`) tanpa `status_operasi` atau dengan nilai tak dikenal
  **mempertahankan** status perangkat yang sudah ada; dulu diam-diam jadi Operasi.
- Data lama: `tidak_operasi` sebelum Des 2026 juga berisi alat yang sekadar dimatikan.
  `python manage.py usulan_status_operasi` menulis Excel usulan dari kolom keterangan
  untuk diputuskan Teknisi; ia tidak mengubah data.

### Maintenance Signature Workflow

`Maintenance` objects follow a status machine: **Draft → Diminta TTD → TTD Teknisi → Selesai (AM Approved)**. Digital signatures (PNG, stored in `UserProfile`) are embedded into PDF exports via ReportLab/WeasyPrint (`maintenance/pdf_weasy.py`).

Rules that protect those signatures, enforced in the views (never only by hiding the button) and guarded by `maintenance/tests_ttd_aman.py`:

- **`MaintenanceForm.Meta.fields` is an explicit list — never go back to `'__all__'`.** A model field the template doesn't draw is still accepted from POST, so with `'__all__'` any logged-in user (Viewer included) could submit `signed_by`/`signed_at` and store a report "signed" by an AM, or `is_deleted` to delete one.
- **Signed = locked** for `maintenance_edit`, `corrective_edit`, and `maintenance_update_status`. `Done` alone locks only Preventive; Corrective is opened/closed through its own `status_perbaikan`, which `maintenance_update_status` keeps in step with `status`.
- **An AM can only sign a report that is `Done` and unsigned** — same condition in `maintenance_sign` and `maintenance_bulk_sign`. Writes that could race with a signature use a conditional `UPDATE` (`signed_by__isnull=True`) or a row lock, not a plain `save()`: `save()` on a row read before the signature writes `signed_by=None` back.
- **BA live preview never carries signatures** (`ba_preview_live`), and `record_hid` is only honoured for the caller's own draft. Its content comes from an unsaved form, so copying signatures there prints an invented document with real ones.
- BA signature requests start only from `draft`, to active technicians; the creator can withdraw one with `ba_cancel_request` until someone has signed. A BA with a digital signature (`punya_ttd`) can only be deleted by a superuser; drafts and uploaded BA (no digital signature, no edit page) can still be deleted by their creator. Every BA action is written to `auditlog` through `_audit_ba()`.

`BeritaAcaraRecord` (BA) is a related but separate workflow under the same app: covers `pemasangan`/`pembongkaran`/`penggantian`/`gangguan`/`penormalan`/`lainnya` field reports, with its own TTD pair (`ttd_pa_*`, `ttd_technician_*`) and optional photo evidence (`BeritaAcaraEviden`). A BA can either be generated as a PDF from structured `rows_data` (JSONField), or attached directly as a finished document via `file_upload` (skip PDF generation entirely — see `maintenance/views.py::ba_upload`). `nomor_ba` is manually entered and checked for uniqueness, not auto-numbered like the IDs below. Uploaded BA files are **PDF/Word only** (`maintenance.models.ba_file_validators`: extension + magic-byte content check) — and because `ba_upload` saves via `objects.create()`, which never runs field validators, the view calls them explicitly; a `.exe` once got through exactly that way. Same for BA evidence photos (`_ba_apply_editor` checks them with `forms.ImageField`). `ba_preview` serves only PDFs inline; anything else is forced to download. Evidence photos in all five `pdf/ba_*.html` templates come from one partial, `pdf/_ba_eviden.html`: a fixed two-column table (kop repeated per page), never `flex-wrap`, which put three portrait photos per row and cut them off at the page edge (`maintenance/tests_ba_eviden.py`).

**Ghostscript is switched off for Pillow in every process** (`devices.apps.matikan_ghostscript()`, called from `DevicesConfig.ready()`). Pillow picks its parser from a file's *content*, not its name, and renders EPS by running the `gs` PostScript interpreter — so an EPS renamed `foto.jpg` passes `forms.ImageField` and, if Ghostscript is installed on the server, gets executed by thumbnailing (`devices/photo_utils.py`) or by WeasyPrint when the BA evidence is embedded into a PDF (GHSA-r543-q48m-4c9j). WeasyPrint ≥ 70 sets the same flag, but only once `weasyprint` is imported — which FASOP does lazily inside the PDF views, so thumbnails would still reach `gs` before that. Don't move the call into a view or remove it because "WeasyPrint already does it". Guarded by `devices/tests_ghostscript.py`, which fakes `gs` as installed so the test still means something on machines without it.

### Form Pemeliharaan DFR / PMU — FR.01-OPS.19 (`maintenance/formulir_dfr.py`)

Form input, halaman lihat, dan PDF jenis DFR/PMU menggambar partial yang SAMA
(`maintenance/_dfr_kertas.html`) dari hasil `formulir_dfr.susun()`, satu-satunya
definisi susunan formulir baku itu. Dijaga `maintenance/tests_dfr.py`.

- **Tanda tangan sengaja tidak mengikuti kertas** (permintaan pengguna, Des 2026):
  tetap bentuk laporan FASOP yang lama, yaitu nama pelaksana dan Mengetahui
  Asisten Manager (TTD digital). Jangan menambahkan baris TL/Operator GI.
- **Tegangan memakai `satuan_tegangan` milik barisnya**: V untuk isian baru
  (sesuai formulir), kV untuk data sebelum migrasi `0062`. Angkanya tidak pernah
  dikonversi; form edit data lama memberi tahu satuannya.
- `ping_*_2` lama berisi ms, sedangkan kolom kedua formulir adalah % loss, jadi
  loss punya kolom sendiri (`ping_*_loss`). Kolom lama (`KOLOM_LAMA`) tidak bisa
  diisi lagi tapi isinya tampil di bawah lembar "Isian dari form lama".
- Kotak centang boleh kosong: radio yang tidak terkirim disimpan kosong, bukan
  jatuh ke nilai bawaan model (`forms._KotakPilihan`).
- PDF harus muat satu halaman A4 walau font server lebar (DejaVu); tata letaknya
  tabel, bukan grid/flex.

### Form Pemeliharaan Relay — OPS.18 menurut Sensing (`maintenance/formulir_relay.py`)

Rele Defense Scheme berisi relay frekuensi, tegangan, dan arus, dan formulir
bakunya berbeda. Yang memilih formulir adalah **Sensing Relay** di data peralatan
(`spesifikasi['sensing_relay']`, `devices/device_schema.py`), bukan jenis
peralatannya. **Skema** (`skema_relay`: UFLS, OLS, …) hanya mengisi awal pilihan
"Fungsi*". Dijaga `maintenance/tests_relay.py`.

| Sensing | Skema | Formulir | Tabel |
|---|---|---|---|
| Frekuensi | UFLS, ISLAND, OFGS | FR.01-OPS.18 (tercetak; nama berkasnya FR.02) | `MaintenanceFrequencyRelay` |
| Tegangan | UVLS, OVLS, OVTS | FR.04-OPS.18 | `MaintenanceRelayTegangan` |
| Arus | OLS, OGS, UPLS | FR.03-OPS.18 | `MaintenanceRelayArus` |

- **Dua sensing (OLS-UVLS) = dua lembar dalam SATU `Maintenance`**: satu tanggal,
  pelaksana, dan TTD; PDF-nya satu halaman per lembar. Isian tiap lembar
  ber-prefix kodenya (`arus-i_a`), dibungkus `forms.LembarRelayForms`.
- **Laporan yang sudah ada digambar dari lembar yang TERSIMPAN** (`tersimpan()`),
  tidak pernah dari sensing sekarang. HAR Rele Defense Scheme lama tersimpan di
  `MaintenanceMasterTrip` dan tetap dibuka/diedit/dicetak di form itu.
- **Sensing kosong = form lama** (Master Trip) dengan pita pemberitahuan. ADS,
  CDSAS, RL1/RL2, dan UVRS sengaja dibiarkan kosong oleh migrasi
  `devices/0078` karena sensing-nya belum diputuskan pengguna; jangan ditebak.
  Jenis UFLS tanpa isian tetap frekuensi. MASTER TRIP tidak terpengaruh.
- `_relay_kertas.html` dipakai form, halaman lihat, dan PDF; kop, kaki TTD, sel,
  dan skrip isiannya (`_dfr_kop/_dfr_ttd/_dfr_isian_js.html`, `maintenance/lembar.py`)
  dipakai bersama DFR. TTD sama dengan DFR: pelaksana + Asisten Manager.
- `target_v_an` … `target_frekuensi` di `MaintenanceFrequencyRelay` adalah tujuh
  isian pertama tabel Target (nama penyulang), bukan target nilai ukur.

### Cross-Cutting Patterns

- **Auto-numbered IDs** — several apps generate monthly-reset sequence numbers in `save()`/a `generate_nomor_*()` helper instead of using the PK: `gangguan.Gangguan.nomor_gangguan` (`GNG-YYYYMM-XXXX`), `common_enemy.CommonEnemy.nomor_ce` (`CE-YYYYMM-XXXX`), `dokumentasi.SettingRele`/`GambarDevice` (`SR-`/`GR-YYYYMM-XXXX`). Follow this pattern for any new document/ticket model rather than inventing a new scheme.
- **Computed-not-stored metrics** — health score (`health_index/calculator.py`, 9 weighted factors via `registry.py`), warehouse stock (`gudang.Sparepart` — `stok_sekarang` derives from summing `MutasiSparepart.masuk`/`keluar`), and SCADA availability (`scada_av` — float 0–1, computed offline per session) are all properties/calculators, not editable model fields. Periodic snapshots (`HISnapshot`, `SnapLive`, `SnapFreq`) persist point-in-time values for history/trend charts.
- **Notification fan-out** — to notify users from any app, call `notifikasi.views.notif_ke_user()` / `notif_ke_am()` rather than creating `Notifikasi` rows directly; `user=None` broadcasts to everyone (`Q(user=user) | Q(user__isnull=True)` scoping).
- **Device-level audit trail vs. global audit log are different systems** — `devices.DeviceLog` (per-field diffs, auto on device edit) and `devices.signals.py` (login/logout + single-session enforcement) are separate from the `auditlog` app, which only gets entries when a view explicitly calls `auditlog.utils.log_action()`. Don't assume one implies the other when adding a new mutating view.
- **Uploader → checker approval workflow** — `dokumentasi.SettingRele` (`draft → on_check → uptodate`/`perlu_perbaikan`) is the reference implementation if a similar review/approval flow is needed elsewhere; permission is `created_by == request.user` (uploader) vs `checker == request.user` (reviewer), both bypassed for superuser. **An approval covers only the content the checker saw**: a document in `on_check` can't be edited by anyone, and editing an `uptodate` one sends it back to `draft` as a new version with `tanggal_cek` cleared (`_tolak_ubah_setting()` decides both the Edit button and the view; guarded by `dokumentasi/tests_setting_rele.py`).
- **Popup konfirmasi bersama (`fasopConfirm`/`fasopAlert`/`fasopPrompt`/`confirmSubmit`/`confirmNav`) hidup INLINE di `devices/templates/_popup_js.html`**, di-include `base.html` & `opsis_base.html` — bukan berkas statis. Versi pertamanya `static/js/popup.js`; begitu berkas itu tidak terserve (collectstatic terlewat / cache CDN), semua tombol hapus/akhiri diam total tanpa pesan karena ReferenceError hanya muncul di console. Kalau `bootstrap` (CDN) tidak termuat, fungsinya jatuh ke `confirm()`/`alert()`/`prompt()` bawaan — tombol harus tetap bekerja. `confirmSubmit` menyalin name/value tombol pemicu ke input tersembunyi karena `form.submit()` tidak membawanya (mis. `name="action" value="reset"` di HI Settings). Dijaga `devices/tests_popup.py`.
- **Soft-delete vs hard-delete gate are two different permissions, don't conflate them.** `can_delete`/`require_can_delete` (`devices/permissions.py`) is **hard delete, superuser only** — fiber optic, foto lapangan, icon, device event, asesmen optik; these have no recovery path. `can_soft_delete`/`require_can_soft_delete` is **soft delete, superuser + Teknisi** (`UserProfile.bisa_soft_delete`) — currently `device_delete` (Peralatan), `maintenance_delete` (Pemeliharaan), and `device_eviden_delete` (Eviden Tambahan in Device Detail); the row is flagged `is_deleted=True` + `deleted_by`, never actually removed, so an accidental delete is recoverable from Admin (`is_deleted` filter + "Pulihkan data yang terhapus" action on `DeviceAdmin`, `MaintenanceAdmin`, and `DeviceEvidenAdmin`). A soft-deleted eviden keeps its photo file on disk (needed to restore it); the file is only removed when the row is deleted permanently from Admin, by the `post_delete` receiver in `devices/signals.py` — `DeviceEviden` has no auto-filtering manager, so a new query on it must add `is_deleted=False` itself. Templates read the matching context flag from `devices.context_processors.user_permissions` — `user_can_delete` for the hard-delete buttons, `user_can_soft_delete` for the Peralatan/Pemeliharaan/Eviden delete buttons — never reuse one for the other's button. `maintenance.Maintenance` additionally defines `objects` as a manager that auto-filters `is_deleted=True` (unlike `devices.Device`, which filters `is_deleted=False` explicitly per query) because Maintenance is queried from far more places (health_index, jadwal, gudang, devices) — a manager-level filter means none of those call sites can forget it, including `get_object_or_404(Maintenance, pk=...)` in edit/detail/PDF views. The one gap a manager can't close: JOIN-based lookups across the relation (e.g. `Device.objects.filter(maintenance__status=...)`) bypass the manager entirely, so those add `maintenance__is_deleted=False` explicitly (see `devices/views.py` dashboard aggregate and `jadwal/models.py::get_progress()`) — check for this pattern before trusting a new cross-relation Maintenance filter. To see/restore soft-deleted Maintenance rows, query `Maintenance.semua_objects` (unfiltered), never `Maintenance.objects`.

### Management Commands

| Command | App | Purpose |
|---|---|---|
| `collect_live` | opsis | Cron, every minute — MW/MVAR from MSSQL → `SnapLive` |
| `collect_freq` | opsis | Cron, every minute — Hz from MSSQL → `SnapFreq` |
| `collect_trafo` | opsis | Cron, every minute — P/Q per distribution transformer from MSSQL `ALL_TRANS_DATA` → `SnapTrafo`; powers the 24h per-transformer chart (`/opsis/beban-trafo-chart/`), since `ALL_TRANS_DATA` itself has no history; supports `--dry-run` |
| `collect_ktt` | opsis | Cron, every minute — beban konsumen tegangan tinggi dari MSSQL `IND_LOAD` → `SnapKtt`; menopang chart 24 jam Beban KTT (`IND_LOAD` sendiri tak punya histori); supports `--dry-run` |
| `collect_rtu` | device_mon | Cron, every minute — RTU UP/DOWN from MSSQL `RTU_ALL_STATE` → `RTU`/`RTULog`; supports `--dry-run` |
| `generate_rename_plan` | devices | One-off — builds a device-rename plan for review before applying |
| `apply_rename_plan` | devices | One-off — applies a previously generated rename plan |
| `usulan_status_operasi` | devices | Read-only — Excel usulan status baru untuk peralatan berstatus Tidak Operasi; `--keluar <path>` |
| `audit_device_names` | devices | One-off — reports naming inconsistencies across `Device` |
| `fix_notif_urls` | notifikasi | One-off — repairs malformed notification links |
| `cek_ezviz` | streaming | Diagnosa read-only — kredensial, region yang benar-benar dipakai (areaDomain), daftar kamera cloud, dan apakah alamat ezopen tiap kamera DITERIMA server. Jalankan ini sebelum menebak kenapa kamera tidak tampil; `--serial`, `--channel`, `--cloud` |
| `purge_old_recordings` | streaming | Cron, daily — deletes `LiveSession` recording files past `STREAMING_RECORDING_RETENTION_DAYS` (default 7 days since `ended_at`); supports `--dry-run` |
| `sync_kinerja_analog` | up2bmakassar | Cron, daily ~01:00 — availability harian titik TELEMETERING dari OFDB → `KinerjaAnalogHarian`; `--date`, `--days` (backfill), `--dry-run` |
| `sync_kinerja_digital` | up2bmakassar | Cron, daily ~01:00 — sama untuk titik digital; `--jenis TELESIGNAL` (default) / `RTU` / `MASTER` / `TELEKOMUNIKASI` / `ALL` |
| `sync_rc` | up2bmakassar | Cron, daily — log RC dari OFDB `scd_his_rc` + hasilnya di-resolve dari `scd_his_message` → `RemoteControl` |
| `arsip_titik_kinerja` | up2bmakassar | Arsipkan daftar titik `kinerja=1` dari OFDB ke CSV — jalankan sebelum apa pun diubah di 19.1 |
| `daftar_station` | up2bmakassar | Daftar station (PATH1) di data kinerja + status aktif/nonaktifnya, untuk dicocokkan dengan daftar station UP2B |
| `cek_kinerja_ofdb` | up2bmakassar | Diagnosa read-only — koneksi OFDB, induk point type yang ketemu, jumlah titik per jenis, lama query harian, dan jumlah baris tersimpan |
| `export_inspeksi_harian` | inspection | Cron, harian 12.00 — tulis laporan Excel hasil inspeksi hari itu ke `INSPEKSI_EXPORT_DIR` (`<dir>/<YYYY-MM>/Inspeksi_Harian_<tgl>.xlsx`); `--tanggal`, `--days` (tulis ulang N hari terakhir), `--dir`, `--dry-run` |
| `collect_dcmon` | device_mon | Cron, every minute — isi `sys_dcmon` (MSSQL) → riwayat `SnapDcmon` di PostgreSQL untuk grafik DC Monitoring; purge > `DCMON_RETENSI_HARI` (30); supports `--dry-run` |
| `sync_zabbix` | device_mon | Cron, every 2-5 min — pull host/problem status via Zabbix API (JSON-RPC) → `ZabbixHost`/`ZabbixEventLog`; complements the `/device-mon/zabbix/webhook/` push path; supports `--dry-run` |
| `collect_freq_rt` | opsis | Cron tiap menit — Hz dari MSSQL `SYS_FREQ_RT` → `SnapFreqRT`; pakai `--loop --interval 1 --durasi 55` (1 sampel/detik) lewat `deploy/setup_freq_rt_cron.sh`, lihat "Riwayat Frekuensi (dua sumber)" |
| `cek_armada_kit` | opsis | Diagnosa read-only — bandingkan armada KIT di `KIT_REALTIME`, `HIS_MEAS_KIT`, `Pembangkit`, dan `RESPON_PLANTS`; jalankan sebelum menyimpulkan selisih MW |
| `probe_tabel_ews` | opsis | Diagnosa read-only — daftar kolom + baris contoh sebuah tabel MSSQL, untuk memetakan `TitikEWS.sumber_*` |
| `seed_ews` | opsis | One-off, idempotent — isi kolom & 93 titik EWS Defense Scheme dari berkas DS UP2B Makassar 2026 (tanpa pemetaan MSSQL); `--dry-run`, `--perbarui` |

---

## Coding Conventions

### Models
- Timestamps: `created_at = DateTimeField(auto_now_add=True)`, `updated_at = DateTimeField(auto_now=True)`
- User tracking: `created_by = ForeignKey(User, ...)`, `deleted_by = ForeignKey(User, ...)`
- Soft deletes: `is_deleted = BooleanField(default=False)` — never hard-delete device records
- Flexible specs: `spesifikasi = JSONField()` for device-type-specific technical data (schema defined in `devices/device_schema.py`)

### Views
- All application views are **function-based** with `@login_required` and role decorators
- Class-based views are only used for Django Admin customization
- Filter state is preserved in `request.session` (e.g., device list filters)
- Paginator is used for all long lists

### Commit Messages
Follow the format from `SOP_UPDATE.md`:
```
feat(module): description
fix(module): description
docs: description
style(module): description
refactor(module): description
chore: description
```
Modules: `opsis`, `devices`, `maintenance`, `gangguan`, `gudang`, `inspection`, `health_index`, `notifikasi`, `jadwal`, `common_enemy`, `dokumentasi`, `scada_av`, `device_mon`, `auditlog`, `api`, etc.

### Branching
- Never push directly to `main`
- Branch naming: `feat/<name>`, `fix/<name>`, `hotfix/<name>`, `docs/<name>`
- All changes go through a PR

---

## Environment Variables

Configured via `.env` (parsed by `python-decouple`):

```env
SECRET_KEY=           # Required — also used as Hashids salt
DEBUG=True/False
ALLOWED_HOSTS=localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=http://localhost:8000

# Primary database (PostgreSQL for prod, SQLite for local dev)
DB_ENGINE=django.db.backends.postgresql
DB_NAME=fasop
DB_USER=fasop
DB_PASSWORD=
DB_HOST=localhost
DB_PORT=5432

# MSSQL SCADA historian (optional — OPSIS returns dummy/empty data if absent or unreachable)
MSSQL_HOST=192.168.x.x,1433
MSSQL_DB=
MSSQL_USER=
MSSQL_PASS=
MSSQL_TABLE=dbo.HIS_MEAS_KIT
MSSQL_RT_TABLE=dbo.KIT_REALTIME
MSSQL_FREQ_TABLE=dbo.SYS_FREQ_HIS
MSSQL_DRIVER=ODBC Driver 17 for SQL Server

API_KEY=              # For /api/v1/ integrations

CSP_MODE=enforce      # enforce (default) | report-only | off — see "Header Keamanan" below
PROXY_TEPERCAYA=127.0.0.1,::1   # proxy yang X-Forwarded-For-nya dipercaya (alamat/CIDR) — see "IP Klien" below
KWH_PEMBACAAN_AKTIF=False   # kWh Meter: tampilkan input & riwayat pembacaan stand (sementara mati)
HELPDESK_WA=6285156357878   # WhatsApp admin di landing page "/" — TERLIHAT PUBLIK; kosong = tombolnya hilang
GOOGLE_SITE_VERIFICATION=   # nama berkas verifikasi Google Search Console, mis. google1a2b3c4d5e6f7a8b.html
                             # (boleh beberapa, dipisah koma) — lihat "Landing Page"

# Early Warning WhatsApp (WAHA gateway) — see "Early Warning WhatsApp" below
WA_ALERT_ENABLED=False        # master switch; False = no WhatsApp notifications at all
WA_API_BASE=http://localhost:3000
WA_API_KEY=                   # X-Api-Key — must equal WAHA_API_KEY in the WAHA container
WA_SESSION_ID=                # WhatsApp session name in WAHA; empty = "default"
WA_CHAT_IDS=                  # RTU Early Warning targets (groups end in @g.us, comma-separated)
WA_CHAT_IDS_INSPECTION=       # inspection alarm targets; empty = not sent
WA_CHAT_IDS_ZABBIX=           # Zabbix host blast targets; empty = falls back to WA_CHAT_IDS
WA_TIMEOUT=10

# Zabbix Integration (device_mon app) — see deploy/ZABBIX_INTEGRATION.md for full setup
# Sumber prediksi beban OPSIS — 'sheet' (default, spreadsheet via n8n) | 'ml'
OPSIS_FORECAST_SOURCE=sheet

# Arsip Excel hasil inspeksi harian (cron export_inspeksi_harian jam 12.00).
# Path biasa — share Windows harus sudah di-mount; lihat deploy/EXPORT_INSPEKSI_HARIAN.md
INSPEKSI_EXPORT_DIR="/mnt/fasop/inspeksi harian"   # kosong = cron export dimatikan
# Zabbix Integration (zabbix_mon app) — see deploy/ZABBIX_INTEGRATION.md for full setup
ZABBIX_API_URL=               # e.g. http://zabbix.domain/api_jsonrpc.php
ZABBIX_API_TOKEN=             # preferred auth (Zabbix >= 5.4, Administration > API tokens)
ZABBIX_API_USER=              # fallback auth (username/password) if no API token
ZABBIX_API_PASSWORD=
ZABBIX_API_TIMEOUT=10
ZABBIX_HOST_GROUPS=           # optional, comma-separated — empty = all hosts
ZABBIX_WEBHOOK_TOKEN=         # shared secret for /zabbix/webhook/, must match the Zabbix
                               # Webhook media type's "token" parameter

# Live Streaming (streaming/ app) — see "Live Streaming — External Infrastructure" below
MEDIAMTX_WHIP_URL=            # public MediaMTX WHIP endpoint (browser publish), e.g. https://media.domain/
MEDIAMTX_WHEP_URL=            # public MediaMTX WHEP endpoint (browser playback), usually same as above
MEDIAMTX_AUTH_SECRET=         # shared secret, must match key= in mediamtx.yml's authHTTPAddress + the
                               # "mtx-internal" ffmpeg RTSP credential in runOnReady
MEDIAMTX_RTMP_URL=            # alamat RTMP publik MediaMTX untuk kamera action, mis. rtmp://203.0.113.10:1935
                               # — TCP 1935 harus terbuka dari internet (tidak bisa lewat Cloudflare Tunnel);
                               # kosong = alamat kamera tidak ditampilkan. Lihat "Sumber Kamera Action (RTMP)"
WEBRTC_ICE_SERVERS=            # JSON RTCIceServer list (urls/username/credential) used by the browser
FASOP_PUBLIC_ORIGIN=          # Django's own public origin, e.g. https://fasop.domain — copied into
                               # mediamtx.yml's webrtcAllowOrigins by deploy/setup_streaming.sh, and
                               # used by the landing page's <link rel="canonical">
TURN_URL=                     # e.g. turn:203.0.113.10:3478 — copied into mediamtx.yml's webrtcICEServers2
TURN_USERNAME=                # coturn long-term-credential username (must match /etc/turnserver.conf)
TURN_PASSWORD=                # coturn long-term-credential password (must match /etc/turnserver.conf)
STREAMING_RECORDINGS_ROOT=     # must match recordPath's base dir in mediamtx.yml, readable by Django
STREAMING_RECORDING_RETENTION_DAYS=7
STREAMING_USE_X_ACCEL_REDIRECT=False   # True = serve recordings via nginx X-Accel-Redirect instead of
                                        # streaming through Django/gunicorn — see deploy/nginx-recordings-x-accel.conf.example
STREAMING_X_ACCEL_REDIRECT_PREFIX=/internal-recordings/

# Ezviz Open Platform — sumber kamera CCTV untuk Live Streaming.
# Kosongkan keduanya untuk mematikan sumber Ezviz (sesi kamera HP/laptop tetap jalan).
EZVIZ_APP_KEY=                # appKey dari console Ezviz Open Platform
EZVIZ_APP_SECRET=             # appSecret-nya
EZVIZ_API_BASE=https://open.ys7.com   # ganti kalau akun terdaftar di region lain
                                       # (mis. https://isgpopen.ezvizlife.com untuk Singapura)
EZVIZ_TIMEOUT=10
EZVIZ_EZOPEN_HOST=            # host DI DALAM alamat ezopen:// (bukan host API).
                               # Kosong = otomatis dari platform. Isi hanya kalau
                               # `manage.py cek_ezviz` menemukan host lain.
```

Changing `SECRET_KEY` in production invalidates all Hashids-encoded URLs and active sessions.

---

## kWh Meter — Sistem Aset Terpisah (`kwh_meter/`)

Aset kWh Meter **tidak** disimpan sebagai `DeviceType`/`Device`. Bentuk datanya
berbeda (rasio CT/PT, faktor kali, masa tera, stand pembacaan) dan pengisinya
role **Meter**, yang tidak boleh melihat inventaris Peralatan sama sekali.
Yang dipakai bersama hanya master lokasi: `KwhMeter.lokasi` adalah **ForeignKey**
ke `devices.SiteLocation` (`PROTECT`), bukan teks seperti `Device.lokasi`.
Dijaga `kwh_meter/tests.py`.

| | Role Meter | Teknisi & superuser |
|---|---|---|
| Akses | hanya `/kwh-meter/` (+ notifikasi, profil) — `MeterAccessMiddleware` | seluruh FASOP |
| Sidebar | **diganti seluruhnya** oleh `kwh_meter/_sidebar_meter.html` | grup "kWh Meter" di bagian Peralatan |
| Setelah login | `/` dipantulkan ke dashboard kWh | dashboard FASOP biasa |

Aturan role-nya satu tuple, `UserProfile.KWH_ROLE_KELOLA` →
`bisa_kelola_kwh` → `devices.permissions.can_kelola_kwh` /
`require_can_kelola_kwh`, dan flag template `user_is_meter` /
`user_bisa_kelola_kwh`. AM dan Viewer belum termasuk — menambahkannya cukup di
tuple itu. Role **Management** hanya MELIHAT (dashboard, daftar,
detail) lewat tuple terpisah `KWH_ROLE_LIHAT` → `bisa_lihat_kwh` →
`can_lihat_kwh` / `require_can_lihat_kwh`, flag `user_bisa_lihat_kwh`; semua
tombol ubah di halaman kWh tetap dijaga `user_bisa_kelola_kwh`. Yang perlu diketahui saat mengubahnya:

- **Tautan sidebar role Meter wajib lolos `MeterAccessMiddleware`.** Tes
  `test_semua_tautan_sidebar_meter_lolos_middleware` membuka sidebar dan
  menguji setiap `href` — pelajaran yang sama dengan role UP2D & Dispatcher.
- **Pencarian global di topbar disembunyikan untuk role Meter** — ia mencari
  Peralatan, dan hasilnya hanya akan dipantulkan middleware.
- **Pemakaian tidak disimpan.** `PembacaanKwh` hanya menyimpan STAND;
  selisih × `faktor_kali` dihitung `kwh_meter/pembacaan.py::dengan_selisih()`,
  jadi mengoreksi satu stand memperbaiki dua selisih di sekitarnya. Stand yang
  turun ditandai (salah ketik / meter diganti), tidak dikarang jadi nol.
  Ekspor atau API nanti wajib memanggil fungsi yang sama.
- **Hapus meter = soft delete** (`is_deleted`, oleh siapa pun yang boleh
  mengelola kWh), dipulihkan dari Admin → kWh Meter → "Pulihkan". **Hapus
  pembacaan = permanen, superuser saja** (`require_can_delete`); Meter/Teknisi
  mengoreksi lewat Edit. Query baru ke `KwhMeter` harus menambah
  `is_deleted=False` sendiri — tidak ada manager penyaring.
- "Belum dibaca bulan ini" = meter **operasi** tanpa pembacaan sejak tanggal 1
  bulan berjalan (zona waktu lokal). Dashboard dan filter daftar `?baca=belum`
  memakai definisi yang sama.
- **Halaman detail meter sengaja meniru Device Detail** (`devices/device_detail.html`):
  bar aksi + modal hapus, tiga kolom (foto carousel + ringkas / tabel identitas /
  keterangan + kartu Status Tera berbentuk kartu Health Index), kotak
  "Spesifikasi Meter", galeri foto berbentuk "Eviden Tambahan". Teknisi membuka
  keduanya bergantian (permintaan pengguna, Des 2026), jadi perubahan tata letak
  di salah satunya sebaiknya diikuti di yang lain. Palet status/tera di
  `views.GAYA_STATUS`/`KATEGORI_TERA`; lightbox, carousel, dan form unggah
  memakai atribut `data-*` + satu pendengar klik, dan foto tetap `<a href>` biasa
  sehingga tetap bisa dibuka kalau skripnya gagal.

**Pembacaan stand sementara disembunyikan** (permintaan pengguna, Des 2026):
`KWH_PEMBACAAN_AKTIF` di `.env`, bawaan `False`. Satu-satunya pembacanya
`kwh_meter.pembacaan.pembacaan_aktif()` — view, dan sidebar lewat context
processor (`kwh_pembacaan_aktif`, karena sidebar role Meter juga dirender di
halaman notifikasi). Selama mati: input & riwayat di detail, progres "belum
dibaca", kolom/filter `?baca=` di daftar, dan menu "Belum Dibaca Bulan Ini"
hilang; `?baca=` dari tautan lama **diabaikan**, bukan diam-diam menyaring; URL
pembacaan menjawab **404** supaya tidak ada data yang masuk tanpa terlihat.
Data `PembacaanKwh` tidak disentuh — menyalakannya cukup `.env` + restart.
Tes pembacaan memakai `@override_settings(KWH_PEMBACAAN_AKTIF=True)`, dan tes
sidebar menguji kedua keadaan.

**Foto peralatan (`FotoKwhMeter`, banyak per meter)** — menggantikan kolom
`KwhMeter.foto` tunggal (migrasi `0002` memindahkan isinya ke galeri). Diunggah
dari halaman detail atau form tambah/edit meter, keduanya lewat
`kwh_meter/foto.py` (`MultiFotoField` + `simpan_foto`):

- **Isi berkas divalidasi Pillow dan formatnya dibatasi JPEG/MPO/PNG/WebP**,
  maks 10 foto × 10 MB sekali unggah; satu berkas salah = tidak ada yang
  disimpan. EPS/BMP/TIFF ditolak walau Pillow bisa membukanya. Jangan membuat
  `FotoKwhMeter` dari berkas unggahan tanpa lewat field itu — `objects.create()`
  tidak menjalankan validator (pelajaran BA `.exe`).
- Thumbnail 480 px dibuat saat unggah (`devices.photo_utils.make_thumbnail`)
  dan dipakai galeri/dashboard (`url_kecil`, jatuh ke foto asli bila gagal).
- **Hapus = soft delete** (siapa pun yang boleh mengelola kWh), berkas tetap di
  disk, dipulihkan dari Admin → Foto kWh Meter → "Pulihkan". Berkas + thumbnail
  baru dibuang saat barisnya dihapus permanen (`kwh_meter/signals.py`,
  `on_commit`). Query baru wajib `is_deleted=False` sendiri.
- Dashboard "Kelengkapan Foto" dan filter daftar `?foto=belum|ada` memakai
  aturan yang sama (`views._punya_foto()`): foto yang terhapus tidak dihitung.

**Pemilik Aset (`PemilikAset`)** — pilihan "aset ini dimiliki oleh siapa",
diisi Administrator di **Admin → kWh Meter → Pemilik Aset** (nama, keterangan,
urutan, aktif), bukan di kode. `KwhMeter.pemilik` opsional (`PROTECT`: pemilik
yang masih dipakai tidak bisa dihapus — nonaktifkan saja). Form hanya
menawarkan pemilik **aktif**, kecuali pemilik lama meter yang sedang diedit
tetap ada di pilihan; tanpa itu menyimpan form akan diam-diam mengosongkan
pemiliknya. Dashboard "Kepemilikan Aset" dan filter `?pemilik=<id>|kosong`.

---

## Header Keamanan — CSP, Permissions-Policy & header tambahan (`fasop/security_headers.py`)

Muncul dari pemindaian securityheaders.com (9 Okt 2026, nilai D): dua header
yang belum ada saat itu adalah `Content-Security-Policy` dan
`Permissions-Policy`. Kebijakannya di `fasop/settings.py` (blok "Header
keamanan"); `fasop/security_headers.py` hanya memasangnya ke respons. Dijaga
`fasop/tests_security_headers.py`.

**CSP memakai fitur bawaan Django 6** (`SECURE_CSP` / `SECURE_CSP_REPORT_ONLY`),
dibungkus middleware sendiri karena dua alasan:

- **Hanya respons HTML yang diberi CSP.** Yang paling penting
  `/service-worker.js`: service worker tunduk pada CSP RESPONS SKRIPNYA
  SENDIRI, bukan CSP halaman. Service worker FASOP mengambil ulang aset CDN
  (Bootstrap, Chart.js, font) lewat `fetch()`; kalau skripnya ikut membawa
  `connect-src` halaman, semua fetch itu ditolak dan **setiap halaman kehilangan
  CSS/JS-nya sekaligus**. Middleware bawaan Django memasang header ke semua
  respons — jangan diganti kembali ke sana (dijaga tes).
- **Halaman pemutar EZUIKit mendapat kebijakan yang diperluas**
  (`CSP_TAMBAHAN_EZVIZ`), dipasang di view dengan `izinkan_ezviz(response)` —
  saat ini `session_detail` cabang Ezviz dan `session_grid` (Multi View).
  EZUIKit memuat decoder wasm dari `openstatic.ys7.com` ke dalam worker `blob:`
  (worker blob mewarisi CSP halamannya, jadi `importScripts` di dalamnya ikut
  `script-src`) dan membuka websocket ke server stream yang ditunjuk cloud
  Ezviz saat pemutaran — host-nya berbeda per region/kamera, karena itu
  `connect-src https: wss:`. Izin itu sengaja **tidak** dibuka untuk seluruh
  FASOP. Halaman baru yang memakai `ezviz-player.js` wajib memanggil
  `izinkan_ezviz()`, kalau tidak pemutarnya diam di "memuat".

Yang perlu diketahui saat mengubahnya:

- **`'unsafe-inline'` di `script-src`/`style-src` belum bisa dilepas** —
  template FASOP memuat ratusan `<script>` inline, handler `onclick=`, dan
  ribuan atribut `style=`. Kebijakannya tetap menutup yang bernilai: skrip dari
  domain di luar daftar, `<object>`/`<embed>`, `<base>` yang dibajak, dan form
  yang dikirim ke luar. Melepas `'unsafe-inline'` berarti memindahkan semua
  skrip inline ke berkas/nonce lebih dulu.
- **Library front-end disimpan sendiri di `static/vendor/`, bukan dari CDN.**
  jsdelivr/unpkg menyajikan paket npm APA SAJA, jadi mengizinkan host-nya di
  CSP berarti penyerang bisa memuat library lama bercelah dari host yang sama
  untuk melewati CSP ("script gadget") — itulah yang ditandai scanner. Isinya:
  Bootstrap 5.3.2, bootstrap-icons 1.11.3, tom-select 2.3.1, Chart.js 4.5.1,
  chartjs-plugin-datalabels 2.2.0, Leaflet 1.9.4, Konva 9.3.22, qrcodejs
  1.0.0 — masing-masing dengan LICENSE-nya.
  - **Font juga disajikan sendiri** (sejak Okt 2026), bukan dari Google Fonts:
    `static/fonts/fasop-fonts.css` + berkas woff2 dari paket Fontsource di
    `static/vendor/@fontsource*/` (DM Sans & JetBrains Mono variable, Barlow
    300–900, Barlow Condensed 700–900; subset latin + latin-ext; lisensi OFL
    di sampingnya). Karena itu `style-src`/`font-src` kini hanya `'self'`, dan
    pengunjung — termasuk landing page yang terbuka untuk publik — tidak lagi
    dikirim ke Google. Nama keluarganya **sengaja sama dengan nama Google**
    (`'DM Sans'`, bukan `'DM Sans Variable'` bawaan CSS Fontsource), jadi
    `font-family` di template tidak perlu diubah. Satu berkas CSS untuk keempat
    keluarga tidak membuat halaman mengunduh semuanya: browser hanya mengambil
    `@font-face` yang dipakai teks halaman itu, per rentang unicode. Halaman
    baru cukup `<link href="{% static 'fonts/fasop-fonts.css' %}" rel="stylesheet">`;
    bobot/keluarga baru ditambahkan di CSS itu. Dijaga
    `test_tidak_ada_google_fonts` (termasuk `<link rel="preconnect">`) dan
    `test_berkas_font_yang_dirujuk_ada` — font yang salah path jatuh diam-diam
    ke font sistem tanpa error di mana pun.
  - **Path-nya meniru path CDN, lengkap dengan versi persis**
    (`vendor/chart.js@4.5.1/dist/chart.umd.min.js`). Menambah/memperbarui
    library: `npm pack <paket>@<versi>`, salin file yang dipakai + LICENSE ke
    folder ber-versi baru, ganti rujukan `{% static %}`-nya. Jangan menimpa
    isi folder versi lama — nama folder itulah yang membuat cache browser
    tidak menyajikan file basi.
  - **`.gitignore` mengabaikan semua folder `dist/`**; pengecualian
    `!static/vendor/**/dist/` di sana wajib dipertahankan. Tanpanya file
    Bootstrap/Chart.js/Leaflet tidak pernah ter-commit, padahal di laptop yang
    menyalinnya semuanya terlihat jalan. Di checkout baru, gejalanya tertangkap
    `test_berkas_vendor_yang_dirujuk_ada`.
  - **Deploy yang mengubah `static/vendor/` WAJIB `collectstatic`.** Tanpa itu
    SELURUH tampilan kehilangan CSS/JS-nya sekaligus — bukan satu halaman.
    Pelajaran yang sama dengan `popup.js` di atas: begitu berkas statis tidak
    terserve, satu-satunya jejaknya ada di console browser.
  - Dulu 22 halaman memuat `chart.js` dari CDN **tanpa nomor versi** (selalu
    versi terbaru) dan 5 halaman lain memakai 4.4.x; semuanya kini 4.5.1.
  - `CspTemplateTest` gagal kalau template memuat `<script src>`/stylesheet dari
    host yang tidak diizinkan CSP, dan `test_tidak_ada_cdn_npm_publik` gagal
    kalau "perbaikannya" berupa menambahkan CDN itu lagi ke CSP.
    `test_berkas_vendor_yang_dirujuk_ada` menangkap salah ketik path vendor.
    Skrip yang dimuat dinamis dari JS tidak terpindai — periksa console.
- **`img-src` hanya `'self' data: blob:` + tile peta Leaflet
  (`tile.openstreetmap.org`).** Semua foto FASOP adalah `ImageField` di
  `/media/`. Halaman Ezviz mendapat `img-src https:` lewat `CSP_TAMBAHAN_EZVIZ`
  karena gambar tema EZUIKit ikut konfigurasi dari cloud. Sumber peta/gambar
  luar baru harus ditambahkan di sana.
- **Peta dasar hanya didefinisikan di `devices/_peta_dasar_js.html`**
  (`petaDasar()`, dipakai Daftar Site & Peta Jaringan). Dulu CARTO, yang sejak
  Des 2026 mewajibkan API key dan mengirim gambar "API KEY REQUIRED" (HTTP 200,
  tanpa error). OpenStreetMap tanpa key tapi menolak permintaan tanpa Referer,
  sedangkan `SECURE_REFERRER_POLICY` FASOP `same-origin`; karena itu
  `referrerPolicy` di tile-nya wajib dipertahankan. Dijaga
  `devices/tests_peta_dasar.py`.
- **Host Cloudflare Web Analytics ikut diizinkan**
  (`static.cloudflareinsights.com` + `cloudflareinsights.com`) — skripnya
  disisipkan Cloudflare di edge, tidak ada di template, jadi tidak akan pernah
  tertangkap `CspTemplateTest`. Web Analytics memang dipakai (Core Web Vitals
  per halaman); menghapus host-nya membuat datanya berhenti masuk tanpa error
  di mana pun. Fitur Cloudflare lain yang menyisipkan skrip dari host baru
  harus ditambahkan manual.
- **Rocket Loader dimatikan di Cloudflare (Okt 2026) dan `ajax.cloudflare.com`
  dikeluarkan dari CSP.** Rocket Loader mengubah urutan eksekusi skrip — itu
  yang dulu membuat pemutar Ezviz gagal (lihat "Live Streaming — Sumber Ezviz").
  Kalau suatu saat dinyalakan lagi tanpa mengembalikan host-nya, SELURUH skrip
  halaman berhenti jalan. Atribut `data-cfasync="false"` di template streaming
  sengaja dibiarkan sebagai jaring pengaman. Dijaga
  `test_rocket_loader_tidak_diizinkan_web_analytics_tetap`.
- **`frame-ancestors` sengaja tidak diisi.** Begitu ada, browser mengabaikan
  `X-Frame-Options` sama sekali; perlindungan clickjacking tetap dipegang
  X-Frame-Options (DENY, dan SAMEORIGIN di view pratinjau BA).
- **`connect-src` memuat origin `MEDIAMTX_WHIP_URL`/`MEDIAMTX_WHEP_URL`**,
  dihitung saat settings dimuat — WHIP/WHEP adalah `fetch()` langsung dari
  browser ke MediaMTX. Mengganti URL MediaMTX di `.env` cukup restart.
- **Tidak ada `upgrade-insecure-requests`**: FASOP juga dibuka lewat HTTP di
  IP internal, dan di sana direktif itu mengubah aset same-origin jadi https
  yang tidak dilayani.
- **Halaman rusak karena CSP?** Set `CSP_MODE=report-only` di `.env` lalu
  restart (kedua pool gunicorn): pelanggaran hanya dilaporkan di console
  browser ("Refused to load … violates the following Content Security Policy
  directive"), sementara host-nya ditambahkan. `off` mematikan CSP sama
  sekali; nilai lain menggagalkan start-up (`ImproperlyConfigured`), supaya
  salah ketik tidak diam-diam mematikan CSP.

**Permissions-Policy** (`PERMISSIONS_POLICY`): `camera`/`microphone` hanya
`(self)` karena Live Streaming memakainya (kamera teknisi, talkback pengawas);
`fullscreen` `(self)` untuk EWS & pemutar Ezviz; sisanya dimatikan `()`.
Halaman baru yang butuh fitur lain (mis. geolocation) harus mengubahnya di
sana — API yang ditolak kebijakan ini gagal tanpa pesan di layar.

**Header tambahan** (`HEADER_TAMBAHAN`, dipasang `HeaderTambahanMiddleware` ke
SEMUA respons — HTML, JSON, PDF, foto — tanpa menimpa header yang sudah diisi
view):

- **`X-Robots-Tag: noindex, nofollow` adalah bawaan, dan hanya landing page yang
  dikecualikan** (`boleh_diindeks(response)` di view-nya). FASOP punya halaman
  publik bertoken tanpa login — status gangguan, peralatan lewat QR
  (`device_public`), kesiapan inspeksi, fiber optic — yang tautannya bisa
  tersebar dan berisi data peralatan. Menandai satu per satu berarti halaman
  publik berikutnya lupa ditandai; dengan bawaan noindex, halaman baru
  otomatis aman. Respons yang BOLEH muncul di Google wajib memanggil
  `boleh_diindeks()` secara eksplisit.
- **`Cross-Origin-Resource-Policy: same-site`**: situs lain tidak bisa
  menyematkan foto/PDF/JSON FASOP. `same-site`, bukan `same-origin`, supaya
  `media.<domain>` (MediaMTX) tetap boleh. Konsumen API server-side (n8n, Apps
  Script) tidak terpengaruh — CORP hanya ditegakkan browser.
- **`X-Permitted-Cross-Domain-Policies: none`** — kebijakan lintas-domain
  Flash/Acrobat, tidak dipakai.
- **`Cross-Origin-Embedder-Policy` sengaja TIDAK dipasang.** `require-corp`
  memblokir tile peta Leaflet dan CDN decoder Ezviz. (COEP juga
  syarat SharedArrayBuffer untuk decoder multi-utas EZUIKit — kalau suatu saat
  dicoba, itu eksperimen khusus halaman Ezviz dengan `credentialless`, bukan
  header global.)

**HSTS dikirim Django sendiri, bukan Cloudflare.** `SECURE_HSTS_SECONDS`
(1 tahun) + `INCLUDE_SUBDOMAINS` + `PRELOAD` di blok `if not DEBUG` settings.py;
Django hanya memasangnya pada permintaan yang ia anggap aman (`X-Forwarded-Proto:
https`), dan produksi memang meneruskan header itu dengan benar (terverifikasi
14 Okt 2026: `strict-transport-security: max-age=31536000; includeSubDomains;
preload`). Catatan lama di sini — bahwa HSTS tidak pernah keluar di belakang
Cloudflare Tunnel karena `$scheme` selalu `http` — keliru untuk produksi; ia
didasarkan pada contoh nginx di `deploy/`, bukan server block yang sebenarnya.
Konsekuensinya:

- **HSTS di dashboard Cloudflare tidak perlu dinyalakan** — satu sumber header
  lebih mudah diatur daripada dua yang bisa saling menimpa.
- **`includeSubDomains` berarti SEMUA subdomain wajib bisa dibuka lewat HTTPS**
  di browser yang pernah membuka FASOP, selama setahun. Subdomain baru yang
  hanya jalan di HTTP (mis. diarahkan ke IP internal) akan gagal dibuka.
- **`preload` di header saja tidak berbuat apa-apa.** Efeknya baru ada kalau
  domain didaftarkan di hstspreload.org, dan itu praktis tidak bisa dibatalkan
  — jangan daftarkan sebelum semua subdomain pasti HTTPS.
- Redirect HTTP→HTTPS ditangani **Always Use HTTPS** di Cloudflare. Akses lewat
  HTTP di IP internal tidak pernah lewat Cloudflare dan tidak membawa HSTS
  (browser memang mengabaikan HSTS di HTTP dan di alamat IP).

---

## IP Klien di Belakang Proxy (`fasop/client_ip.py`)

`ip_klien(request)` adalah **satu-satunya** tempat FASOP menentukan IP
pengguna. Ia dipakai log login (`devices.signals` → `UserLoginLog`), audit log
(`auditlog.utils.log_action`), IP terakhir kunci API (`api.auth`), dan
penguncian login django-axes (`AXES_CLIENT_IP_CALLABLE`). Jangan membaca
`X-Forwarded-For` atau `REMOTE_ADDR` sendiri di kode baru. Dijaga
`fasop/tests_client_ip.py`.

Kedua jalur masuk produksi lewat nginx di server yang sama, jadi
`REMOTE_ADDR` di Django **selalu 127.0.0.1**:

```
internet        → Cloudflare → cloudflared → nginx → gunicorn
kantor (http IP) →                           nginx → gunicorn
```

Dua cara lama yang keliru, dan keduanya pernah dipakai bersamaan sampai
Okt 2026:

- **django-axes membaca `REMOTE_ADDR`** (ipware tidak terpasang). Semua
  percobaan login tercatat dari 127.0.0.1, jadi kunci "username + IP" praktis
  jadi kunci per-username. Siapa pun dari internet bisa mengunci akun
  superuser dengan 5x salah password, dan kuncinya tidak lepas sendiri karena
  `AXES_COOLOFF_TIME` tidak diatur. Di admin, IP percobaan login semuanya
  terlihat 127.0.0.1.
- **Log login & audit log membaca elemen PERTAMA `X-Forwarded-For`.** Elemen
  itu ditulis pengirim sendiri — Cloudflare dan nginx MENAMBAHKAN alamat di
  belakangnya, tidak menimpa — jadi IP di log itu bisa dikarang siapa saja.
  Itulah sebabnya log login superuser terlihat "benar" sementara axes tidak:
  keduanya membaca sumber yang berbeda.

Aturannya sekarang: header hanya dipercaya kalau permintaan datang dari
`PROXY_TEPERCAYA` (bawaan `127.0.0.1,::1`; `REMOTE_ADDR` kosong = unix socket
= lokal). `X-Forwarded-For` dibaca dari **kanan**, melompati proxy tepercaya,
dan alamat pertama yang bukan proxy itulah pengguna. Bagian kiri yang
dikarang pengirim tidak pernah tercapai.

Yang perlu diketahui saat mengubahnya:

- **Bergantung pada nginx `proxy_set_header X-Forwarded-For
  $proxy_add_x_forwarded_for;`** (menambahkan). Kalau nginx menimpa header itu
  dengan `$remote_addr`, jalur Cloudflare akan tercatat 127.0.0.1 lagi.
- **`CF-Connecting-IP` sengaja tidak dipakai.** Di jalur kantor permintaan
  tidak lewat Cloudflare, jadi header itu bisa diisi siapa saja di jaringan
  internal.
- **Proxy di host/container lain wajib didaftarkan.** Kalau cloudflared jalan
  di Docker, nginx melihatnya sebagai 172.17.x.x dan semua pengguna internet
  tercatat dengan alamat itu. Tambahkan ke `PROXY_TEPERCAYA`
  (`127.0.0.1,::1,172.17.0.0/16`) lalu restart.
- **`/cek-ip/` (superuser saja, 404 untuk yang lain)** menampilkan header yang
  benar-benar sampai ke Django beserta `ip_klien` hasilnya. Buka dari internet
  DAN dari jaringan kantor setelah mengubah nginx/cloudflared; `ip_klien` harus
  sama dengan IP Anda sendiri.
- **Deploy pertama perbaikan ini melepas semua kunci axes lama.** Baris
  `AccessAttempt` lama tercatat dengan IP 127.0.0.1 dan tidak lagi cocok
  dengan IP sebenarnya. Bersihkan dengan `python manage.py axes_reset` supaya
  daftar di admin tidak menyesatkan. IP lama di `UserLoginLog`/`AuditLog`
  tetap seperti tercatat (elemen pertama XFF) — tidak bisa diperbaiki mundur.

---

## Landing Page (`/` untuk pengunjung yang belum login)

`devices.views.beranda` melayani `/`: pengunjung anonim mendapat
`devices/templates/devices/landing.html`, yang sudah login langsung ke
`dashboard()` seperti sebelum landing page ada. Nama URL-nya **tetap
`dashboard`**, jadi `reverse('dashboard')`, `LOGIN_REDIRECT_URL = '/'`, dan
bookmark siapa pun tidak berubah. Middleware pembatas peran hanya menyentuh user
yang sudah login, jadi Operator tetap mendapat dashboard operator (`/` ada di
`ALLOWED_EXACT`-nya) dan Opsis/UP2D/Dispatcher/Vendor tetap dialihkan seperti
biasa. Aset statisnya di `static/landing/` (`landing.css`, `landing.js`) plus
logo kecil `static/img/*_sm.webp`. Dijaga `devices/tests_landing.py`.

Yang perlu diketahui saat mengubahnya:

- **Tidak ada data operasional apa pun di halaman ini** — tidak ada MW,
  frekuensi, nama GI, jumlah peralatan, peta, atau screenshot dashboard.
  Halaman ini terbuka untuk seluruh internet. Ilustrasi jaringan di hero
  sengaja **abstrak** (koordinat karangan di `landing.js`), bukan peta GI.
- **Dirender tanpa request** (`render_to_string` tanpa `RequestContext`), jadi
  context processor — beberapa query per halaman — tidak ikut jalan untuk tiap
  pengunjung anonim dan bot. Satu-satunya query yang mungkin terjadi adalah
  pengumuman yang sudah di-cache. `test_tanpa_query_selain_pengumuman`
  menjaganya, dan sekaligus menjaga bahwa tidak ada data dari database yang
  ikut tergambar. Konsekuensinya variabel context processor (`user`,
  `csrf_token`, dsb.) **tidak tersedia** di template ini — kalau suatu saat
  perlu form, pakai halaman `/login/`, jangan menambahkannya di sini.
- **Halaman pertama FASOP yang lolos CSP tanpa `'unsafe-inline'`:** tanpa
  `<script>` inline, handler `on*=`, maupun atribut `style=""` (dijaga tes).
  Pertahankan itu — ia contoh untuk proyek melepas `'unsafe-inline'`.
  `landing.js` dimuat di `<head>` TANPA `defer` karena baris pertamanya
  memasang `<html class="js">`; animasi muncul-saat-digulir hanya
  menyembunyikan konten bila kelas itu ada. Kalau berkasnya gagal dimuat
  (collectstatic terlewat), isi halaman tetap terlihat — pelajaran yang sama
  dengan `popup.js`.
- **Pengumuman tampil sebagai banner, bukan pop-up**, memakai
  `PengumumanPemeliharaan.status()` + `sedang_tampil()` langsung.
  `untuk()` sengaja tidak dipakai karena ia menolak pengunjung anonim (pop-up
  modal di halaman login hanya menghalangi orang masuk); banner di landing
  tidak menghalangi apa pun, jadi rencana restart server sudah terbaca sebelum
  orang login. Menutup banner hanya berlaku di layar itu, tidak dicatat di
  sesi. Teks dari admin di-escape seperti biasa (dijaga tes).
- **Dirender dalam bahasa Indonesia** (`translation.override('id')`) karena
  `LANGUAGE_CODE` seluruh FASOP `en-us`; tanpa itu jadwal pengumuman tertulis
  "17 Oct 2026" di tengah halaman berbahasa Indonesia.
- **Nomor WhatsApp admin (`HELPDESK_WA`) terlihat publik** di tombol "Hubungi
  Admin". Kosongkan di `.env` untuk menyembunyikan tombolnya; halaman lalu
  menyarankan menghubungi admin di unit masing-masing. Nomor di tombol bantuan
  khusus Operator di `base.html` masih ditulis langsung di template itu.
- **Landing page BOLEH diindeks Google; halaman login TIDAK** (`noindex` di
  `registration/login.html`). Versi pertama landing memakai `noindex`, tapi itu
  justru menghapus FASOP dari hasil pencarian, padahal yang diinginkan adalah
  hasil pencarian yang menampilkan landing ini (https), bukan form login lama.
  Halaman di balik login memang tidak bisa diindeks (dipantulkan ke login).
  **Landing adalah satu-satunya respons FASOP tanpa `X-Robots-Tag: noindex`**
  — view-nya memanggil `boleh_diindeks()`; semua respons lain mendapat noindex
  dari `HEADER_TAMBAHAN` (lihat "Header Keamanan"). Pengecualiannya melekat
  pada respons landing, bukan pada alamat `/`: dashboard yang dilayani `/`
  untuk user yang sudah login tetap noindex (dijaga tes).
  `<link rel="canonical">` diisi dari `FASOP_PUBLIC_ORIGIN` supaya Google
  mencatat versi https; kosong = tanpa canonical. Karena halaman ini bisa
  muncul di Google, aturan "tanpa data operasional" di atas makin mutlak.
- **Verifikasi Google Search Console** (metode berkas HTML) dilayani
  `fasop/situs_views.py` di `/<nama>.html`, **hanya** untuk nama yang terdaftar
  di `GOOGLE_SITE_VERIFICATION`. Menjawab sembarang `googleXXXX.html` berarti
  siapa saja bisa mendaftar sebagai pemilik domain FASOP di Search Console
  mereka sendiri (dijaga `fasop/tests_situs.py`). Jangan hapus nilainya setelah
  terverifikasi — Google memeriksa ulang berkala, dan kepemilikannya dicabut
  begitu berkasnya hilang. Alternatif tanpa deploy: properti Domain dengan
  TXT record di DNS Cloudflare.
- **Aplikasi HP (PWA) Inspeksi tidak lewat `/`** (`start_url` =
  `/inspection/?source=pwa`), dan halaman ini sengaja tidak memasang manifest,
  supaya browser tidak menawarkan pemasangan aplikasi Inspeksi kepada
  pengunjung umum.
- Deploy yang mengubah `static/landing/` atau logonya wajib `collectstatic`.

---

## Live Streaming — External Infrastructure

The `streaming` app doesn't add any new pip packages — WebRTC is handled entirely by the browser and by external, separately-installed infrastructure (not part of `requirements.txt`, not started by `runserver`/gunicorn):

| Component | Role | Install |
|---|---|---|
| **MediaMTX** | Media server — WHIP (publish)/WHEP (playback) over WebRTC, RTSP internally, records to fMP4 | Binary release from `github.com/bluenviron/mediamtx`, run as its own systemd service (`deploy/mediamtx.service` template, `deploy/mediamtx.yml` config template) |
| **coturn** | TURN/STUN relay — required for field technicians' phones behind mobile carrier CGNAT | `apt install coturn` (`deploy/turnserver.conf.example`) |
| **ffmpeg** | Server-side recording transcode: browsers always publish WebRTC video as VP8, but MediaMTX's fMP4 recorder doesn't implement VP8 — a local `ffmpeg` process (spawned by MediaMTX's `runOnReady` hook per live session) reads the raw feed over loopback RTSP and republishes it as H.264 to a separate `<key>-rec` path, which is what actually gets recorded | `apt install ffmpeg` — **hard dependency**, recording produces nothing at all without it (not just audio-only) |
| **Cloudflare Tunnel** (`cloudflared`) | How the FASOP production deployment exposes MediaMTX's WebRTC HTTP endpoint (`:8889`) to the public internet without opening inbound ports directly; runs QUIC (`TUNNEL_TRANSPORT_PROTOCOL=auto` in the systemd drop-in installed by `deploy/setup_cloudflared.sh`), which survives the NAT resets on the office WAN that kept breaking HTTP/2 connections. QUIC only connects because FortiGate policy 48 exempts tunnel traffic from the UTM on outbound policy 7 — error 1033 / putus-sambung: see "Cloudflare Tunnel — Error 1033" below | Already deployed for the main FASOP domain; a second public hostname is added for the media subdomain via the Cloudflare Zero Trust dashboard (Networks → Tunnels → Public Hostname), **not** by editing the local `config.yml` if the tunnel is dashboard-managed |
| nginx (alternative) | If a domain+cert already exists for FASOP and Cloudflare Tunnel isn't used, nginx can instead reverse-proxy HTTPS to MediaMTX on `localhost:8889` | See `deploy/nginx-mediamtx.conf.example` |
| nginx (optional, recordings) | Faster recording playback — nginx serves the recording file bytes directly (`X-Accel-Redirect`, including Range requests for seeking) instead of Django/gunicorn streaming them manually. Opt-in, off by default | Add a `location /internal-recordings/ { internal; alias <STREAMING_RECORDINGS_ROOT>/; }` snippet to the **existing** FASOP nginx server block, then set `STREAMING_USE_X_ACCEL_REDIRECT=True` — see `deploy/nginx-recordings-x-accel.conf.example` |

Setup script: `bash deploy/setup_streaming.sh` — idempotent, generates `deploy/mediamtx.generated.yml` (gitignored, contains secrets) from the `deploy/mediamtx.yml` template + `.env`, checks for `ffmpeg`, sets up the `purge_old_recordings` cron. **`mediamtx.generated.yml` is rewritten from scratch on every run** — never hand-edit it directly (origin/TURN values in particular have been lost this way before); all environment-specific values belong in `.env` (see table above) so re-running the script is always safe. Full walkthrough: `deploy/DEPLOY_CHECKLIST.md`.

---

## Live Streaming — Sumber Ezviz & Multi View

Sebuah sesi live sekarang punya **dua sumber video yang jalurnya berbeda
total**, dipilih teknisi di modal "Mulai Live" (`LiveSession.sumber`):

| | `perangkat` (bawaan) | `ezviz` |
|---|---|---|
| Video | kamera HP/laptop teknisi | kamera CCTV di cloud Ezviz |
| Jalur | browser → WHIP → MediaMTX → WHEP → penonton | browser penonton → cloud Ezviz (EZUIKit), **tidak lewat server FASOP** |
| Direkam FASOP | ya (`recording_path`, purge 7 hari) | **tidak** — rekaman ada di cloud/SD card kamera |
| Talkback pengawas | MediaMTX | MediaMTX (sama persis) |

Konsekuensi yang gampang terlupa: **sesi Ezviz tidak akan pernah punya
rekaman di FASOP**, dan itu bukan bug. Kartu "Rekaman" di halamannya menyebut
ini supaya tidak ada yang mencari file yang memang tidak pernah ditulis. Kalau
suatu saat rekaman Ezviz dibutuhkan, jalurnya bukan menambal `recording_path`
melainkan menarik stream Ezviz ke MediaMTX lebih dulu — keputusan yang sengaja
ditunda karena latensi HLS Ezviz 10–20 detik.

**Talkback tetap lewat MediaMTX, bukan fitur 对讲 EZUIKit.** EZUIKit punya
tombol talk bawaan, tapi itu bicara ke **speaker kameranya** — terdengar semua
orang di lokasi. Yang dibutuhkan pengawas adalah bicara ke telinga teknisi
pembuka sesi, jadi jalurnya sama dengan sesi kamera perangkat.

### Sesi live vs sesi yang benar-benar tersiar

`LiveSession.status` **tidak** memberitahu apakah ada video yang mengalir — ia
hanya berubah kalau ada yang menekan "Akhiri Live". Begitu halaman teknisi
ter-refresh, ditekan back, atau tabnya tertutup, WHIP publish-nya mati tapi
barisnya tetap `live`: sesi tampil "Sedang Live" ke semua orang padahal kosong,
dan satu-satunya orang yang bisa mengakhirinya sudah pergi dari halaman itu.

Yang menjawab pertanyaan "apakah ada yang dikirim sama sekali" adalah
**`publisher_last_seen`**, diisi `POST /streaming/<pk>/siaran-heartbeat/` dari
browser teknisi tiap 10 detik **selama WHIP publish hidup**. Jangan
tertukar dengan `session_heartbeat` — itu menghitung PENONTON, pertanyaan yang
berbeda:

| | `session_heartbeat` | `publisher_heartbeat` |
|---|---|---|
| Dikirim oleh | setiap penonton | hanya teknisi pemilik sesi |
| Menjawab | berapa orang menonton | apakah ada video yang dikirim |
| Menyimpan ke | `LiveViewerHeartbeat` | `LiveSession.publisher_last_seen` |

Turunannya: `siaran_aktif` (live **dan** kabar penyiar belum basi) dan
`pernah_tersiar`. Keduanya dipakai halaman siaran, penonton, daftar, dan
Multi View — jangan menghitung ulang aturannya di template.

Yang perlu diketahui saat mengubahnya:

- **`berhenti=1` mengosongkan penandanya seketika**, dikirim lewat
  `navigator.sendBeacon` di `pagehide`. `fetch` biasa dibatalkan browser begitu
  navigasi mulai — justru di saat itulah kabar ini paling dibutuhkan. Tanpa
  jalur ini, sesi tetap terlihat menyiar selama `PUBLISHER_STALE_SECONDS`
  berikutnya walau tabnya sudah ditutup rapi.
- **Sesi Ezviz selalu `siaran_aktif`.** Tidak ada browser yang mem-publish;
  videonya dari cloud, jadi tidak ada yang bisa "putus" di sisi FASOP. Sesi
  Ezviz karena itu juga **tidak pernah** diakhiri otomatis.
- **Halaman siaran menyambung ulang sendiri** kalau `pernah_tersiar` — dan hanya
  kalau itu. Sesi yang baru dibuat tetap menunggu teknisi memilih kamera dulu.
- **Halaman siaran memoll status sejak dibuka**, bukan hanya setelah menekan
  "Mulai Kirim": teknisi bisa berdiam lama sebelum menyiar, dan selama itu
  sesinya mungkin sudah ditutup dari tempat lain. Kalau tidak dipoll, tombol
  "Mulai Kirim" tetap terlihat bisa ditekan padahal MediaMTX pasti menolaknya
  (webhook auth mensyaratkan sesi masih live) dan yang terlihat cuma
  "HTTP 401".

### Pembersihan sesi terbengkalai

`LiveSession.akhiri_yang_terbengkalai()` — satu `UPDATE`, dipanggil sambil lalu
dari halaman daftar & API Multi View. **Sengaja bukan cron**: kondisinya hanya
perlu benar saat ada yang melihat daftarnya.

Dua ambang, dan bedanya penting:

| Keadaan | Ambang | Alasan |
|---|---|---|
| Pernah menyiar lalu hilang | `PUBLISHER_ABANDON_SECONDS` (5 menit) | jelas terbengkalai — publisher-nya sudah mati |
| Belum pernah menyiar sama sekali | `NEVER_STARTED_ABANDON_SECONDS` (30 menit) | teknisi lazim menekan "Mulai Live" dari kantor lalu berjalan dulu ke peralatannya |

Menyamakan keduanya ke 5 menit adalah jebakan yang gampang: sesi sudah ditutup
tepat saat teknisi akhirnya siap menekan "Mulai Kirim", dan publish-nya ditolak
MediaMTX karena sesinya tidak lagi `live`.

Teknisi pemilik sesi (dan superuser) juga punya tombol **Akhiri** langsung di
halaman daftar, plus **Akhiri Sesi** di halaman siaran yang terlihat sebelum
menyiar. Sebelumnya tombol akhiri hanya ada di overlay video dan baru muncul
setelah siaran jalan — teknisi yang halamannya ter-refresh benar-benar tidak
punya cara menutup sesinya sendiri.

### Kredensial: `.env` atau halaman admin

`streaming.models.konfigurasi_ezviz()` adalah **satu-satunya** sumber nilai
efektif appKey/appSecret/host — jangan membaca `settings.EZVIZ_*` langsung,
kalau tidak perubahan dari halaman admin akan diam-diam diabaikan di satu
jalur. Urutannya: baris `PengaturanEzviz` (pk=1, disunting di **Admin →
Streaming → Pengaturan Ezviz**) → `.env`. Kolom yang DIKOSONGKAN jatuh ke
`.env`, jadi pemasangan lama tidak berubah perilakunya.

Gunanya bukan sekadar kenyamanan: mengganti kredensial jadi tidak butuh akses
SSH, dan halamannya menampilkan masa berlaku token beserta region yang sedang
dipakai.

Dua hal yang menjaganya tidak menyesatkan:

- **Mengganti kredensial membuang token lama.** Token berumur ~7 hari; tanpa
  dibuang, token milik akun sebelumnya tetap dipakai seminggu penuh dan
  perubahan di halaman itu terlihat "tidak berpengaruh".
- **Barisnya di-cache per proses `TTL_CACHE` detik**, seperti
  `opsis.ModePemeliharaan.status()`. Host ezopen dirakit per kamera per poll
  Multi View — satu query per pemanggilan akan terasa.

**appKey & appSecret TIDAK kedaluwarsa.** Yang berumur ~7 hari adalah
`accessToken`, dan `ambil_access_token()` sudah memperbaruinya sendiri dengan
margin 1 jam. Kalau ada gejala "berhenti jalan setelah seminggu", periksa
pembaruan token itu — bukan kredensialnya.

### Klien Ezviz (`streaming/ezviz.py`)

Satu-satunya tempat FASOP bicara HTTP ke `open.ys7.com`. Dua hal yang menjaga
modul ini tidak menjadi sumber masalah sendiri:

- **`accessToken` disimpan di baris DB (`EzvizToken` pk=1), bukan cache proses.**
  FASOP jalan multi-worker gunicorn; dengan cache lokal tiap worker meminta
  token sendiri dan endpoint `/api/lapp/token/get` gampang kena rate limit.
  Token dianggap basi 1 jam sebelum `expire_at` — kalau menunggu benar-benar
  kedaluwarsa, sesi yang sedang diputar mati di tengah jalan.
- **Kalau pembaruan token GAGAL tapi token lama belum benar-benar habis,
  token lama tetap dipakai.** Aturan Ezviz: token berlaku 7 hari dan token
  baru TIDAK membatalkan yang lama, jadi memakai yang lama nol risiko —
  sedangkan menyerah akan memadamkan semua kamera hanya karena cloud Ezviz
  tersendat beberapa detik. Margin 1 jam di atas berarti jendela pemulihan itu
  biasanya masih puluhan menit. Pengecualiannya `paksa_baru=True`, yang
  dipakai justru karena Ezviz sendiri menolak token itu.
- Aturan Ezviz yang menjadi dasar keduanya: token berlaku 7 hari dan masa itu
  tidak bisa diubah; token boleh dipakai ulang selama masih sah; dan tiap
  token punya siklus 7 hari sendiri sehingga mengambil yang baru tidak
  membatalkan yang lama (itu pula yang membuat balapan antar-worker aman).
  **appKey/appSecret sendiri tidak kedaluwarsa.**
- **Ezviz SELALU membalas HTTP 200** walau operasinya gagal; status sebenarnya
  ada di field `code` (`"200"` = sukses). Jangan pernah menyimpulkan sukses
  dari `resp.ok`.

**Token itu berlaku untuk SELURUH akun Ezviz, bukan per kamera** — memang
begitu bentuk yang disediakan Open Platform untuk EZUIKit. Karena itu
`/streaming/api/ezviz-token/` dijaga `require_streaming_access` (Teknisi & AM
saja), bukan sekadar `@login_required`, dan token tidak pernah ditanam di HTML.

### Daftar kamera (`KameraEzviz`)

Didaftarkan dari site admin **atau** ditarik dari akun Ezviz lewat tombol
**Sinkronkan Kamera Ezviz** (AM/superuser saja — sinkronisasi menyentuh master
data seluruh akun, sedangkan teknisi cukup memakai yang sudah terdaftar).
Yang menentukan video mana yang diputar hanya `serial` + `channel`; NVR berarti
satu serial dengan banyak baris channel.

**Host di dalam alamat `ezopen://` BUKAN `open.ys7.com` untuk akun
internasional** — walau seluruh dokumentasi Ezviz mencontohkan host itu.
Platform internasional menolaknya dengan `illegal parameter ezopen` (10001)
dan hanya menerima **`open.ezviz.com`**. Terbukti di akun region Singapura
UP2B: `open.ys7.com` DAN host region-nya sendiri (`isgpopen.ezvizlife.com`)
sama-sama ditolak untuk 5 dari 5 kamera; `open.ezviz.com` diterima semuanya.

`streaming.models.host_ezopen()` menyimpulkannya sendiri dari
`EZVIZ_API_BASE` (mengandung `ys7.com` → platform Tiongkok → `open.ys7.com`;
selain itu → `open.ezviz.com`), jadi pemasangan baru tidak perlu menemukannya
lagi. `EZVIZ_EZOPEN_HOST` menimpanya kalau suatu saat ada region yang tidak
mengikuti pola ini. Ingat bedanya: ini host di dalam STRING ezopen, sedangkan
host API ditentukan terpisah oleh `areaDomain`.

**Pemutaran jatuh ke decoder perangkat lunak satu utas.** EZUIKit butuh
SharedArrayBuffer untuk decoder multi-utas, dan itu hanya tersedia kalau
halaman cross-origin isolated (COOP+COEP) — yang tidak bisa dinyalakan begitu
saja di FASOP tanpa merusak resource lintas-origin lain. Di console terlihat
sebagai `Sab:false` lalu `not support V3hard and V3Soft, switch V3 to V1`.

Konsekuensinya nyata: satu stream utama 2K/4MP saja berat, sembilan sekaligus
tidak akan pernah mengejar — dan gejalanya bukan error melainkan kotak yang
memuat selamanya. Karena itu **Multi View selalu memakai sub-stream**
(`KameraEzviz.ezopen_url_sd`), stream utama hanya di halaman sesi tunggal.
Sama seperti cara kerja dinding CCTV sungguhan.

**"Stream terbuka" dan "gambar muncul" adalah dua hal berbeda.** Kalau stream
utama memakai H.265 sementara yang tersedia cuma decoder V1, pemutaran terbuka
mulus (`PlayM4_Play mpRet:00000000`) lalu diam tanpa satu frame pun — tanpa
error apa pun, hanya "memuat, harap tunggu" selamanya. Halaman sesi karena itu
menunggu `handleSuccess` selama `BATAS_FRAME_PERTAMA_MS` (12 detik), lalu
pindah sendiri ke sub-stream, dan kalau itu pun diam barulah menyimpulkan
codec-nya yang tidak didukung. Jangan mengandalkan `handleError` untuk kasus
ini: SDK tidak pernah melaporkannya sebagai error.

**Pemutar dimulai tanpa suara.** Browser memblokir autoplay bersuara sampai
ada interaksi pengguna, dan pemutar yang menunggu izin audio bisa tertahan di
"memuat" padahal streamnya sudah mengalir. Suara dinyalakan lewat tombol
speaker (template `pcLive`) atau tombol kotak di Multi View.

**Dua error di console yang TIDAK fatal** dan jangan dikejar: `wasm streaming
compile failed ... Expected 'application/wasm'` (CDN Ezviz sendiri; SDK jatuh
ke ArrayBuffer dan berhasil) dan `POST .../statistics.do/opensdk_ezuikit 404`
(telemetri Ezviz). Begitu juga `/api/service/appKey/get` yang 404 + CORS di
host region — pemutaran tetap lanjut. Yang menandakan stream BENAR-BENAR
jalan adalah `PlayM4_Play mpRet:00000000` dan `fileHead:49 4d 4b 48` ("IMKH").

**Enkripsi video kamera aktif secara bawaan pabrik.** Selama itu menyala,
stream hanya bisa diputar kalau kode verifikasi perangkat ikut dikirim di
alamatnya: `ezopen://<kode>@host/serial/channel.live` — segmen antara `//`
dan `@` dibaca EZUIKit sebagai `validateCode` (terverifikasi langsung di
`ezuikit.js`, bukan dari dokumentasi). Kodenya tercetak di stiker badan kamera
dan terlihat di aplikasi EZVIZ; diisikan di `KameraEzviz.kode_verifikasi`.

Alternatifnya mematikan enkripsi video dari aplikasi EZVIZ, tapi mengisi
kodenya lebih baik — enkripsi tetap menyala di jalur kamera→cloud. Catatan
keamanan yang jujur: kode itu ikut terkirim ke browser di dalam alamat ezopen
(memang begitu cara EZUIKit bekerja), jadi ia hanya sekuat pembatasan halaman
Live Streaming — Teknisi & AM.

**Huruf pada serial WAJIB kapital.** Ini aturan Ezviz, dan pelanggarannya
ditolak server dengan `illegal parameter ezopen` (kode 10001) — pesan yang
tidak menyebut serialnya sama sekali, jadi mustahil ditebak dari layar.
`KameraEzviz.save()` menormalkannya (kapital + buang spasi, channel kosong
jadi 1) supaya aturan itu ditegakkan di satu tempat, bukan di setiap perakit
URL. Kode 10001 itu datang dari server Ezviz lewat `/api/lapp/live/url/ezopen`
yang dipanggil EZUIKit di browser — **bukan** dari SDK, jadi jangan mencarinya
di `ezuikit.js`.

Tiga aturan `sinkron_kamera()` yang sengaja dipilih:

- **Nama/lokasi yang sudah ada tidak pernah ditimpa.** Nama dari Ezviz biasanya
  bawaan pabrik ("C6N"); yang berguna di FASOP adalah nama versi PLN.
- **Kamera baru dibuat aktif** — beda dari `ZabbixHost` yang dibuat cron tanpa
  ada yang memutuskan apa pun; di sini ada orang yang menekan tombolnya.
- **Kamera yang hilang dari cloud ditandai `status_cloud='hilang'`, tidak
  dihapus** — menghapus barisnya memutus tautan sesi live lama yang menunjuknya.

`status_cloud` tidak pernah dipakai memblokir pemutaran: status di cloud kadang
basi beberapa menit dan kamera yang dilaporkan offline masih sering bisa
ditarik streamnya.

### Multi View (`/streaming/multi-view/`)

Path lamanya, `/streaming/dinding/`, masih hidup sebagai **pengalihan
sementara (302, bukan 301)** supaya tautan yang terlanjur dibagikan atau
di-bookmark di layar ruang operasi tidak mati. Sengaja bukan 301: 301 disimpan
permanen di cache browser, jadi kalau path itu suatu saat dipakai untuk hal
lain, browser yang pernah membukanya tidak akan pernah menanyakannya lagi ke
server.

Semua sesi live sekaligus dalam satu layar grid — klik satu kotak untuk
memperbesar (2×2) sekaligus menyalakan suaranya. Kotak campur: sesi kamera
perangkat digambar dengan WHEP, sesi Ezviz dengan EZUIKit, di grid yang sama.

- **Isinya tidak datang dari context render**, melainkan dari
  `/streaming/api/sesi-live/` yang di-poll tiap 10 detik. Halaman ini dipasang
  di layar yang menyala berjam-jam; kalau isinya ditentukan saat render, layar
  itu membeku pada keadaan beberapa jam lalu tanpa ada yang sadar.
- **Sinkronisasinya berbasis SELISIH, bukan gambar ulang.** Menggambar ulang
  berarti memutus & menyambung semua koneksi tiap 10 detik — kamera berkedip
  hitam terus-menerus dan MediaMTX dibanjiri sesi WHEP yang langsung dibuang.
- **Heartbeat penonton menumpang query `?nonton=<hashid>,...` di endpoint yang
  sama.** Satu Multi View menonton sampai 9 sesi; heartbeat terpisah per kotak berarti
  9 POST tiap 10 detik dari satu tab saja.
- **Suara selalu eksklusif** — menyalakan satu kotak membisukan yang lain.
  Sembilan kamera berbunyi bersamaan tidak bisa didengarkan siapa pun, dan
  browser memang memblokir autoplay bersuara sampai ada klik pengguna.
- Batasnya `views.GRID_MAKS_TILE` (9). Tiap kotak = satu koneksi WebRTC atau
  satu decoder wasm EZUIKit; di atas angka itu laptop kantor mulai patah-patah.
  Sesi selebihnya tetap terdaftar dan bisa dibuka satu per satu.

### Berkas statis & template

- `streaming/static/streaming/ezuikit.js` — build UMD `ezuikit-js` v9.0.20
  (~4 MB) yang **di-vendor**, bukan dari CDN (proyek ini tidak punya langkah
  build Node). Global-nya `EZUIKit.EZUIKitPlayer`. Pustaka decoder-nya sendiri
  masih ditarik dari CDN Ezviz saat pemutaran, jadi browser penonton tetap
  butuh akses ke `open.ys7.com`.
- `streaming/static/streaming/ezviz-player.js` — pembungkus tipis: token
  diambil **sekali per halaman** (Promise yang dibagi semua kotak), dan bentuk
  opsi player sama di semua halaman supaya kamera yang jalan di satu halaman
  tidak gagal di halaman lain karena `env.domain` region berbeda.
- `streaming/templates/streaming/ezviz.html` melayani **ketiga peran** (teknisi
  pemilik, pengawas, viewer) dalam satu file — beda dari sesi kamera perangkat
  yang punya tiga template. Di sesi Ezviz tidak ada seorang pun yang
  mem-publish video dari browsernya, jadi yang berbeda per peran cuma
  tombolnya; memecah jadi tiga file hanya melahirkan tiga salinan logika
  pemutar yang harus dijaga tetap sama.

`EZVIZ_API_BASE` di server **harus sama** dengan `env.domain` yang dikirim ke
EZUIKit di browser (template mengirimkannya dari setting yang sama) — token
yang diminta dari satu domain region tidak dikenali domain region lain.

**Mengisi appKey/appSecret saja tidak cukup kalau akunnya bukan region
Tiongkok.** Bawaan `EZVIZ_API_BASE` adalah `https://open.ys7.com`, platform
Tiongkok yang sistem akunnya TERPISAH dari platform internasional. appKey yang
dibuat di console luar (mis. Singapura) akan ditolak di sana dengan kode
`10017` — dan pesan aslinya datang dalam bahasa Mandarin (`appKey不存在`) tanpa
menyebut host mana pun, sehingga terbaca seperti salah ketik appKey. Karena itu
`_panggil()` selalu menyebutkan host yang dihubungi di pesan errornya, dan kode
10017 diberi petunjuk region lewat `PETUNJUK_KODE`.

Bahasa pesan error bisa dipakai untuk memastikan host mana yang benar-benar
dihubungi: `open.ys7.com` membalas Mandarin, host `i*open.ezvizlife.com`
membalas Inggris.

**`EZVIZ_API_BASE` cukup menunjuk PLATFORM yang benar, bukan region persisnya.**
`/api/lapp/token/get` mengembalikan `areaDomain` — host region tempat token itu
satu-satunya berlaku — dan nilai itu disimpan di `EzvizToken.area_domain` lalu
dipakai `domain_aktif()` untuk semua panggilan berikutnya sekaligus dikirim ke
EZUIKit sebagai `env.domain`. Jadi token diminta ke host entry, tapi
`camera/list` dan pemutaran di browser mengikuti region yang ditentukan Ezviz
sendiri. Balasan tanpa `areaDomain` (ada di sebagian region) **tidak** menimpa
nilai lama dengan string kosong.

`KODE_TOKEN_BASI` hanya berisi `10002`. `10001` sengaja tidak ikut: dokumentasi
Ezviz menyebutnya "parameter is empty or incorrect format", jadi mengulanginya
dengan token baru cuma membakar satu permintaan token dan menyembunyikan bug
parameter yang sebenarnya.

**Halaman Ezviz memeriksa dulu apakah berkas pemutarnya termuat.** `ezuikit.js`
(~4 MB) dan `ezviz-player.js` adalah static file; kalau salah satunya tidak
terserve, satu-satunya jejaknya adalah `buatPemutarEzviz is not defined` di
console sementara halamannya diam saja. `periksaBerkasPemutar()` di
`ezviz.html` & `grid.html` menangkap itu, lalu **mengambil ulang URL-nya lewat
HEAD dan menampilkan status HTTP-nya**.

**Skrip pemutar tidak boleh diasumsikan sudah dieksekusi** saat skrip inline
halaman berjalan. `<script src>` biasa memang berurutan, tapi jaminan itu
hilang kalau ada optimizer di depan aplikasi yang mengubahnya jadi pemuatan
asinkron — Cloudflare Rocket Loader (dan FASOP memang di belakang Cloudflare)
melakukan persis itu. Gejalanya menyesatkan: berkas terkirim utuh, HTTP 200,
content-type benar, ukuran byte tepat, tapi globalnya belum ada. Karena itu
semua `<script>` streaming diberi `data-cfasync="false"` (opt-out resmi Rocket
Loader per tag) DAN `tungguBerkasPemutar()` menunggu globalnya muncul sampai
15 detik sebelum menyerah.

Halaman siaran lama tidak pernah menunjukkan gejala ini karena baru memanggil
fungsi `webrtc.js` setelah teknisi menekan tombol — jeda itu sudah cukup, dan
`viewer.html` kebetulan tertolong oleh retry 4 detiknya. Halaman Ezviz
memanggilnya begitu halaman dibuka, jadi ia yang pertama kali membongkar
masalah ini.

Statusnya penting, bukan hiasan: `collectstatic` yang belum jalan, `alias
/static/` nginx yang salah, izin berkas, dan berkas 4 MB yang terpotong di
proxy semuanya tampak identik dari layar (404 / 403 / 200-tapi-tidak-jalan),
dan menebaknya berarti menyuruh orang menjalankan perintah yang tidak
menyelesaikan apa pun — persis yang pernah terjadi: `collectstatic` disarankan
padahal berkasnya sudah lama ada di `staticfiles/` dan masalahnya di sisi
penyajian.

---

## Live Streaming — Sumber Kamera Action (RTMP) (`streaming.KameraRtmp`)

Sumber ketiga `LiveSession.sumber='rtmp'`: kamera action (DJI Osmo Action
lewat aplikasi DJI Mimo, juga GoPro/drone/OBS) mengirim **RTMP langsung ke
MediaMTX**, dan **sesi live terbuka sendiri** begitu kamera mulai mengirim —
tidak ada yang menekan "Mulai Live". DJI tidak punya API cloud seperti Ezviz;
satu-satunya jalur live dari kameranya adalah RTMP dari DJI Mimo (BLE SDK
resminya hanya mengatur rekam/mode/GPS, tanpa streaming). Mode webcam USB
tidak perlu fitur ini — itu sudah tercakup sumber `perangkat`.

```
DJI Mimo --RTMP--> MediaMTX kamera/<kunci>
                     └ runOnReady: deploy/kamera_rtmp_relay.sh
                         1. POST /streaming/webhook/kamera-rtmp/ aksi=mulai -> stream_key sesi
                         2. ffmpeg: video disalin, audio AAC->Opus -> live-<stream_key>
                         3. denyut tiap 10 dtk (aksi=denyut) -> publisher_last_seen
live-<stream_key> --> WHEP penonton, Multi View, rekaman (all_others) — sama dengan sesi HP
```

Kamera didaftarkan di **Admin → Streaming → Kamera Action (RTMP)**: nama,
lokasi, dan **teknisi penanggung jawab** (`pemilik`) — sesi tercatat atas
namanya. Alamat lengkap (`MEDIAMTX_RTMP_URL` + `kamera/<kunci>`) tampil di
halaman ubah admin dan di kartu "Kamera Action" halaman Live Streaming, **hanya
untuk pemiliknya dan superuser**. Dijaga `streaming/tests_kamera_rtmp.py`.

Yang perlu diketahui saat mengubahnya:

- **Kunci di path adalah satu-satunya kredensial kamera.** RTMP tidak menantang
  user/pass dan DJI Mimo hanya punya satu kolom alamat. Karena itu alamatnya
  disamarkan di layar, tidak dikirim ke penonton, dan path `kamera/<kunci>`
  **hanya boleh dibaca relay internal** (`mtx-internal`) — penonton membaca
  salinannya di `video_path` sesi. Alamat bocor → aksi admin "Buat kunci baru".
- **Password di payload webhook auth MediaMTX ada di field `password`, BUKAN
  `pass`** (`pass` hanya nama kunci `authInternalUsers` dan query RTMP). Sampai
  Des 2026 FASOP membaca `pass`, jadi kredensial `mtx-internal` tidak pernah
  lolos: relay kamera ditolak `403 not allowed` di uji pertama produksi, dan
  ffmpeg rekaman sesi kamera HP pun tidak bisa membaca feed mentahnya. Dijaga
  `test_payload_persis_seperti_dikirim_mediamtx`.
- **Webhook auth menolak publish browser ke `video_path` sesi rtmp.**
  `stream_key` terlihat di path yang dibaca setiap penonton; tanpa larangan ini
  penonton mana pun bisa menimpa video kamera dari browsernya. Yang boleh
  menulis ke sana hanya `mtx-internal`, dan hanya untuk sesi rtmp yang live.
- **Sesi rtmp memakai ulang aturan sesi perangkat, bukan aturan baru.**
  `publisher_last_seen` diisi denyut relay, jadi `siaran_aktif`, "Siaran
  terputus", dan `akhiri_yang_terbengkalai()` berlaku apa adanya. Kamera yang
  menyambung ulang sebelum `PUBLISHER_ABANDON_SECONDS` **melanjutkan sesi yang
  sama** (`KameraRtmp.mulai_siaran()`) — sinyal seluler yang putus sebentar
  tidak boleh melempar penonton ke sesi baru. `aksi=mulai` dikunci
  `select_for_update` per kamera supaya sambung-ulang beruntun tidak melahirkan
  dua sesi.
- **Semua orang, termasuk pemiliknya, MENONTON (`viewer.html`).** Tidak ada
  halaman siaran — videonya dari DJI Mimo. Tombol **Akhiri Sesi** ada di
  halaman tonton untuk pemilik & superuser; denyut berikutnya mendapat `410`
  dan relay berhenti. Kamera baru membuka sesi lagi saat live dimulai ulang
  dari DJI Mimo.
- **Tidak ada pengawas/talkback** — teknisinya tidak membuka FASOP, jadi
  suara pengawas tidak sampai ke siapa pun. `join_pengawas` menolaknya.
- **`start_session` tidak menerima `sumber=rtmp`** — sesi rtmp hanya lahir dari
  kamera (jatuh ke `perangkat`).
- **Audio wajib ditranskode AAC → Opus** (WHEP browser hanya Opus/G711/G722),
  jadi ffmpeg server butuh `libopus` — `setup_streaming.sh` memeriksanya.
  Video disalin (`-c:v copy`); kalau kamera mengirim H.264 ber-B-frame dan
  browser tidak menampilkan gambar, ganti `VIDEO_ARGS` di relay ke baris
  `libx264` yang sudah disiapkan.
- **TCP 1935 harus terbuka dari internet** — Cloudflare Tunnel yang dipakai
  WHIP/WHEP tidak meneruskan RTMP. Butuh IP publik + port forward (atau VPN).
  Tanpa itu kamera di lapangan tidak pernah sampai ke MediaMTX dan tidak ada
  jejak apa pun di FASOP.
- **Blok `"~^kamera/.+$"` di `mediamtx.yml` WAJIB di atas `all_others`**,
  kalau tidak ffmpeg rekaman ikut jalan di path kamera mentah. Path skrip relay
  (`/GANTI/PATH/KE/REPO/FASOP/deploy`) dan secret-nya diisi
  `setup_streaming.sh` — jalankan ulang skrip itu setelah menarik perubahan ini.
- Relay memanggil Django di `http://127.0.0.1:8000` (sama dengan
  `authHTTPAddress`); ubah lewat `FASOP_DJANGO_INTERNAL` di lingkungan
  service MediaMTX kalau gunicorn mendengarkan di alamat lain.

---

## Inspeksi — Skema Kolom & Laporan Harian (`inspection/laporan.py`)

`inspection/laporan.py` adalah **satu-satunya** tempat yang mendefinisikan kolom
hasil inspeksi per jenis peralatan (`KOLOM_JENIS`). Tiga konsumennya memakai
skema yang sama, jadi tampilan layar, file Excel harian, dan rekap bulanan tidak
mungkin berbeda kolom:

| Konsumen | Kode |
|---|---|
| Halaman **Hasil Inspeksi Harian** (`/inspection/harian/`) — pilih tanggal, tab per jenis peralatan | `views.inspection_harian` |
| Export Excel harian (tombol di halaman itu **dan** cron jam 12.00) | `views.inspection_harian_export`, `management/commands/export_inspeksi_harian.py` |
| Rekap bulanan per ULTG | `views.inspection_export_ultg` |

Yang perlu diketahui saat menambah field inspeksi baru:

- **Tambahkan kolomnya di `KOLOM_JENIS`, bukan di header masing-masing view.**
  Sebelum ini header ditulis ulang per view; akibatnya sheet non-Catu-Daya
  memakai kolom rele (`kebersihan_panel`/`kondisi_relay`/`sumber_dc`) untuk
  semua jenis — kalau DFR/Server ADS diikutkan, seluruh barisnya jatuh ke blok
  `except` dan keluar sebagai strip.
- **`ok=` harus salah satu nilai `*_CHOICES` field itu.** Salah ketik membuat
  nilai normal ditandai alarm selamanya. Nilai `ok` UFLS memang beda dengan
  Master Trip (`on_aktif`/`terpasang` vs `on`/`normal`) meski labelnya mirip.
- **`alarm=True` harus konsisten dengan `is_alarm_inspection()`** di file yang
  sama — itu yang dipakai dashboard dan notifikasi WhatsApp, jadi kalau
  keduanya berbeda, angka "alarm" di laporan tidak cocok dengan yang di
  dashboard.
- Perangkat yang **belum** diinspeksi ikut dikembalikan `baris_harian()` dengan
  status `belum` — laporan harian gunanya menunjukkan cakupan, bukan cuma yang
  terisi. Perangkat berstatus Tidak Operasi tidak pernah ikut
  (`perangkat_operasi()`).
- Hasil telekomunikasi punya **dua jalur** (`Inspection` jenis `telecom` dari
  form inservice, dan `PengujianTelecomItem` dari form batch dispatcher).
  `baris_harian()` menggabungkan keduanya; kalau hanya satu yang dibaca,
  Radio/VoIP tampil "belum diinspeksi" padahal dispatcher sudah mengujinya.

Arsip harian ke share `\\192.168.77.5\fasop\inspeksi harian` memakai path yang
sudah di-mount (Django menulis file biasa, tidak berbicara SMB sendiri) —
pemasangan mount, `.env`, dan cron-nya di `deploy/EXPORT_INSPEKSI_HARIAN.md`
(`bash deploy/setup_inspeksi_export_cron.sh`).

---

## Kesiapan FASOP — Snapshot Device Monitor (`inspection/kesiapan_monitor.py`)

Tabel laporan `/inspection/kesiapan/<hid>/` diisi dengan memotret Device Monitor
saat tombolnya ditekan, bukan dari daftar aset yang semuanya dianggap Normal.
Dijaga `inspection/tests_kesiapan.py`.

| Tabel | Snapshot dari | Muat dari Aset |
|---|---|---|
| Remote Station | `device_mon.RTU` (`kesiapan_snapshot_rtu`) | – |
| Telekomunikasi | semua host VoIP Zabbix | **tidak ada** (`SEKSI_PENUH_MONITOR`) |
| Catu Daya | rectifier DC Monitoring + host UPS/Genset | GENSET, UPS |
| Master Station | host grup Master Station | Master Station, VM/Workstation SCADA |
| Proteksi Sistem | host grup DFR | DFR |

- **Host dibagi per GRUP, bukan nama host.** Host VoIP bernama lokasi saja
  ("GI BAKARU"); yang menandainya hanya grupnya ("VoIP Makassar"). Kolom "Tabel
  Kesiapan FASOP" di Admin → Grup Host Zabbix (`ZabbixGroup.seksi_kesiapan`)
  menentukan tabelnya; kosong = `tebak_seksi()` dari nama grup. Host di luar grup
  yang dikenali masih dicoba dari namanya sendiri.
- Status memakai `state_class()`: Warning (ping lambat) = Normal beserta
  alasannya, tidak diketahui = Gangguan (sama dengan RTU).
- **`info_monitor` ditimpa tiap snapshot, `keterangan` isian orang tidak
  pernah.** `info_monitor` sengaja tidak digambar di halaman publik (nama problem
  Zabbix bisa memuat alamat internal); `sumber_monitor` (nama grup) boleh.
- Snapshot VoIP pertama mengganti baris aset VoIP yang belum disentuh (Normal,
  tanpa keterangan) di laporan yang masih terbuka; yang ditambahkan setelahnya aman.

---

## Dashboard Catu Daya — Ekspor Excel (`maintenance/catu_daya.py`)

Tab **Catu Daya / Rectifier** di `/maintenance/catu-daya/` punya dua tombol
ekspor (`/maintenance/catu-daya/export/?cakupan=har|semua`): **Sudah HAR**
(= daftar perangkat di dashboard) dan **Semua Perangkat** (yang belum pernah
di-HAR tetap terdaftar, kolom HAR-nya kosong). Isinya sheet *Catu Daya* (HAR
terakhir per perangkat), *Riwayat HAR* (satu baris per pemeliharaan), dan
*Keterangan*. Dijaga `maintenance/tests_catu_daya_export.py`.

- **Rumus discharge, estimasi capai 38 VDC, dan status Aman/Perhatian/Bahaya
  tinggal di `maintenance/catu_daya.py`** — dashboard dan ekspor memanggil
  fungsi yang sama (`analisa_discharge()`), dan tesnya membandingkan isi Excel
  dengan context dashboard. Jangan menyalin rumusnya kembali ke view.
- **`rekaman_har()` wajib `maintenance__is_deleted=False`** — lookup
  `MaintenanceRectifier` lewat relasi melewati `MaintenanceManager`. Sebelum
  modul ini ada, HAR yang di-soft-delete Teknisi ikut tampil di dashboard.
- **HAR tanpa titik VD maupun V Total Bank: dashboard menulis "Bahaya", ekspor
  menulis "Tanpa data discharge".** Rumus status memakai `V Total Bank or 0`,
  jadi tegangan yang tidak diisi terhitung 0 V. Di data Nov 2026 itu 18 dari 46
  rectifier — semua "Bahaya" di dashboard adalah kasus ini. Ekspor sengaja tidak
  ikut (`label_status()`, flag `ada_data`); dashboard belum diubah.
- HAR dengan tanggal-jam kembar (tersimpan dobel) diurutkan `pk`, jadi "HAR
  terakhir" adalah yang paling akhir diinput. Dulu urutannya tidak ditentukan.

---

## Kinerja SCADATEL — OFDB (`up2bmakassar/`)

Sumber data: **OFDB** = `dbup2bmakasar` di MSSQL 192.168.19.1, database offline SCADA milik aplikasi up2bmakassar. FASOP membacanya **read-only** lewat user `fasop_readonly` (`up2bmakassar/ofdb.py`, env `OFDB_*`) dan tidak pernah menulis ke sana. Hasil perhitungan disimpan di PostgreSQL (`KinerjaAnalogHarian`, `KinerjaDigitalHarian`, `RemoteControl`); SOE log tidak disimpan sama sekali (query on-demand).

Dua hal yang harus sama dengan app up2bmakassar kalau angkanya mau cocok:

- **Jenis titik ditentukan INDUK point type, bukan `point_type`.** `scd_c_point.id_pointtype` → `scd_pointtype.id_induk_pointtype`, namanya `TELEMETERING` (analog) / `TELESIGNAL`, `RTU`, `MASTER`, `TELEKOMUNIKASI` (semuanya digital). Halaman Telesignal di up2bmakassar memfilter `id_induk_pointtype=21`, Telemetering `=15`. Menghitung dengan `point_type='D'` saja akan mencampur RTU/Master/Telkom ke dalam angka Telesignal. Satu tabel digital menampung semua jenis, dibedakan lewat kolom `jenis` — sama seperti `scd_kin_digital_bulan` di app lama.
- **Availability = `SUM(uptime) / SUM(alltime) × 100`**, bukan rata-rata kolom `performance` harian — konsisten dengan serializer rekap up2bmakassar (bobot per hari jadi benar).

Perhitungan harian (`up2bmakassar/sync.py`) memakai **3 query per hari per jenis** (master titik, satu `GROUP BY` uptime untuk semua titik, satu lookup status terakhir untuk titik tanpa transisi). Script asli up2bmakassar memakai 4 query **per titik** — puluhan ribu round-trip ke 192.168.19.1 yang praktis tidak pernah selesai. Jangan kembali ke pola per-titik saat menambah jenis/metrik baru.

**Jebakan di sisi OFDB — flag `kinerja` bisa menempel di titik mati.** `point_number` bukan identitas abadi: kalau database Spectrum di-rebuild, titik yang sama muncul dengan nomor baru. Job sinkronisasi up2bmakassar (`syncoffline/apps/sync_offline/jobs/points.py`) menulis `kinerja = 0` baik saat INSERT maupun UPDATE, jadi titik baru selalu masuk tanpa flag dan flag `kinerja=1` tertinggal di baris lama yang sudah tidak punya data di `scd_*_rtl`/`scd_his_*`. Gejalanya: semua titik keluar 0% padahal tabel histori jelas terisi. Identitas logis titik adalah kombinasi `path1..path5` (B1/B2/B3/Element/Info), bukan `point_number` — `sync_kinerja_* --petakan-path` memakai itu untuk mencocokkan titik kinerja ke nomor yang masih hidup. Itu penambal; perbaikan sebenarnya adalah menandai ulang `kinerja=1` di master data up2bmakassar (dan memperbaiki `points.py` supaya tidak me-reset flag-nya).

Cron harian dipasang lewat `bash deploy/setup_kinerja_cron.sh [berdata|kinerja]` (idempotent): `sync_kinerja_analog` 01:10, `sync_kinerja_digital` 01:20, `sync_rc` 01:30 — semuanya `--days 3`. Argumen kedua `sering` (mis. `setup_kinerja_cron.sh berdata sering`) menjadwalkan `sync_rc` tiap 15 menit kalau RC perlu terlihat di hari yang sama; itu murah karena RC yang hasilnya sudah final (lewat 10 menit sejak perintah) tidak di-resolve ulang ke OFDB supaya satu malam yang gagal otomatis tersusul malam berikutnya. Dini hari karena availability dihitung per batas hari penuh (00:00–24:00), jadi angka sebuah hari baru final setelah tengah malam.

Kalau halaman kosong atau angkanya mencurigakan, jalankan `python manage.py cek_kinerja_ofdb` dulu — itu menunjukkan apakah masalahnya koneksi, nama induk point type, filter `SitePath1`, kecepatan query OFDB, atau memang cron sync-nya belum jalan. Index OFDB yang disarankan (dieksekusi DBA OFDB, bukan oleh FASOP): `deploy/ofdb_indexes.sql`.

**Kinerja RC — perintah dan hasil adalah DUA TITIK SCADA berbeda, bukan dua
kolom di baris yang sama.** Perintah RC tercatat di `scd_his_rc` (titik
kontrol). Konfirmasi breaker benar-benar berpindah (atau gagal) muncul
terpisah sebagai pesan `scd_his_message` di **titik STATUS bay yang sama**
— `path1..path4` identik dengan perintahnya, tapi `path5` selalu literal
`'Status'`, BUKAN `path5` milik perintah itu sendiri. `ofdb.resolve_rc_result()`
karena itu sengaja tidak menerima `path5` dari pemanggil — pernah jadi bug
nyata: menyamakan `path5` hasil dengan `path5` perintah membuat FASOP mencari
konfirmasi di titik kontrol (yang nyaris tidak pernah memuat pesan hasil),
sehingga hampir semua RC jatuh ke default GAGAL. Portasi logikanya (urutan
tag NE/N\*=GAGAL sementara, RC/R\*=BERHASIL final) harus 1:1 dengan job asli
up2bmakassar (`deprecated/task/scd_his_rc.py` di repo lama) — jangan menambah
pola tag baru tanpa konfirmasi dari log SCADA sungguhan, sudah pernah ada
tag `'MU'` yang menyelinap masuk padahal tidak pernah ada di job aslinya.

**Satu perintah RC = beberapa baris `scd_his_rc`, bukan satu.** Trigger
`tr1_scd_his_message` menulis DUA baris untuk tiap pesan perintah (tag `OR`),
id berurutan, path/`datum_1`/arah/operator identik: satu kosong, satu
**placeholder** `cek_remote=1, status_2='GAGAL', datum_2=datum_1` — ditulis saat
perintah dikirim, jadi tidak pernah memeriksa balasan apa pun. Versi lama
`sync_rc` menyimpan keduanya sebagai RC terpisah dan memercayai placeholder-nya,
sehingga tiap perintah terhitung satu hasil sungguhan + satu GAGAL palsu:
performance tiap bay tidak pernah bisa lewat 50% (terukur 15 Sep–15 Okt 2026:
614 "RC" 41,37% → 307 perintah 82,41%). Pola ini ada sejak Nov 2023, saat job
resolver up2bmakassar mati. `ofdb.gabung_rc_kembar()` menyatukan baris berkunci
`ofdb.kunci_perintah_rc()` (path1..path5 + `datum_1` + arah + operator), memakai
id terkecil sebagai `RemoteControl.ofdb_id_his_rc`, dan menghapus kembaran yang
terlanjur tersimpan; migrasi `0005_satukan_rc_kembar` membersihkan data lama.
Dua variasi yang ikut tertangani: pesan `OR` yang terduplikasi di
`scd_his_message` (4 baris, tetap satu perintah), dan perintah bertag `O*` yang
hanya melahirkan placeholder-nya — hasilnya tetap dicari di SOE log (BLUSU5
15 Sep 2026: placeholder GAGAL, balasan sebenarnya `R*` = BERHASIL). RC lama
yang terlanjur memakai placeholder sebagai hasil baru diperbaiki dengan
`sync_rc --ulang`. `cek_kinerja_ofdb` karena itu membandingkan jumlah
**perintah** OFDB dengan isi FASOP, bukan jumlah baris.

---

## OPSIS — Prediksi Beban (spreadsheet, bukan ML)

Seri prediksi di chart "Beban Kit — Hari Ini" dan halaman `/opsis/prediksi-beban/`
sekarang berasal dari **Dashboard ROH Sulbagsel** (Rencana Operasi Harian), yang
diunggah sebagai file .xlsx ke Google Drive dan dikirim n8n
ke `POST /api/v1/prakiraan-beban/` → `opsis.PrakiraanBeban` (grid 30 menit, 48 titik
per hari, total sistem). Pola yang sama dengan HOP (`/api/v1/hop/`). Walkthrough
lengkap + bentuk spreadsheet: `docs/PRAKIRAAN_BEBAN_N8N.md`, dengan dua workflow
siap-impor di `docs/n8n_prakiraan_beban*.workflow.json`.

File di Drive itu **.xlsx hasil upload, bukan dokumen Google Sheets asli** — node
Google Sheets di n8n akan menolaknya (`must not be an Office file`), jadi yang
dipakai adalah Google Drive (Download) + Extract From File. Konsekuensinya sel
Tanggal/Jam datang sebagai angka serial Excel atau objek Date, bukan teks; node
Code di workflow itulah yang menormalkannya jadi `menit` sebelum dikirim ke FASOP.

Pemilihan sumber ada di **`opsis/prediksi.py`** — itu satu-satunya modul yang boleh
dipanggil views:

| Sumber (`OPSIS_FORECAST_SOURCE`) | Implementasi | Catatan |
|---|---|---|
| `sheet` (default) | `opsis/prakiraan.py` | ORM + datetime saja, tanpa pandas/numpy |
| `ml` | `opsis/forecast.py` | HistGradientBoostingRegressor, butuh cron `train_beban_forecast` |

Keduanya mengembalikan dict dengan kunci **identik** (`predict_beban_hari_ini`,
`predict_besok_puncak`, `evaluate_accuracy`) — kalau menambah field baru di salah
satu, tambahkan di keduanya, jangan biarkan UI bercabang per sumber. Modul ML tidak
di-import selama sumbernya `sheet`, jadi `scikit-learn`/`joblib` boleh absen di
runtime meski masih tercantum di `requirements.txt`.

Keterangan sumber ("Dashboard ROH Sulbagsel") ditampilkan di bawah chart beban dan
di halaman analitik, teksnya mengikuti `source` dari API (`sheet`/`no_sheet`/`model`/
`no_model`/`mssql`) — jangan hardcode nama sumber di satu tempat saja kalau nanti
`OPSIS_FORECAST_SOURCE` diubah.

Baris `PrakiraanBeban` hari lampau **tidak pernah dihapus** — histori itulah yang
dipakai `evaluate_accuracy()` untuk membandingkan prakiraan vs realisasi `SnapLive`.
Menimpa kurva hari yang sudah lewat dengan angka realisasi akan membuat akurasi
terlihat sempurna secara palsu.

---

## OPSIS — Kartu "KIT Terpilih" (`opsis.PantauanKit`)

Sepasang kartu di dashboard: kartu kecil berisi total MW sekelompok pembangkit
pilihan, dan chart 24 jam di sebelahnya. Anggotanya dipilih di **Admin → Opsis →
Pantauan KIT Terpilih** (baris tunggal pk=1, tombol Tambah/Hapus dimatikan) —
menambah/mengurangi pembangkit yang dipantau tidak butuh perubahan kode maupun
migrasi, sama seperti `KelompokPeta`.

Dua sumber angka yang sengaja dipilih, keduanya menyamai kartu/chart di
sebelahnya supaya tidak ada dua angka berbeda di satu layar:

| Bagian | Sumber | Catatan |
|---|---|---|
| Kartu kecil (live MW) | dijumlahkan **di browser** dari `/opsis/api/live/` | Tidak punya endpoint sendiri — persis pola ikon Kelompok Peta |
| Chart 24 jam | `/opsis/api/beban-kit-terpilih/` → `SnapLive` | Sumber yang sama dengan chart "Beban Kit — Hari Ini" |
| Halaman rincian (klik kartu kecil) | `/opsis/kit-terpilih/` — live dari `/opsis/api/live/`, 24 jam dari `/opsis/api/beban-kit-terpilih/rincian/` | Lihat "Halaman rincian" di bawah |

Konsekuensi yang perlu diketahui:

- **Mengubah keanggotaan dari admin baru terlihat setelah halaman dimuat ulang**
  — daftar kode anggota ditanam saat render (`json_script`), bukan ikut polling.
- **Kartu tidak digambar sama sekali** kalau `aktif` mati ATAU tidak ada anggota
  aktif (`PantauanKit.tampil()`), jadi pemasangan baru tidak menampilkan kartu
  kosong sebelum ada yang mengisinya.
- Chart-nya dipoll **60 detik**, bukan 5 detik seperti kartu live: `SnapLive`
  hanya bertambah satu titik per menit, jadi memoll lebih sering hanya menambah
  query tanpa menambah informasi.
- Rentang chart memakai `waktu__gte`/`waktu__lt`, **bukan** `waktu__date` —
  alasan yang sama dengan ekspor beban pembangkit: lookup `__date` membungkus
  kolom dalam cast sehingga indeks `(pembangkit, -waktu)` tidak terpakai.

### Halaman rincian (`/opsis/kit-terpilih/`)

Dibuka dengan **mengklik kartu total** di dashboard (kartunya sebuah `<a>`,
`id="kartu-pantauan"`); tidak ada menu sidebar untuknya. Isinya total MW/MVAR,
puncak hari ini, lalu **chart 24 jam satu garis per pembangkit + garis Total**
(garis biasa seperti yang lain, warna putih — sengaja tidak putus-putus, atas
permintaan pengguna) dengan tabel MW/MVAR/% per pembangkit di sebelahnya. Pola
chart-nya sama dengan chart Beban KTT: chip per pembangkit untuk
menampilkan/menyembunyikan garisnya, tombol Semua/Kosongkan, dan yang disimpan
di localStorage adalah seri yang DIMATIKAN.

- **Tidak bertumpuk, dan tidak ada garis "Lainnya".** Versi pertama memakai
  area bertumpuk dan melipat anggota ke-8 dst. jadi satu pita abu-abu —
  akibatnya tinggi garis bukan MW pembangkit itu sendiri dan tabel di
  sebelahnya menyebut pembangkit yang tidak punya garis. Setiap baris tabel
  harus punya garisnya sendiri dengan warna titik yang sama (dijaga tes).
  Lebih dari 16 anggota memakai ulang warna dengan garis putus-putus.
- **Ujung kanan tiap garis adalah angka live** yang sama dengan tabel
  (`/opsis/api/live/`, dijumlahkan dengan aturan yang sama dengan kartu di
  dashboard), ditaruh pada menit PECAHAN di kanan rekaman terakhir — tidak
  pernah menimpa angka yang sudah tercatat. Menitnya memakai jam server
  (`menit_sekarang` di balasan API), bukan jam komputer penonton. Tanpa titik
  ini garis berhenti di rekaman menit terakhir dan selalu terlihat "beda" dengan
  tabel yang diperbarui tiap 5 detik.
- **Rekaman 24 jam dari `/opsis/api/beban-kit-terpilih/rincian/`**
  (`beban_kit.deret_harian()`, `SnapLive`); garis Total = jumlah semua deret
  per menit, sama dengan chart KIT Terpilih di dashboard (dijaga tes). Titiknya
  pasangan `[menit, mw]`, bukan dict.
- **`?sejak=<menit>` mengembalikan ekor saja**, dan browser MENGGANTI ekornya
  (bukan menambahkan) mulai beberapa menit ke belakang: `collect_live` menulis
  pembangkit satu per satu, jadi poll di tengah satu putaran cron melihat menit
  terakhir yang belum lengkap. `tanggal` di balasan membuat halaman yang terbuka
  lewat tengah malam mulai dari kosong lagi.
- **Menit tanpa rekaman digambar putus** (celah > 3 menit → titik `null`),
  bukan garis lurus yang mengarang angka.
- Sumbu-X 24 jam memakai `opsis/templates/opsis/_sumbu_jam24_js.html` — partial
  JS yang di-include **inline** di dalam `<script>` dashboard dan halaman ini,
  bukan berkas statis (pelajaran `popup.js`). Itu satu-satunya definisi
  `sumbuJam24()`; jangan disalin ke template baru.
- Sidebar `opsis_base.html` sudah memakai atribut `data-pembangkit`; jangan
  memakai nama atribut itu untuk elemen halaman — `querySelector` akan
  mengambil item sidebar lebih dulu.

---

## OPSIS — Inersia Sistem (`opsis.PengaturanInersia`)

Sepasang kartu di dashboard: kartu kecil berisi **dua angka** — energi kinetik
tersimpan E (MWs) dan ΔP (MW) — dan chart 24 jam dua garis di sebelahnya.

```
E  = Σ (MVA × H) pembangkit yang dihitung          [MWs]
ΔP = 2 × E × ROCOF_batas ÷ f0                      [MW]

contoh: E 11.890 MWs, ROCOF 1 Hz/s, f0 50 Hz  →  ΔP 475,6 MW
```

**Diisi dari halaman `/opsis/inersia/config/`** (menu **Config Inersia**), bukan
site admin: MVA & H tiap mesin dalam satu tabel, plus ROCOF/f0, sakelar tampil,
dan cakupan unit. Site admin tetap bisa dipakai (Opsis → Pembangkit dan Opsis →
Pengaturan Inersia Sistem) dan itu satu-satunya tempat mengubah judul, warna,
dan teks penjelas ΔP — kosmetik yang sengaja tidak diikutkan supaya halaman
config tetap sempit pada hal yang memengaruhi angkanya. Tidak ada rumus yang di-hardcode di view
maupun template — menambah pembangkit ke perhitungan cukup mengisi dua kolom.

Akses halaman itu — dan menunya di sidebar — memakai `can_write_opsis()` /
`UserProfile.bisa_tulis_opsis` (superuser, role Opsis, AM), aturan yang sama
dengan Input HOP. Opsis View ditolak. Jangan menuliskan ulang tuple role di view
atau template. Perubahannya dicatat ke `auditlog` lengkap dengan nilai lama →
baru, dan hanya saat benar-benar ada yang berubah — kalau setiap penekanan
tombol Simpan dicatat, riwayatnya penuh entri kosong dan perubahan sungguhan
jadi sulit ditemukan. Baris yang salah ketik dilewati tanpa menyentuh nilai
lamanya, dan baris lain tetap tersimpan.

Yang perlu diketahui saat mengubahnya:

- **ROCOF di sini PARAMETER RENCANA, bukan hasil ukur.** ΔP-nya berarti "berapa
  MW boleh lepas pada batas ROCOF itu", bukan "besar gangguan yang barusan
  terjadi". Kalau suatu saat yang dibutuhkan yang kedua, ROCOF harus datang dari
  `SnapFreqRT` (1 sampel/detik) dan itu perhitungan yang berbeda — jangan
  diam-diam mengganti arti field yang sama.
- **Hanya mesin yang beroperasi menyumbang E** (`hanya_beroperasi`, bawaan
  menyala; ambangnya `ambang_mw`). Itu yang benar secara fisika dan yang membuat
  chart 24 jam bergerak. Mematikannya menghasilkan kapasitas inersia terpasang —
  garis chart praktis datar.
- **MVA atau H yang kosong berarti pembangkit itu DILEWATI, bukan dihitung nol.**
  Kalau dianggap nol, data yang belum lengkap akan diam-diam menyusutkan inersia
  sistem tanpa ada yang sadar. Kolom `E (MWs)` di daftar Pembangkit menunjukkan
  mana yang belum terisi.
- **Kartu kecil dijumlahkan di browser** dari `/opsis/api/live/` yang sama dengan
  kartu pembangkit — energi kinetik tiap mesin adalah konstanta yang ditanam saat
  render (`json_script`), yang berubah tiap poll hanya MW-nya. Pola dan alasannya
  sama dengan kartu KIT Terpilih. Konsekuensinya perubahan MVA/H dari admin baru
  terlihat setelah halaman dimuat ulang.
- **Angka ΔP tidak menjelaskan dirinya sendiri**, jadi `label_delta` ("Batas
  Aman Lepas Pembangkit") dan `keterangan_delta` mendampinginya di kartu, di
  legenda chart, dan sebagai baris **Arti dP** di sheet Ringkasan ekspor Excel —
  satu sumber teks, supaya layar dan berkas tidak bisa menjelaskan ΔP dengan
  kalimat berbeda. Keduanya bisa dikosongkan (tidak digambar sama sekali, bukan
  baris kosong), tapi peringatan "parameter RENCANA, bukan hasil ukur" di Excel
  tetap tercetak apa pun teksnya — itu yang menjaga angkanya tidak dibaca sebagai
  besar gangguan yang barusan terjadi. Teksnya sengaja bisa disunting: kalimatnya
  perlu mengikuti cara UP2B menyebutnya, bukan cara penulis kodenya.
- **Chart pakai dua sumbu-Y.** E dalam ribuan MWs, ΔP dalam ratusan MW; satu
  sumbu bersama membuat garis ΔP menempel di dasar grafik dan tak terbaca.
- **Lebar barisnya dari kelas `.kartu-pasangan`**, dipakai bersama kartu KIT
  Terpilih. Jangan kembali menulis `grid-template-columns` inline per baris:
  begitu angkanya berbeda sedikit saja, kolom kiri kedua kartu beda lebar dan
  chart-nya tidak lurus bersebelahan (dijaga tes).
- **Komentar template harus `{% comment %}` kalau lebih dari satu baris.**
  Sintaks `{# #}` Django hanya untuk SATU baris; yang multi-baris keluar apa
  adanya sebagai teks di halaman. Sudah pernah terjadi di sidebar OPSIS dan di
  dashboard, dan tidak ketahuan dari tes yang hanya memeriksa status code —
  sekarang dijaga tes yang memastikan tidak ada `{#` / `{% comment %}` tersisa
  di HTML hasil render.
- **Angka ditulis `toFixed(2)` tanpa pemisah ribuan**, sama seperti semua kartu
  MW lain di dashboard. Jangan dipoles `toLocaleString('id-ID')`: di layar itu
  ada kartu yang memakai titik sebagai DESIMAL (`1593.51`), jadi E yang tampil
  `11.890` membuat satu karakter punya dua arti di satu layar.
- Endpoint chart `/opsis/api/inersia/` menjumlahkan di Python, bukan `SUM` di
  SQL — bobot tiap baris (MVA × H) konstanta per pembangkit, bukan kolom di
  `SnapLive`. Yang ditarik hanya `(waktu, pembangkit_id)`. Rentangnya
  `waktu__gte`/`waktu__lt`, bukan `waktu__date` (alasan indeks yang sama seperti
  ekspor beban pembangkit).

### Ekspor Excel (`/opsis/export/inersia/`)

Tombol **Excel** + sepasang kotak tanggal di kepala chart Inersia, muncul dan
hilang bersama kartunya. Tiga sheet:

| Sheet | Isi |
|---|---|
| **Ringkasan** | parameter yang dipakai (ROCOF, f0, cakupan unit, ambang) + min/rata/maks E dan ΔP |
| **Inersia per Menit** | deret E dan ΔP per menit sepanjang rentang, plus jumlah unit yang ikut |
| **Kontribusi Pembangkit** | MVA, H, E tiap mesin, dan berapa menit/jam ia ikut dihitung |

- **Rumusnya hidup di `opsis/inersia.py`, tidak disalin.** Chart dashboard dan
  ekspor memanggil `hitung_deret()` yang sama — dijaga tes yang membandingkan
  angka Excel dengan angka `/opsis/api/inersia/` baris per baris. ΔP adalah
  angka yang dipakai menimbang berapa MW boleh lepas; berkas yang dilampirkan
  ke laporan tidak boleh bisa berbeda dengan layar.
- **Sheet Ringkasan sengaja jadi yang pertama.** E sepenuhnya bergantung pada
  parameter yang bisa diubah kapan saja dari halaman Config Inersia, jadi angka
  tanpa parameternya tidak bisa dipertanggungjawabkan berbulan-bulan kemudian.
- **Pengelompokan per MENIT, bukan per timestamp persis.** `collect_live`
  menulis tiap pembangkit dengan detik yang bisa berbeda tipis; dikelompokkan
  per timestamp, satu menit pecah jadi beberapa titik yang masing-masing hanya
  berisi sebagian armada dan E-nya terlihat naik-turun liar padahal tidak
  terjadi apa-apa.
- Memakai `_rentang_ekspor()` dan `EXPORT_KIT_MAKS_HARI` (7 hari) yang sama
  dengan ekspor beban pembangkit, plus `openpyxl.Workbook(write_only=True)` —
  alasannya sama persis, lihat "Ekspor Beban per Pembangkit".
- **Tidak ada pembangkit ber-MVA & H = ditolak dengan pesan yang menyebut
  halaman Config Inersia**, bukan berkas kosong. Berkas berisi nol baris tidak
  memberi tahu siapa pun apa yang harus dilakukan.
- Rentang tanpa data tetap menghasilkan berkas (dengan catatan "Tidak ada
  data"), bukan error — yang bertanya biasanya justru ingin tahu apakah
  datanya memang kosong.


---

## OPSIS — Dashboard & Menu Role UP2D

Role UP2D punya dashboard sendiri (`/opsis/up2d/`) dan **menu sidebar sendiri
yang datar** — empat item, tanpa submenu:

```
Dashboard · Beban Trafo Distribusi · Chart Trafo Distribusi · Beban KTT
```

Daftar itu harus selalu sama dengan `devices.middleware.Up2dAccessMiddleware`.
Dua jebakan yang sudah pernah menggigit:

- **Prefix middleware diuji `startswith`, dan `/opsis/api/beban-trafo/` TIDAK
  mencakup `/opsis/api/beban-trafo-chart/`** (karakter setelah `beban-trafo`
  berbeda: `-` vs `/`). Tiap endpoint chart harus didaftarkan sendiri, kalau
  tidak halamannya terbuka tapi datanya kosong tanpa pesan error apa pun.
- **Menu yang tidak diizinkan middleware bukan sekadar tidak berguna — ia
  memantul.** Submenu Beban Trafo dulu memuat IBT dan Chart IBT untuk UP2D;
  semuanya berakhir sebagai redirect 302 balik ke `/opsis/up2d/`. Tesnya
  membuka SETIAP item menu UP2D dan menuntut 200, supaya menu dan middleware
  tidak bisa lagi berbeda pendapat.

**Logsheet & Respons Pembangkit di sidebar sekarang dijaga
`bisa_lihat_opsis`** — properti yang sama dengan view-nya, bukan tuple role
yang disalin ulang. Sebelum ini keduanya tampil untuk semua orang termasuk
Teknisi dan Viewer, yang begitu diklik hanya mendapat halaman menolak. Ini
persis kegagalan yang diperingatkan di bagian "Akses OPSIS".

### Chart 24 jam Beban KTT

`opsis.SnapKtt` + cron `collect_ktt` + `/opsis/api/beban-ktt-chart/`, digambar
oleh partial `opsis/templates/opsis/_chart_ktt_24jam.html`.

**Ada karena `IND_LOAD` tidak menyimpan histori sama sekali** — tabelnya nilai
realtime yang ditimpa di tempat, tanpa satu pun kolom waktu. Alasan dan polanya
identik dengan `SnapTrafo`/`collect_trafo`; PostgreSQL adalah satu-satunya
sumber histori KTT dan tidak ada jalur cadangan ke MSSQL.

- **Partial-nya satu berkas, di-include DUA dashboard** (`dashboard.html` dan
  `up2d.html`) yang sama-sama sudah menampilkan bar chart KTT. Keduanya
  menggambar data yang sama dari endpoint yang sama; dua salinan pasti berbeda
  cepat atau lambat.
- **Warna per konsumen dari `ktt.warna_ktt()`**, bukan dari Chart.js — satu
  konsumen berwarna sama di bar chart, chart 24 jam, dan chip pemilih seri.
  Fallback untuk kode tak dikenal memakai **CRC32, bukan `hash()`**: `hash()`
  untuk str diacak per proses (PYTHONHASHSEED), jadi warnanya akan berganti
  tiap worker gunicorn dan tiap restart. `PALET_KTT` sengaja dijauhkan dari
  warna di `KTT_WARNA` — palet pertama memakai `#fcd34d` yang di layar tidak
  bisa dibedakan dari `#facc15` milik HUADI 2.
- **Seri yang DIMATIKAN yang disimpan di localStorage**, bukan yang dinyalakan.
  Konsumen baru di `IND_LOAD` dengan sendirinya tampil, bukan diam-diam
  tersembunyi karena tidak ada di daftar simpanan.
- **Menit tanpa rekaman jadi `null` + `spanGaps:false`**, bukan nol dan bukan
  garis lurus. Nol berarti "konsumen padam"; garis lurus mengarang data yang
  tidak pernah diukur.
- **`collect_ktt` tidak menulis apa pun saat historian tak terjangkau.** Menulis
  nol akan membuat chart menampilkan jurang ke nol yang terbaca sebagai "semua
  konsumen KTT padam", padahal yang padam koneksinya.
- **Chart kosong menampilkan pesan yang menyebut cron `collect_ktt`.** "Hari ini
  memang sepi" dan "cron-nya belum dipasang" sama-sama tampak sebagai chart
  kosong; hanya pesannya yang membedakan.
- Dipoll **60 detik**, bukan 2 detik seperti bar chart KTT di atasnya: `SnapKtt`
  hanya bertambah satu titik per menit, jadi memoll lebih sering hanya menambah
  query tanpa menambah informasi. Alasan yang sama dengan chart KIT Terpilih.
- Diperbarui **di tempat**, bukan digambar ulang tiap poll — menggambar ulang
  membuang pilihan seri pengguna dan mengedipkan chart di layar ruang operasi
  yang menyala berjam-jam.

Cron-nya (tiap menit, sama seperti `collect_live`/`collect_trafo`):

```
* * * * * cd /path/to/fasop && python manage.py collect_ktt >> /var/log/fasop/collect_ktt.log 2>&1
```

---

## OPSIS — Sumber Data KIT (`opsis.SumberKit`)

Tabel MSSQL tempat dashboard membaca **MW/MVAR tiap unit** diatur dari site
admin (**Opsis → Sumber Data KIT (Live)**), bukan lagi dipatok `dbo.KIT_REALTIME`
di kode. Sebelumnya hanya NAMA tabelnya yang bisa diganti (lewat
`MSSQL_RT_TABLE` di `.env`); begitu tabel penggantinya punya nama kolom lain —
apalagi bentuk yang lain — satu-satunya jalan adalah mengubah `get_live_data()`.

**Sumbernya boleh lebih dari satu, dan tiap pembangkit menunjuk sumbernya
sendiri** (`Pembangkit.sumber`; kosong = ikut sumber utama). Itu yang membuat
pindah tabel tidak harus sekali jadi:

1. Daftarkan tabel baru sebagai sumber kedua di **Sumber Data KIT (Live)**.
2. Uji dengan aksi **"Uji baca sumber KIT sekarang"** — selama belum ada
   pembangkit yang dipindah, ia menyebutkan itu, bukan berpura-pura sukses.
3. Pindahkan pembangkit **beberapa sekaligus** lewat kolom *Sumber Data KIT* di
   daftar Pembangkit (`list_editable`, satu tombol Simpan untuk semua baris),
   berikut *Kode KIT* barunya kalau kodenya ikut berubah.
4. Yang belum dipindah tetap membaca tabel lama — tidak ada kartu yang kosong
   selama perpindahan, dan salah pindah cukup dikembalikan dari layar yang sama.

Versi pertama pengaturan ini baris tunggal, dan itulah cacatnya: mengganti
tabelnya membuat SELURUH kartu kosong sampai pemetaan pembangkit terakhir
selesai. Satu baris `utama` selalu ada; melepas centangnya dari satu-satunya
sumber utama dibatalkan `save()`, karena pembangkit tanpa sumber akan kehilangan
angkanya.

Dua bentuk tabel yang didukung, sama seperti `opsis.Trafo.sumber_mode`:

| `mode` | Bentuk tabel | Yang diisi |
|---|---|---|
| `kolom` (bawaan) | satu baris per KIT, kolom per unit (`KIT`, `DATE`, `UNIT1_P`, `UNIT1_Q`, …) | Kolom Kunci, Kolom Waktu, jumlah unit, pola kolom P & Q |
| `baris` | satu titik ukur per baris (`ANALOG`, `VALUE`) seperti `ALL_TRANS_DATA` | Kolom Kunci, Kolom Nilai, plus **Tag Unit KIT** per pembangkit |

`{n}` pada pola kolom diganti nomor unit: `UNIT{n}_P` → `UNIT1_P`, `UNIT2_P`, …
Nilai bawaan seluruh field menghasilkan query yang **persis sama** dengan
sebelum pengaturan ini ada — dijaga tes (`SumberKitModelTest`,
`GetLiveDataSumberTest`), jadi pemasangan yang tidak menyentuhnya tidak berubah
perilakunya.

Yang perlu diketahui saat mengubahnya:

- **Nama tabel/kolom datang dari input admin, jadi tidak bisa jadi bind
  parameter.** Semuanya divalidasi `_TABLE_RE`/`_COLUMN_RE` dulu dan yang tidak
  lolos ditolak **sebelum** menyentuh SQL; **nilai** kunci (tag) tetap lewat
  `?`. Aturan yang sama dengan `get_nilai_ews()` dan `get_total_padam()` — wajib
  diikuti kalau menambah field sumber baru.
- **Nama unit tetap `UNIT1`..`UNITn` apa pun pola kolomnya.**
  `Pembangkit.unit_list`, `SnapUnit`, dan kartu unit di dashboard memakai nama
  itu; kalau ikut berubah mengikuti nama kolom, whitelist unit yang sudah diisi
  akan diam-diam berhenti cocok dan pembangkit yang berbagi satu baris KIT
  kehilangan angkanya.
- **Satu pembacaan per TABEL SUMBER, bukan per pembangkit.**
  `_kelompok_sumber()` mengelompokkan pembangkit menurut `sumber_id` lebih dulu,
  jadi 25 pembangkit di 2 sumber tetap 2 query per poll. `_pembangkit_aktif()`
  dan `collect_live` memakai `select_related('sumber')`; tanpa itu tiap
  pembangkit yang dipindah memicu query sendiri di jalur yang dipoll tiap detik.
- **Satu sumber rusak hanya memadamkan pembangkit yang memakainya.**
  Validasi identifier dan seluruh pembacaan terjadi PER SUMBER
  (`_baca_satu_sumber()`), jadi tabel yang salah ketik tidak menjatuhkan
  pembangkit yang masih membaca tabel lama — justru itu inti perpindahan
  bertahap (dijaga tes).
- **Sumber utama tidak bisa dihapus, sumber yang masih ditunjuk pembangkit juga
  tidak** (`on_delete=PROTECT`). Keduanya akan mengosongkan kartu tanpa ada yang
  memutuskan begitu.
- **Mode `baris` dikunci per KODE PEMBANGKIT, mode `kolom` per KODE KIT.** Di
  mode baris tiap unit punya tag sendiri sehingga tidak ada baris KIT yang
  dipakai bersama — `Pembangkit.kode_kit` tidak berperan di sana, yang
  menentukan adalah Tag Unit KIT-nya.
- **Semua tag mode `baris` dibaca dengan satu query `IN (...)` per 200 tag**
  (batas 2100 parameter SQL Server), bukan satu query per unit. Pola per-titik
  inilah yang dulu membuat sinkronisasi OFDB praktis tidak selesai.
  `_pembangkit_aktif()` dan `collect_live` sudah `prefetch_related('tag_unit')`
  — jangan panggil `get_live_data()` dengan queryset tanpa prefetch itu.
- **MVAR dijumlahkan BERTANDA, MW di-`abs()`.** Keduanya beda sebab: P minus
  memang kesalahan polaritas wiring CT/PT, sedangkan Q minus berarti unit
  MENYERAP daya reaktif (under-excited / kondensor sinkron) — keadaan operasi
  yang sah. Pernah ada filter `> 0` pada penjumlahan MVAR (dan `CASE WHEN Q > 0`
  di `get_trend_data()`): akibatnya kartu MVAR pembangkit kosong "—" saat semua
  unitnya menyerap, dan menampilkan angka yang terlalu besar saat sebagian
  menyerap — padahal tabel unit di halaman detail menampilkan nilai aslinya dan
  sengaja mewarnainya merah. Satu layar menyebut dua hal berbeda tentang data
  yang sama; jangan kembalikan filternya (dijaga tes).
- **Unit yang P-nya tidak terbaca dibuang di mode `baris`.** Unit yang hanya
  punya Q akan tampil sebagai unit hidup tanpa daya — lebih menyesatkan daripada
  tidak ditampilkan.
- **Stempel waktu hanya ada di mode `kolom`.** Tabel bentuk baris umumnya tidak
  punya kolom waktu, jadi `timestamp` mode baris selalu None. Dashboard sendiri
  memakai jam browser untuk label "update", jadi ini tidak terlihat di layar.
- `SumberKit.setelan()` men-cache **sumber utama** `TTL_CACHE` detik per proses,
  dan `save()`/`delete()` mengosongkan cache itu — pola yang sama dengan
  `ModePemeliharaan`. Ini dibaca tiap poll `/opsis/api/live/`; jangan diganti
  jadi query per request. Sumber non-utama datang lewat `select_related`, bukan
  cache ini.
- **Kegagalan tidak pernah mematikan dashboard.** Tabel salah ketik, kolom tidak
  ada, atau baris pengaturan belum dibuat semuanya menghasilkan kartu kosong +
  `logger.error`, bukan exception. Untuk mendiagnosanya jangan buka log: aksi
  **"Uji baca sumber KIT sekarang"** melaporkan berapa dari pembangkit **yang
  memakai sumber itu** benar-benar dapat angka (itu yang membedakan "tabelnya
  salah" dari "tabelnya benar tapi Kode KIT-nya tidak cocok"), dan **"Lihat
  kolom tabel sumber"** menampilkan daftar kolomnya.

**Yang TIDAK diatur di sini**, karena tabel lain dengan siklus hidup sendiri:
frekuensi sistem (`SYS_FREQ_RT`, lewat `MSSQL_FREQ_RT_*` di `.env`), trend per
pembangkit (`HIS_MEAS_KIT`, `get_trend_data()`), dan Daya Mampu (`KIT_DMP`,
kolomnya sudah per-pembangkit di `Pembangkit.dmp_*`). Menyatukan semuanya ke
satu baris pengaturan hanya melahirkan sakelar yang artinya kabur.

---

## OPSIS — Peta Sumber Data (`/opsis/sumber-data/`)

OPSIS menarik angka dari **17 sumber**: 9 tabel MSSQL, 6 tabel snapshot
PostgreSQL yang diisi cron, dan 2 sumber luar lewat n8n. Halaman ini
menampilkan petanya lengkap dengan status kesegaran tiap sumber, dan itulah
tempat pertama yang dibuka saat sebuah angka mencurigakan.

Alasannya konkret: `SYS_FREQ_HIS` pernah berhenti diisi **42 jam tanpa
ketahuan**, karena kartu Hz di dashboard membaca `SYS_FREQ_RT` — tabel LAIN yang
kebetulan masih hidup. Tanpa peta, tidak ada satu layar pun yang bisa
menunjukkan bahwa dua angka "frekuensi" di aplikasi yang sama datang dari tabel
berbeda dengan nasib berbeda.

Petanya **deklaratif** di `opsis/sumber_data.py` (list `SUMBER`). Menambah
sumber baru = menambah satu entri, bukan menulis kode. Tiap entri menyebut fitur
pemakainya, tabel/model, hulu, siapa yang mengisi, dan catatan jebakannya.

Tiga hal yang menentukan halaman ini jujur:

- **`waktu_andal: False`** menandai kolom waktu yang ADA tapi tidak dipelihara —
  `KIT_REALTIME.DATE` dan `KIT_DMP.DATE`. Nilainya tetap ditampilkan sebagai
  keterangan, tapi statusnya `tak_andal`, **bukan** `mati`. Tanpa penanda ini
  halaman melaporkan dashboard mati padahal angkanya jelas hidup.
- **`lewati_periksa: True`** untuk sumber yang tidak punya satu tabel tunggal
  (`TRANS_*_RT`, `TitikEWS.sumber_tabel` yang dipetakan per titik).
- **`LAPIS_URUT` + sort di `periksa_semua()`.** `{% regroup %}` di template hanya
  menggabungkan item yang BERURUTAN; tanpa pengurutan, satu lapisan muncul dua
  kali begitu ada entri disisipkan di tempat yang salah.

Sebagian besar tabel realtime MSSQL (`SYS_FREQ_RT`, `ALL_TRANS_DATA`,
`IND_LOAD`, `TRANS_*_RT`) **tidak punya kolom waktu sama sekali** — nilainya
ditimpa di tempat. Kesegarannya hanya bisa dinilai lewat tabel snapshot
PostgreSQL yang menyalinnya. Ini alasan struktural kenapa lapis PostgreSQL tidak
bisa dihapus begitu saja meski terasa duplikatif.

---

## OPSIS — Armada KIT: Dashboard vs Respons Pembangkit

Dashboard dan Respons Pembangkit membaca **tabel historian yang berbeda**, dan
isi armadanya tidak selalu sama:

| | Dashboard | Respons Pembangkit |
|---|---|---|
| Sumber MSSQL | `KIT_REALTIME` | `HIS_MEAS_KIT` |
| Penentu daftar | `opsis.Pembangkit` (`kit_source()` + `unit_whitelist()`) | `RESPON_PLANTS` (`opsis/respon_registry.py`) |

Perhitungan MW-nya **sama** di kedua jalur (`abs(P)` per unit lalu dijumlahkan),
jadi kalau totalnya berbeda, penyebabnya hampir pasti armada — bukan rumus.
Pernah terukur selisih 32 MW: `BMPP25` (BMPP WOLO, ~58 MW) ada di `KIT_REALTIME`
tapi **sama sekali tidak direkam di `HIS_MEAS_KIT`**, sementara `PLTMH` (~27 MW)
sebaliknya — ada di historian tapi belum punya baris `Pembangkit` sehingga tidak
ikut terhitung di Dashboard.

Jalankan `python manage.py cek_armada_kit` sebelum menyimpulkan apa pun tentang
selisih MW. Command itu membandingkan keempat tempat sekaligus (KIT_REALTIME,
HIS_MEAS_KIT, `Pembangkit`, `RESPON_PLANTS`) dan menyebut mana yang bisa
diperbaiki dari FASOP dan mana yang tidak:

- **KIT ada di `KIT_REALTIME` tapi tidak di `HIS_MEAS_KIT`** — tidak bisa
  diperbaiki dari FASOP. Menambahkannya ke `RESPON_PLANTS` percuma, datanya
  memang tidak ada; yang perlu diminta adalah pengelola historian merekamnya.
- **KIT ada di historian tapi tidak punya `Pembangkit`** — cukup tambah barisnya
  di Admin → Opsis → Pembangkit, tanpa ubah kode.
- **KIT di `RESPON_PLANTS` yang tidak punya data** — kode lama, bersihkan dari
  registry supaya tidak menyesatkan.

Catatan lain: kolom `DATE` di `KIT_REALTIME` **tidak dipelihara** — banyak baris
bertanggal 2022–2025 padahal nilainya terbarui terus. Jangan pakai kolom itu
untuk menilai kesegaran data.

---

## OPSIS — Ekspor Beban per Pembangkit (`/opsis/export/beban-pembangkit/`)

Unduhan Excel berisi riwayat beban **semua pembangkit aktif**, satu sheet per
pembangkit (nama sheet = nama pembangkit), plus sheet **Ringkasan Sistem** di
depan (total MW + Hz per menit) dan sheet **Keterangan** di belakang. Tombolnya
di dashboard, di atas grid pembangkit, dengan dua kotak tanggal.

Gunanya bukan sekadar ekspor: ini **cadangan manual untuk analisis Respons
Pembangkit**. Sumbernya PostgreSQL (`SnapLive`), bukan MSSQL, jadi tetap bisa
diunduh saat historian tak terjangkau atau saat Respons Kit sedang tidak jalan —
tiap sheet memuat MW, MVAR, dan Hz sistem per menit sehingga respons tiap
pembangkit terhadap ayunan frekuensi masih bisa ditelusuri manual.

Dua hal yang menentukan halaman ini tetap cepat, jangan dibalik tanpa mengukur:

- **Batas rentang memakai datetime, bukan lookup `__date`.** `waktu__date__gte`
  membungkus kolom dalam fungsi cast sehingga indeks `(pembangkit, -waktu)`
  tidak terpakai dan tiap sheet memicu sequential scan atas jutaan baris
  `SnapLive`. Mengukurnya: ekspor 1 hari turun dari 18,9 detik jadi 5,6 detik
  setelah diganti `waktu__gte=awal, waktu__lt=akhir`.
- **`openpyxl.Workbook(write_only=True)`.** Mode biasa merakit objek `Cell`
  untuk tiap sel; satu hari × 23 pembangkit sudah ~200 ribu sel. Konsekuensinya
  sel tidak bisa disentuh lagi setelah `append`, jadi seluruh gaya dipasang saat
  baris dibuat (lihat `_buat_sheet`).

Rentang dibatasi `EXPORT_KIT_MAKS_HARI` (7 hari, ~30 detik) supaya satu worker
gunicorn tidak tertahan sampai timeout. Nama sheet dibersihkan dan diunikkan
sendiri oleh `_nama_sheet()` — Excel melarang `[]:*?/\` dan memotong di 31
karakter, jadi dua pembangkit berawalan sama bisa bertabrakan dan openpyxl akan
melempar error di tengah perakitan kalau tidak ditangani lebih dulu.

---

## OPSIS — Riwayat Frekuensi (tiga sumber)

Riwayat frekuensi sistem dibaca lewat **`opsis/freq_history.py`** — satu-satunya
modul yang boleh dipanggil views/command. Jangan kembali memanggil
`mssql.get_freq_range()` langsung: kalau begitu salah satu jalur (halaman atau
cron `deteksi_respon`) akan kehilangan tambalannya.

Ada **tiga** sumber, digabung per detik menurut prioritas. Detik yang sudah
terisi sumber di atasnya tidak pernah ditimpa sumber di bawahnya:

| # | Sumber | Asal | Menolong saat |
|---|---|---|---|
| 1 | `SYS_FREQ_HIS` (MSSQL) | historian SCADA, 1 baris/detik | **acuan** — dipakai di detik mana pun ia punya data |
| 2 | `opsis.SnapFreq` (PostgreSQL) | cermin no.1, diisi cron `collect_freq` | **MSSQL tak terjangkau** (koneksi putus / circuit breaker terbuka) |
| 3 | `opsis.SnapFreqRT` (PostgreSQL) | rekaman FASOP sendiri dari `SYS_FREQ_RT` lewat cron `collect_freq_rt` | **job penulis `SYS_FREQ_HIS` berhenti diisi** |

Dua mode kegagalan terakhir itu **berbeda dan butuh penambal berbeda**. No.2
tidak bisa menggantikan no.3: ia cermin dari no.1, jadi saat sumbernya berhenti
diisi, cerminnya ikut kosong di rentang yang sama. Jangan hapus salah satunya
dengan alasan "sudah ada yang lain".

Kenapa begitu: job penulis `SYS_FREQ_HIS` di sisi SCADA pernah berhenti
berhari-hari (24 Agustus 2026 15:17, didahului pemadaman parsial sejak 19
Agustus) dan **seluruh Respons Pembangkit ikut mati** — padahal `SYS_FREQ_RT` di
server yang sama tetap hidup, dan kartu Hz di dashboard (yang membaca RT) tetap
normal sehingga masalahnya tidak kelihatan selama ±42 jam. Dengan penggabungan
ini, historian tetap jadi acuan begitu pulih, tanpa perlu mengganti setelan.

Yang perlu diketahui saat mengubahnya:

- **Historian selalu menang** di detik yang sama. `SnapFreqRT` hanya mengisi
  detik kosong, jadi angka resmi tidak pernah tertimpa rekaman sendiri.
- **Zona waktu harus disamakan.** MSSQL mengembalikan datetime *naive* (waktu
  lokal server historian), PostgreSQL menyimpan *aware* (UTC, karena
  `USE_TZ=True`). Tanpa `_ke_naive_lokal()`, kedua deret meleset 8 jam saat
  digabung — dan hasilnya tetap "terlihat wajar", jadi tidak akan ketahuan
  kecuali dicek.
- **Resolusi menentukan gunanya.** Analisis respons memakai jendela −60/+180
  detik; pada 1 sampel/menit itu cuma ~4 titik dan ayunan 10–20 detik tak
  terlihat. Cron harus `collect_freq_rt --loop --interval 1 --durasi 55`
  (1 sampel/detik, menyamai `SYS_FREQ_HIS`), bukan `collect_freq_rt` polos.
  Pasang lewat `bash deploy/setup_freq_rt_cron.sh` (idempotent).
- `ambil_range_detail()` mengembalikan `(deret, info)` dengan hitungan berapa
  detik benar-benar DIPAKAI dari masing-masing sumber (`historian`/`snapfreq`/
  `postgres`) — bukan berapa yang tersedia, supaya angkanya terbaca sebagai
  "berapa yang ditambal". `keterangan(info)` memberi teksnya untuk ditampilkan;
  pakai itu daripada mengarang label sumber di template.
- Urutan prioritas ditentukan **urutan tuple** di `ambil_range_detail()`. Menukar
  barisnya menukar siapa yang menang — jangan diubah tanpa sengaja.
- Rekaman ini **tidak bisa mengisi masa lalu**. Lubang sebelum cron dipasang
  hanya bisa dipulihkan dari arsip historian — perbaikan di sisi SCADA tetap
  perlu dikejar.

---

## OPSIS — Mode Pemeliharaan (`opsis.ModePemeliharaan`)

Sakelar tunggal di site admin (**Opsis → Mode Pemeliharaan OPSIS**, satu baris
pk=1, tombol Tambah/Hapus dimatikan) yang menutup **seluruh** `/opsis/*` dan
menggantinya dengan `opsis/pemeliharaan.html` (HTTP 503 + `Retry-After`).
Dipakai mis. selama koneksi ke historian MSSQL belum tersedia, supaya halaman
OPSIS tidak menampilkan angka kosong sambil menembak MSSQL terus-menerus.

Penegakannya di `devices.middleware.OpsisMaintenanceMiddleware`, **bukan** di
tiap view — jadi rute OPSIS baru otomatis ikut tertutup tanpa perlu diingat.
Yang perlu diketahui saat mengubahnya:

- Permintaan ke `/opsis/api/*` (dan XHR lain) dijawab **JSON** 503, bukan HTML,
  supaya poller tidak menelan HTML sebagai JSON.
- Superuser tetap bisa masuk selama `boleh_superuser` dicentang; request-nya
  ditandai `request.opsis_pemeliharaan = True` dan `opsis_base.html` menampilkan
  pita penanda. Hilangkan centangnya untuk menutup OPSIS tanpa kecuali.
- `ModePemeliharaan.status()` men-cache barisnya `TTL_CACHE` detik per proses
  (dibaca tiap request `/opsis/*`), dan `save()` menyegarkan cache di worker yang
  menyimpan. Jadi perubahan dari admin berlaku instan di satu worker dan paling
  lambat beberapa detik di worker lain — jangan ganti jadi query per request.
- Cron pengumpul data (`collect_live`, `collect_freq`, dsb.) tidak lewat
  middleware sama sekali, jadi pengumpulan data tetap jalan selama pemeliharaan.

---

## OPSIS — Sakelar Tampilan Dashboard (`opsis.PengaturanDashboard`)

Baris tunggal (pk=1) di **Admin → Opsis → Pengaturan Tampilan Dashboard** yang
menyembunyikan bagian dashboard yang sedang tidak dibutuhkan. Saat ini dua
sakelar: **Beban Trafo Distribusi** dan **Beban Trafo IBT**.

Tiga aturan yang menentukan sakelar ini berguna, bukan sekadar `display:none`:

- **Satu sakelar mematikan kartu ringkasan DAN chart-nya sekaligus.** Keduanya
  membahas hal yang sama dan dilayani satu fungsi poll yang sama
  (`loadTrafoChart` mengisi kartu sekaligus chart), jadi memisahkannya hanya
  melahirkan kombinasi yang tidak berarti — chart tanpa kartunya.
- **Mematikan juga MENGHENTIKAN polling-nya**, bukan sekadar menyembunyikan
  elemennya. Endpoint trafo menembak MSSQL tiap 2 detik; menariknya terus untuk
  sesuatu yang tidak dilihat siapa pun adalah beban percuma pada historian.
  Interval-nya tetap hidup (isinya dijaga `if (TAMPIL...)`) supaya menyalakan
  lagi dari admin langsung jalan tanpa reload.
- **Status ikut tiap poll `/opsis/api/live/`**, bukan hanya saat render — alasan
  yang sama dengan kartu Total Padam: dashboard ini dipasang di layar yang
  menyala berjam-jam, jadi mematikannya dari admin tidak akan terlihat sampai
  ada yang me-refresh layar ruang operasi. Karena itu elemennya **tetap
  dirender** lalu disembunyikan, bukan dihapus dari HTML — kalau dihapus,
  menyalakannya lagi tidak akan pernah terlihat tanpa reload.

Keadaan tampil dipegang satu objek JS (`TAMPIL`) yang dibaca oleh penyembunyian
elemen maupun gerbang polling. Kalau keduanya membaca sumber berbeda, elemennya
bisa hilang sementara polling-nya jalan terus (atau sebaliknya).

`PengaturanDashboard.status()` men-cache barisnya `TTL_CACHE` detik per proses
dan `save()` menyegarkan cache di worker yang menyimpan — pola yang sama dengan
`ModePemeliharaan`. Jangan diganti jadi query per request: ini ikut dibaca tiap
poll `api_live()`.

---

## OPSIS — Kartu Total Padam (`opsis.KartuPadam`)

Kartu tambahan di baris kartu beban dashboard OPSIS, seluruhnya **data bukan
kode**: baris tunggal (pk=1) di site admin (**Opsis → Kartu Total Padam**) yang
menentukan kartunya tampil atau tidak, judul/satuan/warnanya, dan tabel MSSQL
tempat angkanya dibaca. Menghidupkan, mematikan, atau memindahkan sumbernya
tidak butuh migrasi maupun redeploy — sama seperti menambah Pembangkit atau
titik EWS.

Bentuk `sumber_*`-nya sengaja mengikuti `opsis.TitikEWS.sumber_*` (tabel + kolom
nilai + kolom kunci + nilai kunci + faktor skala), ditambah `agregasi`:

| `agregasi` | SQL | Dipakai saat |
|---|---|---|
| `jumlah` (bawaan) | `SUM(kolom nilai)` | total MW padam dari beberapa titik |
| `hitung` | `COUNT(*)` | jumlah penyulang/GI yang padam |
| `nilai` | `TOP 1 kolom nilai` | tabel yang sudah menyimpan totalnya |

Nilai kunci boleh diisi beberapa dipisah koma (`PADAM_MKS,PADAM_KDI`);
Kolom Kunci yang dikosongkan berarti seluruh isi tabel dipakai.

Yang perlu diketahui saat mengubahnya:

- **Status on/off ikut dikirim setiap poll, bukan hanya saat render.** Kartunya
  selalu ada di HTML dan disembunyikan lewat JS. Dashboard ini dipasang di layar
  yang menyala berjam-jam; kalau tampil-tidaknya hanya ditentukan saat render,
  mematikannya dari admin tidak terlihat sampai ada orang yang me-refresh layar
  ruang operasi. Judul, satuan, dan warna ikut jalur yang sama dengan alasan
  yang sama.
- **Nama tabel/kolom datang dari input admin, jadi tidak bisa jadi bind
  parameter.** `mssql.get_total_padam()` memvalidasinya dengan
  `_TABLE_RE`/`_COLUMN_RE` dan menolak spesifikasi yang tidak lolos **sebelum**
  menyentuh SQL; **nilai** kunci tetap lewat `?`. Aturan yang sama dengan
  `get_nilai_ews()` — wajib diikuti kalau menambah field sumber baru.
- **Kolom kunci terisi tapi nilai kuncinya kosong = tanpa penyaring.** Menyaring
  dengan daftar kosong akan mengembalikan 0 dan terbaca sebagai "tidak ada yang
  padam", padahal yang salah adalah pengaturannya.
- `/opsis/api/total-padam/` dibungkus `_hz_cached('total_padam', ...)` TTL 2
  detik sementara browser memoll tiap 5 detik — penjaga yang sama dengan
  endpoint Hz dan EWS; jangan dilepas.
- **Kegagalan tampil di kartunya, bukan sebagai error HTTP.** MSSQL mati, tabel
  salah ketik, atau sumber belum diatur semuanya menghasilkan `nilai: null`
  plus teks `error` yang dicetak di bawah angka — itulah yang menjawab "kenapa
  kartu saya kosong" tanpa membuka log server. Dari admin, aksi **"Uji baca
  nilai dari MSSQL"** dan **"Lihat kolom tabel sumber"** menjawabnya lebih
  cepat lagi.
- Sumbernya terdaftar di `/opsis/sumber-data/` dengan `lewati_periksa: True` —
  tabelnya berbeda per konfigurasi, jadi kesegarannya tidak bisa diperiksa dari
  peta sumber data.

---

## OPSIS — Peta Pembangkit (`/opsis/peta/`)

Peta sebaran pembangkit se-Sulawesi: ikon per jenis (PLTA/PLTU/PLTD/…) berisi
daya aktifnya, plus tabel DMN / P / Q semua pembangkit di kartu sebelah kanan.
Halaman ini **tidak punya endpoint API sendiri** — ia memoll `/opsis/api/live/`
yang sama dengan dashboard tiap 5 detik, supaya angka di peta, tabel, dan kartu
dashboard tidak pernah berbeda. Kalau perlu field baru di peta, tambahkan di
`api_live()` sekali, jangan bikin endpoint kedua.

Posisi pin diselesaikan `Pembangkit.posisi_peta()` dengan urutan: `peta_x`/`peta_y`
(persen viewBox — diisi lewat mode **Atur Peta** di halaman itu sendiri, atau
manual dari site admin) → `hop_map.posisi_pembangkit(nama)` (tabel bawaan,
pencocokan nama mengabaikan spasi/tanda baca) → tidak dipetakan (pembangkit tetap
muncul di tabel + disebut di catatan bawah peta). Menambah entri permanen
dilakukan di `_EXTRA_LATLON` (`opsis/hop_map.py`) sebagai lat/long, diproyeksikan
`proyeksi()` dengan konstanta yang sama seperti pin dashboard HOP — jangan
mengarang persen langsung supaya peta HOP dan Peta Pembangkit tetap sebidang.

**Mode Atur Peta** (tombol di kanan atas, hanya superuser/role Opsis — aturan
`_bisa_atur_peta()`, sama dengan penanda ketidaksesuaian data): ikon diseret
langsung di peta, pembangkit yang belum punya ikon diseret dari daftar "Tidak
tampil di peta" ke peta, "Posisi bawaan" mengosongkan `peta_x`/`peta_y` lagi, dan
"Sembunyikan" mematikan `tampil_di_peta`. Semua perubahan baru masuk database saat
Simpan ditekan (`POST /opsis/peta/simpan/`, body JSON
`{posisi:[{pk,x,y}], hapus:[pk], sembunyi:[pk]}`), lalu halaman dimuat ulang.

**Ikon kelompok (`opsis.KelompokPeta`).** Satu ikon bisa mewakili beberapa
pembangkit sekaligus (mis. rumpun Tello) supaya peta hanya menampilkan titik
besar. Dibuat lewat **Atur Peta → Ikon kelompok baru** (atau site admin):
namanya tampil sebagai keterangan di bawah ikon, lencana kecil menunjukkan jumlah
anggota, dan tooltip memuat daftar anggota beserta dayanya. Dayanya **tidak
disimpan** — dijumlahkan di browser dari `NILAI` (isi `/opsis/api/live/`) yang
sama dengan ikon biasa, jadi angka peta dan tabel tidak mungkin berbeda.
Pembangkit yang jadi anggota kelompok yang tampil **tidak** digambar sebagai ikon
sendiri dan sengaja tidak masuk daftar "Tidak tampil di peta" — kalau masuk, ia
bisa diseret jadi ikon kedua dan dayanya terhitung dua kali di peta. Semuanya
tetap ada di tabel daya.

**Tampil/sembunyi terpisah dari koordinat.** Mengosongkan `peta_x`/`peta_y` TIDAK
menghilangkan ikon — pembangkit yang namanya terdaftar di `hop_map.py` muncul lagi
di posisi bawaannya. Yang menentukan muncul-tidaknya ikon adalah
`Pembangkit.tampil_di_peta` (juga bisa dicentang massal dari daftar admin, mis.
untuk hanya menampilkan pembangkit berbeban besar). Pembangkit yang disembunyikan
tetap masuk tabel daya di sebelah peta.

Berkas SVG peta dan ikon yang bisa diedit ada di `docs/peta/` (lihat README di
sana untuk cara mengembalikan hasil editnya ke kode).

Pembangkit yang berdekatan (rumpun Tello, gugusan Manado) digeser `_sebar_pin()`
di `opsis/views.py` supaya ikon + label MW-nya tidak bertumpuk; ambangnya
`PIN_MIN_DX`/`PIN_MIN_DY` — sesuaikan keduanya bila ukuran ikon/label di template
diubah, kalau tidak label akan mulai saling menimpa lagi. Pin dengan posisi manual
**tidak pernah ikut digeser** — kalau aturan itu dilonggarkan, hasil seret-lepas
akan pindah sendiri begitu halaman dimuat ulang.

Warna per jenis pembangkit hidup di `opsis.models.JENIS_WARNA` dan dikirim ke
template lewat `json_script`. Jangan menyalin dict warna itu ke dalam `<script>`
template baru.

---

## OPSIS — EWS Defense Scheme (`/opsis/ews/`)

Halaman peringatan dini yang menunjukkan **jarak nilai ukur realtime terhadap
ambang setting rele defense scheme** (UVLS, OVTS, OVCS, UVRS, OFGS, UFLS, OLS,
OGS, ADS, UPLS, ISLAND) — supaya skema yang mendekati ambang kerjanya terlihat
sebelum skema itu benar-benar bekerja.

Seluruh isinya **data, bukan kode**: kolom parameter (`opsis.KolomEWS`) dan
titiknya (`opsis.TitikEWS`) didaftarkan lewat site admin — termasuk tabel dan
kolom MSSQL tempat nilai ukurnya dibaca. Menambah skema baru **tidak perlu
migrasi maupun redeploy**, sama seperti menambah Pembangkit. Isi awal 93 titik
dari berkas *Defense Scheme UP2B Makassar 2026.xlsx* dipasang dengan
`python manage.py seed_ews` (idempotent).

**Pemetaan ke MSSQL: tabel + kolom nilai + kolom kunci + nilai kunci.** Bentuknya
sengaja sama dengan `opsis.Trafo.sumber_*` — mis. `dbo.SYS_FREQ_RT` / `VALUE` /
`ANALOG` / `FREQ_MKS`. `faktor_skala` mengubah satuan (0.001 bila historian
menyimpan Volt sementara halaman menampilkan kV). Kolom kunci yang dikosongkan
berarti tabelnya hanya satu baris (`SELECT TOP 1`). `sumber_tabel` kosong =
titik tampil "belum termonitor", bukan error.

Yang perlu diketahui saat mengubahnya:

- **`get_nilai_ews()` mengelompokkan titik per `(tabel, kolom_kunci, kolom_nilai)`
  dan menembak SATU query `IN (...)` per kelompok.** Jangan diubah jadi satu
  query per titik: 93 titik pada 2 tabel harus tetap 2 query tiap poll, bukan 93.
  Pola per-titik inilah yang dulu membuat sinkronisasi OFDB praktis tidak selesai
  (lihat "Kinerja SCADATEL"). Kunci di-chunk 200 per query (batas 2100 parameter
  SQL Server).
- **Nama tabel/kolom datang dari input admin, jadi tidak bisa jadi bind parameter.**
  Semuanya divalidasi `_TABLE_RE`/`_COLUMN_RE` dulu dan kelompok yang tidak lolos
  dilewati dengan `logger.error` tanpa pernah menyentuh SQL; **nilai** kunci tetap
  lewat `?`. Aturan ini wajib diikuti kalau menambah field sumber baru.
- **Margin dan status dihitung di `TitikEWS.margin()`/`.status()` (Python), bukan
  di JavaScript.** Template hanya menggambar. Kalau nanti ditambah blast WhatsApp,
  alert dan tampilan otomatis memakai aturan yang sama — jangan menyalin ulang
  perhitungannya ke `<script>`.
- Margin dinormalkan agar bisa diurutkan lintas besaran: pecahan terhadap nominal
  (tegangan), Hz absolut (frekuensi), pecahan terhadap setting (arus/daya).
  Ambang waspada bawaan ada di `AMBANG_WASPADA_DEFAULT`, bisa ditimpa per titik.
- `/opsis/api/ews/` dibungkus `_hz_cached('ews', ...)` TTL 2 detik sementara
  browser memoll tiap 5 detik — satu query per worker walau banyak tab terbuka.
  Ini penjaga yang sama dengan endpoint Hz; jangan dilepas.
- Warna tag skema hidup di `opsis.models.SKEMA_WARNA` dan dikirim ke template
  lewat `json_script`. Jangan menyalin dict itu ke `<script>` template baru.

**Ambang setting disunting langsung dari kartu, pemetaan MSSQL tidak.** Tombol
pensil di kartu (`/opsis/ews/simpan/`) membuka isian setting/nominal/arah/ambang
waspada/time delay untuk **teknisi (`role='technician'`) dan superuser** —
setting rele berubah di lapangan tanpa harus menunggu akses site admin. Field
`sumber_*` sengaja **tidak** ada di endpoint itu: salah ketik nama tabel tidak
boleh bisa terjadi dari layar monitoring, jadi mengarahkan titik ke historian
tetap hanya lewat site admin. Endpoint menerima koma desimal (`133,5`) karena
begitulah operator mengetik, dan setiap perubahan dicatat ke `auditlog` lengkap
dengan nilai lama → baru. Saat sebuah kartu sedang disunting, kolomnya tidak
digambar ulang oleh polling — kalau aturan itu dilepas, isian dan fokus kursor
akan terhapus tiap 5 detik di tengah pengetikan.

Belum tahu nama kolom sebuah tabel historian? `python manage.py probe_tabel_ews
dbo.KIT_REALTIME` menampilkan daftar kolom + baris contoh. Dari admin, aksi
**"Lihat kolom tabel sumber"** dan **"Uji baca nilai dari MSSQL"** (Opsis → Titik
EWS) menjawab "kenapa kartu saya kosong" tanpa membuka log server.

---

## Device Monitor — Instansi Zabbix (`device_mon.ZabbixInstance`)

`device_mon` bisa memantau **lebih dari satu server Zabbix sekaligus** — mis.
**Zabbix Telkom** (peralatan telekomunikasi, sudah ada sejak awal) dan
**Zabbix Prosis** (peralatan proteksi & SCADA), masing-masing baris di
**Admin → Device Mon → Instansi Zabbix**. Pola yang sama dengan
`opsis.SumberKit` — baris admin, bukan kode, yang membedakan instansi, jadi
menambah instansi ketiga nanti tidak perlu migrasi maupun redeploy.

Baris pertama ("Zabbix Telkom", `kode='telkom'`) dibuat oleh migrasi data
dengan **seluruh field kredensial dikosongkan** — kosong berarti jatuh ke
`ZABBIX_API_*`/`ZABBIX_WEBHOOK_TOKEN` di `.env` (lihat `*_efektif()` di
`ZabbixInstance`), jadi pemasangan yang sudah ada sebelum model ini dibuat
tidak berubah perilakunya sama sekali. Instansi baru mengisi field-nya
sendiri di Admin — bukan menambah env var per instansi, karena `kode` dipilih
bebas oleh admin, bukan dipatok di kode.

`kode` dipakai di URL: `/device-mon/zabbix/<kode>/`,
`/device-mon/zabbix/<kode>/webhook/`, dst. Yang perlu diketahui saat
menambah instansi atau mengubah rute ini:

- **`ZabbixHost.zabbix_hostid` unik PER INSTANSI**
  (`unique_together = ('instance', 'zabbix_hostid')`), bukan global — dua
  server Zabbix berbeda boleh kebetulan memakai hostid yang sama untuk host
  yang berbeda. `sync_zabbix` dan webhook receiver selalu
  `get_or_create(instance=..., zabbix_hostid=...)`, tidak pernah
  `zabbix_hostid` saja.
- **Token webhook per instansi, bukan satu token bersama.** URL lama
  `/device-mon/zabbix/webhook/` (tanpa `<kode>`) tetap dilayani sebagai alias
  **langsung** ke instansi `telkom` (bukan redirect 302 — Zabbix mengirim
  POST, dan redirect POST tidak bisa diandalkan lewat skrip webhook Media
  Type), supaya Action yang sudah dikonfigurasi di Zabbix Telkom tidak perlu
  diubah. Instansi baru (Prosis, dst.) memakai path baru
  `/device-mon/zabbix/<kode>/webhook/` sejak awal.
- **Path halaman lama (dashboard/group/gangguan tanpa `<kode>`) di-redirect
  302 ke instansi `telkom`** — pola yang sama dengan
  `/streaming/dinding/` → `/streaming/multi-view/`. Sengaja bukan 301 supaya
  browser yang pernah membukanya tetap bertanya ke server kalau path itu
  suatu saat dipakai untuk hal lain.
- **`kode` tidak boleh salah satu dari `webhook`/`gangguan`/`group`/`host`/
  `api`** (`ZabbixInstance.KODE_TERPAKAI`, ditolak di `clean()`) — kata-kata
  itu sudah dipakai sebagai segmen path literal di `device_mon/urls.py`.
  Rute lama (`zabbix/webhook/`, `zabbix/gangguan/`, `zabbix/group/<..>/`)
  **harus** didaftarkan sebelum `zabbix/<slug:kode>/...` di `urls.py` —
  kalau urutannya dibalik, pola `<slug:kode>` yang dicek lebih dulu akan
  "mencuri" path literal itu (mis. `POST /zabbix/webhook/` nyasar ke
  `zbx_dashboard(kode='webhook')`).
- **Host detail (`/device-mon/zabbix/host/<hid>/`) sengaja TIDAK punya
  `<kode>` di URL** — hashid pk sudah unik lintas instansi, dan instansi
  pemiliknya (untuk breadcrumb) diambil dari `host.instance` sendiri.
- **`ZabbixGroup` (grup manual, dikelola di Admin) juga milik satu
  instansi** (`unique_together = ('instance', 'nama')`) — grup "Router" di
  Zabbix Telkom dan "Router" di Zabbix Prosis adalah dua baris terpisah,
  boleh berbagi nama. Sidebar Device Monitor menampilkan satu bagian per
  instansi aktif, masing-masing dengan grupnya sendiri
  (`device_mon.context_processors.zbx_groups`, kunci konteks
  `zbx_instansi_list`).
- **`sync_zabbix` melewati semua instansi aktif dalam satu jalan cron**,
  satu koneksi API per instansi (`ZabbixInstance.client()`). Satu instansi
  gagal (URL salah, token kedaluwarsa) **tidak menghentikan instansi lain**
  — pola yang sama dengan "satu sumber rusak hanya memadamkan pembangkit
  yang memakainya" di `opsis.SumberKit`. `--instansi <kode>` membatasi ke
  satu instansi saja (mis. untuk debug).
- **Tujuan blast WhatsApp punya tingkatan tambahan**: kolom "Grup WA Khusus"
  host → `ZabbixInstance.wa_chat_ids` ("Tujuan WA Default" instansi itu) →
  `WA_CHAT_IDS_ZABBIX` → `WA_CHAT_IDS` di `.env`. Instansi baru (Prosis)
  biasanya diisi tujuan WA-nya sendiri di Admin, bukan env var baru.
- **`ZabbixHost.objects.create(...)` tanpa `instance=` tidak error** — field
  itu punya `default=` yang memanggil `ZabbixInstance.ambil_default()`
  (auto-membuat/memakai baris `kode='telkom'`), supaya kode lama (shell,
  skrip, tes) yang belum tahu soal multi-instansi tetap jalan. Ini
  kenyamanan pembuatan objek, **bukan** aturan runtime — dashboard tetap
  memfilter host berdasarkan `instance` yang sungguhan.

- **Riwayat log di halaman admin Host Zabbix & RTU adalah tabel bacaan
  (`device_mon.admin.tabel_log`), jangan dikembalikan jadi inline.** Inline
  mengirim isian tersembunyi untuk setiap baris log, dan `max_num` tidak
  membatasi baris yang sudah ada; mulai ±325 log, Save dijawab Bad Request 400
  (`TooManyFieldsSent`). Lokasi & Perangkat FASOP diisi langsung dari daftar
  host; pilihannya berlabel "nama — lokasi" karena nama perangkat kembar di
  banyak lokasi. Dijaga `device_mon/tests_admin.py`.

Dari Admin, aksi **"Uji koneksi Zabbix API sekarang"** (Instansi Zabbix)
menjawab "kenapa host instansi ini tidak muncul" tanpa membuka log server —
sama seperti aksi "Uji baca sumber KIT sekarang" di OPSIS.

---

## Device Monitor — Rekap Semua Sumber (`/device-mon/`)

Membuka Device Monitor langsung mendarat di **rekap**, gaya layar NOC: baris
total gabungan di atas, lalu satu bagian per sumber — RTU (SCADA), kemudian
tiap `ZabbixInstance` aktif menurut `urutan` — berisi **kartu donut per grup
host** (OK / Warning / Problem / Tidak diketahui, jumlah host di tengah,
availability hari ini). RTU tidak punya grup, jadi tampil sebagai satu kartu
"Semua RTU". Klik kartu → halaman grup itu (`dm_zbx_group_detail`). Isinya dari
`/device-mon/api/rekap/` (`views.api_rekap`), dipoll tiap 15 detik.

Rekap sengaja **tidak** memuat daftar gangguan per perangkat — versi pertamanya
punya tabel "Gangguan Aktif", dan dihapus atas permintaan pengguna: daftar itu
sudah ada di dashboard tiap sumber. Donutnya SVG buatan sendiri (bukan Chart.js)
karena digambar ulang tiap poll untuk belasan kartu sekaligus.

Dashboard RTU yang dulu menempati `/device-mon/` pindah ke **`/device-mon/rtu/`**
(`dm_rtu_dashboard`, template `rtu_dashboard.html`) dan punya bagian sidebar
sendiri ("RTU (SCADA)" → Ringkasan / Histori Gangguan / Availability), sejajar
dengan bagian tiap instansi Zabbix. **Nama URL `dm_dashboard` sengaja tetap
dipakai untuk `/device-mon/`** — sidebar FASOP utama dan tes Dispatcher
merujuknya, dan yang mereka maksud memang "pintu masuk Device Monitor", bukan
khusus RTU.

Yang perlu diketahui saat mengubahnya:

- **Angka rekap dan angka dashboard sumbernya dihitung fungsi yang SAMA**:
  `_statistik_rtu()` (dipakai `api_status` + `api_rekap`),
  `_statistik_zabbix()` (dipakai `zbx_api_summary` + `api_rekap`), dan
  `_statistik_grup()` untuk rincian per grup (dipakai keduanya juga). Rekap
  adalah halaman yang diklik untuk masuk ke dashboard sumber; kalau keduanya
  menyebut angka berbeda, tidak ada yang tahu mana yang benar. Dijaga
  `test_angka_sama_dengan_dashboard_sumbernya` dan
  `test_kartu_grup_sama_dengan_ringkasan_instansi` — jangan menghitung ulang
  total/availability/grup di `api_rekap`.
- **Urutan grup = urutan sidebar**: `ZabbixGroup.Meta.ordering` (`urutan`,
  `nama` — kolom "Urutan Tampil" di admin), lalu `(Tanpa Grup)` paling akhir.
  Rekap, halaman Ringkasan instansi, dan sidebar memakai urutan yang sama
  (dijaga `test_urutan_grup_ikut_sidebar`). Sebelumnya Ringkasan mengurutkan
  abjad sehingga `(Tanpa Grup)` selalu di depan dan "Urutan Tampil" diabaikan.
- **Membangun URL grup dengan `encodeURIComponent` di browser**, sama seperti
  halaman Ringkasan — bukan `reverse()` di server: konverter `str` menolak `/`,
  jadi satu nama grup bergaris miring akan menjatuhkan seluruh `api_rekap`
  dengan `NoReverseMatch`.
- **Kunci JSON per sumber netral** (`normal`/`gangguan`/`warning`/`unknown`)
  karena istilahnya beda (RTU: UP/DOWN, Zabbix: OK/Problem); label aslinya
  ikut dikirim (`label_normal`/`label_gangguan`) dan itulah yang ditampilkan.
- **Klasifikasi host Zabbix tetap lewat `state_class()`** — host PROBLEM ber-
  severity di bawah ambang masuk "Warning", bukan "Gangguan", persis seperti
  di dashboard instansinya. RTU tidak punya warning (selalu 0).
- Instansi Zabbix yang `aktif=False` tidak ikut di rekap sama sekali, sama
  seperti di sidebar.
- **Tes `device_mon` membuat instansi lewat `_instansi()` (`update_or_create`),
  bukan `ZabbixInstance.objects.create()`.** Migrasi 0009 memasang kolom FK
  `instance` dengan `default=` yang memanggil `ambil_default()`, jadi baris
  `kode='telkom'` sudah lahir di database tes saat migrasi jalan — `create()`
  dengan kode itu gagal `IntegrityError`. Itulah penyebab 14 tes device_mon
  yang dulu merah. Tes yang butuh tabel kosong menghapus barisnya dulu.

---

## Device Monitor — DC Monitoring (`/device-mon/dc/`, `device_mon/dcmon.py`)

Sub menu **DC Monitoring** di sidebar Device Monitor menampilkan isi tabel
`sys_dcmon`, yang diisi sistem lain (bukan FASOP). Halamannya memoll
`/device-mon/dc/api/` tiap `DCMON_REFRESH_DETIK` (bawaan **5 detik**, minimum 2,
atas permintaan pengguna — dulu 30 detik).

- **Bacaan tabel di-cache per worker sedikit di bawah interval itu**
  (`dcmon.baca_dcmon_cached()` → `opsis.cache.nilai_cached`), jadi berapa pun
  tab yang terbuka, satu worker paling banyak membaca `sys_dcmon` sekali per
  interval. Tab yang tersembunyi tidak memoll, dan poll tidak menumpuk kalau
  satu bacaan lebih lama dari intervalnya. Jangan panggil `baca_dcmon()`
  langsung dari view.
- **`DCMON_*` baru benar-benar terbaca dari `.env` sejak blok DC Monitoring di
  `settings.py` ditambahkan** (Des 2026). Sebelumnya `dcmon.py` membaca lewat
  `django.conf.settings` yang tidak pernah mengisinya, jadi yang berlaku selalu
  nilai bawaan — termasuk `DCMON_SOURCE`.

- **Struktur kolom tidak dipatok di kode.** `baca_dcmon()` membaca `SELECT *`
  (maks. `BATAS_BARIS`), lalu `tebak_peran()` menebak kolom nama / status /
  waktu / nilai dari nama kolom dan tipe nilainya. Kolom baru langsung ikut
  tampil; yang ditebak hanya pewarnaan dan kartu ringkasan. Kartu
  Normal/Warning/Gangguan hanya muncul bila ada kolom status TEKS — angka 0/1
  sengaja tidak ditebak karena artinya beda per tabel.
- **Lokasi tabel** diatur `.env`: `DCMON_SOURCE=auto` (bawaan: PostgreSQL FASOP
  bila tabel `DCMON_TABLE`, bawaan `sys_dcmon`, ada di sana; selain itu historian
  MSSQL `DCMON_MSSQL_TABLE`, bawaan `dbo.SYS_DCMON`) | `postgres` | `mssql`.
  Nama tabel MSSQL divalidasi regex sebelum menyentuh SQL; MSSQL tetap read-only.
- **Isi sebenarnya satu titik ukur per baris** (`id, nama titik, nilai`) dengan
  nama berpola `<GI>_RECTIF<n>_<VDC|IDC><k>` (mis. `TELLO5_RECTIF1_VDC1`).
  `kelompokkan_rectifier()` mengurainya jadi satu kartu per (GI, rectifier);
  baris yang tidak berpola tetap ada di "Data Mentah". Dikonfirmasi pengguna:
  **VDC1 = tegangan baterai, VDC2 = tegangan beban**. VDC3 & IDC1..3 belum,
  jadi labelnya tetap nama titiknya — jangan menebak artinya di label.
- **Ambang batas diatur di site admin, bukan `.env`** (**Admin → Device Mon →
  Ambang Batas DC Monitoring**, `device_mon.AmbangDcmon`, satu baris per besaran
  VDC1/VDC2/IDC1…): batas minimum & maksimum (zona MERAH, status gangguan),
  batas aman bawah & atas (di luar = kuning/warning, di dalam = hijau), skala
  gauge, label, dan tampil-sebagai-gauge. `AmbangDcmon.status_nilai()` adalah
  satu-satunya aturan — status rectifier (terburuk dari besarannya) dan warna
  angka di gauge (`kelas_besaran`) sama-sama memakainya; zona warna busur gauge
  digambar dari angka yang sama. Kolom kosong = sisi itu tidak dibatasi;
  besaran tanpa satu pun ambang tidak ikut menentukan status. Semua titik 0 =
  gangguan. Migrasi `0012` mengisi VDC1 dari `DCMON_VBAT_*` lama (46/50/58)
  + batas maksimum 60 V, dan VDC2 tanpa ambang; setelah itu `DCMON_VBAT_*` tidak
  dibaca lagi. `peta()` di-cache `TTL_CACHE` per proses (dibaca tiap poll),
  `save()`/`delete()` mengosongkannya.
- **Tampilan per rectifier berupa gauge** (SVG buatan sendiri, bukan Chart.js —
  digambar ulang tiap poll untuk puluhan gauge). Klik gauge/rectifier membuka
  modal grafik riwayat; garis ambang yang digambar milik besaran yang diklik.
  Tidak ada lagi kartu grafik di atas halaman (dihapus atas permintaan pengguna);
  grafik hanya dipoll selama modalnya terbuka.
- **Gauge arus (IDC) hijau polos** atas permintaan pengguna: `AmbangDcmon.gauge_polos`
  menggambar busur hijau penuh tanpa zona merah/kuning. Baris IDC baru otomatis
  dicentang (`save()`), migrasi `0013` mencentang yang sudah ada. Ini hanya soal
  gambar — ambang yang diisi tetap menentukan status rectifier.
- **Kegagalan dikembalikan sebagai `error` di JSON**, bukan exception — halaman
  menampilkan pesan + sumber yang dicoba. Dijaga `device_mon/tests_dcmon.py`.
- **Grafik riwayat per rectifier dari `device_mon.SnapDcmon`**, diisi cron
  `collect_dcmon` tiap menit (satu baris per titik per menit). `sys_dcmon`
  hanya menyimpan nilai terkini, jadi tabel ini satu-satunya sumber histori —
  pola yang sama dengan `SnapTrafo`/`collect_trafo`. Command-nya membaca lewat
  `dcmon.baca_mentah()`, aturan lokasi tabel yang SAMA dengan halaman, jadi
  halaman dan riwayat tidak bisa membaca tabel berbeda. Sumber tak terjangkau =
  tidak menulis apa pun (nol akan tergambar sebagai "semua rectifier mati").
  Retensi `DCMON_RETENSI_HARI` (bawaan 30; ~ratusan titik × 1440/hari, jadi
  jangan dinaikkan sembarangan). `gi`/`rectifier`/`besaran` disimpan terurai
  supaya grafik satu rectifier cukup satu query berindeks.
- `/device-mon/dc/api/riwayat/?gi=&rectifier=&jam=` (maks 168): rentang di atas
  720 menit dirata-rata per ember, celah > 3 ember jadi titik `null` (garis
  putus, bukan angka karangan). Tiap besaran di balasannya membawa ambang dari
  `AmbangDcmon`. Grafik dipoll 60 detik.

```
* * * * * cd /path/to/fasop && python manage.py collect_dcmon >> /var/log/fasop/collect_dcmon.log 2>&1
```

---

## Dokumentasi — Tabel Data (`/dokumentasi/tabel/`, `dokumentasi/tabel_data.py`)

Tabel bebas yang kolom & barisnya ditentukan pengguna — dibuat kosong (isi
jumlah kolom × baris) atau diimpor dari .xlsx/.csv, lalu disunting di editor
bergaya spreadsheet (tempel langsung dari Excel). Lahir untuk daftar IP RTU
IEC 104/101, tapi sengaja generik: data tabular baru **tidak butuh model,
migrasi, maupun redeploy**. Dijaga `dokumentasi/tests_tabel_data.py`.

Model: `TabelData` (nomor `TB-YYYYMM-XXXX`, `versi`), `KolomTabel`,
`BarisTabel` (`nilai` = JSON `{kunci_kolom: teks}`, sel kosong tidak
disimpan), `RevisiTabel` (salinan utuh per versi, `MAKS_REVISI` = 30 terakhir).
Semua aturan di `tabel_data.py`; view (`views_tabel.py`) hanya memanggilnya.

- **Kolom & baris dikenali lewat `kunci` acak yang stabil, bukan posisi.**
  Editor membuat kunci baru sendiri, lalu mengirim SELURUH isi; server
  (`terapkan()`) menghitung selisihnya. Menggeser kolom karena itu tidak
  menyentuh isi sel, dan menghapus kolom ikut membuang kuncinya dari JSON baris.
- **Simpan memakai kunci optimistis `versi`.** Dua orang menyunting bersamaan:
  yang kedua mendapat 409 dan isiannya tetap di layar — tidak ada yang
  tertimpa diam-diam. Simpan tanpa perubahan tidak menaikkan versi.
- **Riwayat adalah jalur pemulihan**, bukan sekadar log: tiap simpan menulis
  `RevisiTabel`, dan "Pulihkan versi ini" menyimpan isi lama sebagai versi BARU
  (riwayat tidak pernah ditulis ulang). Hapus tabel = soft delete, dipulihkan
  dari Admin → Dokumentasi → Tabel Data.
- **Penanda duplikat per kolom**, dihitung saat ditampilkan (tidak disimpan):
  *oranye* = nilai kembar di satu kolom (mis. ASDU), *merah* = KOMBINASI semua
  kolom bertanda merah kembar (mis. IP + Port). Pembedaan ini disengaja:
  spreadsheet lama menandai merah setiap IP kembar, padahal serial server Moxa
  memang memakai satu IP untuk port 4001–4008 — alarm palsu yang membuat
  bentrok sungguhan (IP + port sama) tenggelam. Duplikat dihitung atas seluruh
  tabel sebelum disaring pencarian.
- **Sel adalah satu baris teks** (`_teks()` merapatkan spasi/ganti baris) —
  `<input>` editor tidak bisa memuat ganti baris, jadi kalau server
  menyimpannya, setiap simpan berikutnya akan diam-diam mengubah sel itu.
- **Impor membaca spreadsheet apa adanya**: baris judul di atas dilewati
  (header = baris dengan teks terbanyak di 20 baris pertama, bisa ditimpa
  manual), baris ter-merge tepat di atas header jadi *kelompok* kolom, merge
  vertikal (mis. Area) diisi ke tiap baris, `150.0` jadi `150`. `.xls` lama
  ditolak dengan pesan simpan-ulang sebagai .xlsx. Ekspor Excel membawa warna
  duplikat dan bisa diimpor ulang tanpa kehilangan kelompok kolom.
- Akses: lihat = semua yang login; buat/ubah/pulihkan = `require_can_edit`;
  hapus = `require_can_soft_delete`. Tautan & form tulis hanya digambar untuk
  yang berhak, jadi halaman ini lolos tes role Management.

---

## Point to Point SCADA — Commissioning P2P (`p2p/`)

`/p2p-scada/`: satu **P2P** (`P2P-YYYYMM-XXXX`) = commissioning di satu gardu
induk (`lokasi` FK `devices.SiteLocation`, `nama_gi` = teks yang tercetak di
formulir, tanggal, dua pengawas + pelaksana). Di dalamnya **lembar**
(`LembarP2P`): satu formulir baku untuk satu bay — **TM** Telemetering (FR.01),
**TSS** Telesignal Single (FR.02), **TSD** Telesignal Double (FR.03), **RCD**
Telecontrol (FR.04), semuanya OPS.09. Isian point disimpan di
`LembarP2P.data` (JSON). Dijaga `p2p/tests.py`.

Formulirnya **dokumen baku** (permintaan pengguna: "samakan saja formatnya"),
jadi bentuk kolom tidak ditentukan kode view maupun template:

- **`p2p/formulir.py` satu-satunya definisi kolom tiap formulir** (`JENIS`):
  tingkat kolom (`titik` = sel yang di kertas digabung per point, `langkah` =
  per baris uji), tipe (`teks`/`oktet`/`label`/`centang`/`hasil`), huruf
  kolom Excel, kepala tabel web, preset baris uji (49/50/51 Hz, 25–110 %,
  `"0" OFF`/`"1" ON`, Close/Open/Invalid, Open-L/R Close-L/R, …), dan daftar
  point baku (TM 20, TSS 19, TSD 8, RCD 4). Halaman lihat, editor, validasi
  simpan, dan ekspor Excel semuanya membaca dari sana. Kolom baru = satu
  `Kolom(...)` di sana; tes menuntut kepala web dan huruf Excel tetap cocok.
- **Kepala Excel disalin dari templat asli di `p2p/aset/<jenis>.xlsx`**, bukan
  digambar ulang: logo PLN, judul, label Nama GI/Hari-Tanggal, kepala tabel,
  lebar kolom, pengaturan cetak. Templat itu adalah formulir FR asli yang
  dibersihkan — hanya kepala + satu baris contoh kosong (sumber gaya huruf sel
  data). Sheet contoh terisi (nama orang, data GI lain) sengaja dibuang. Yang
  ditulis `p2p/ekspor.py` hanya isian: sel digabung per point persis formulir
  kertas, centang/hasil dalam **Wingdings 2** (`P` = ✓, `O` = ✗ — sama dengan
  formulir yang sudah ada), catatan, dan blok tanda tangan. Mengganti templat =
  mengganti berkas di `p2p/aset/`, tapi `kepala_akhir`, `sel_gi`, dan
  `sel_tanggal` di `formulir.py` harus mengikuti posisinya.
- **Address = L + M·256 + H·65536** (`formulir.alamat()`), rumus yang sama
  dengan kolom F formulir; dihitung, tidak disimpan. L/M/H wajib 0–255.
- **Hasil TM per point** (OK/NOK digabung semua baris uji, seperti formulir
  FR.01), TSS/TSD/RCD **per baris uji**. Status point: NOK di satu baris = NOK;
  OK hanya kalau semua baris OK; selain itu "belum".
- **RCD: kolom STATUS yang isinya sama berurutan digabung** (Open dua baris,
  Close dua baris) — `Kolom.gabung_sama` + `formulir.rentang_sama()`, dipakai
  halaman lihat dan Excel. Di editor tiap baris tetap punya isiannya sendiri.

Editor (`lembar_ubah.html`) menggambar tabel dari JSON dan menyimpan seluruh
lembar lewat POST JSON — pola yang sama dengan Tabel Data:

- **Kunci optimistis `versi`**: dua orang mengisi lembar yang sama → yang kedua
  mendapat 409 dan isiannya tetap di layar. Simpan tanpa perubahan tidak
  menaikkan versi dan tidak menulis audit log.
- **"Simpan" tetap di halaman** (`tetap: true`, pesan ditampilkan editor);
  hanya "Simpan & Selesai" yang pindah ke halaman lihat dan memakai
  `messages`. Kalau `tetap` dilepas, pesan "tersimpan" menumpuk dan muncul di
  halaman berikutnya yang tidak ada hubungannya.
- **Tempel dari Excel** mengikuti urutan kolom formulir mulai dari sel yang
  ditempeli; baris tempelan = baris uji, dan kolom tingkat point hanya diisi di
  baris pertama point-nya — persis hasil salin dari formulir Excel yang selnya
  digabung. Blok yang seluruhnya kolom point (mis. daftar nama point) diisi per
  point.
- Server membuang field yang tidak dikenal spesifikasi dan merapatkan teks jadi
  satu baris; `kunci` point acak dan unik per lembar.

Akses: lihat & ekspor = semua yang login; buat P2P / tambah & isi lembar =
`require_can_edit`; hapus P2P/lembar = `require_can_soft_delete` (soft,
dipulihkan dari Admin → Point to Point SCADA; lembar milik P2P yang terhapus
ikut tertutup). Tautan & form tulis hanya digambar untuk yang berhak, jadi
halaman ini lolos tes role Management. Formulir Lead Measure TIDAK menjadi jenis
lembar P2P — bentuknya berbeda (blok 6 baris per bay, bukan point × langkah
uji), jadi ia menu sendiri: lihat "LM SCADA — Lead Measure".

**TTD digital hanya di kolom Pengawas UP2B Sistem Makassar** (= Pengawas 1,
`P2P.ttd_pengawas*`), ditandatangani Teknisi/superuser dan berlaku untuk semua
lembar P2P itu. Pengawas 2 dan Pelaksana tetap nama ketikan (TTD basah di
kertas). Nama penanda tangan menggantikan `pengawas1_nama` di layar, Excel, dan
PDF (`P2P.tanda_tangan()`); membatalkan TTD mengembalikan nama ketikan. Aturan
TTD, kunci isian, dan PDF-nya sama dengan LM SCADA — lihat "Tanda Tangan
Digital & PDF" di bawah.

---

## LM SCADA — Lead Measure (`lm_scada/`)

`/lm-scada/` memuat **dua formulir mandiri** dari satu draft baku,
`lm_scada/aset/lm.xlsx`. Tombol **LM Baru** membuka halaman pilih jenis
(`lm_baru`), lalu masing-masing punya form buat, nomor, gardu induk (`lokasi`
FK `devices.SiteLocation` + `nama_gi` = teks yang tercetak), TTD, kunci, Excel,
dan PDF sendiri. Halaman daftar punya dua tab (`?jenis=basic|korektif`).

| Formulir | Model / nomor | Bentuk |
|---|---|---|
| **LM BASIC** | `LeadMeasure`, `LM-YYYYMM-XXXX`; isian di `data` (JSON `{'bay': [...]}`) | pengecekan kesiapan bay satu GI (area, tegangan, mengetahui + 5 pelaksana): satu blok 6 baris per bay — Validitas TSD (6 sinyal × Panel/RCC), Akurasi TM (P/Q/V/I × Panel/RCC), Rekaman Kontrol PMT (Open/Close + catatan), keterangan |
| **Corrective LM** | `CorrectiveLM`, `CLM-YYYYMM-XXXX` | satu formulir per SINYAL: identitas sinyal, 27 item periksa bagian B–E (database RTU, wiring panel RTU, CRP & aux, master station), temuan & tindak lanjut |

Sampai Des 2026 Corrective LM menumpang pada satu LM (GI, area, dan TTD milik
LM; menghapus LM ikut menutupnya). Dipisah atas permintaan pengguna: saat
menambah LM, pengguna memilih LM BASIC **atau** Corrective LM. Yang tersisa dari
hubungan lamanya hanya rujukan opsional **`CorrectiveLM.lm`** ("Ditelusuri dari
LM BASIC", `SET_NULL`): catatan kaki LM BASIC menyuruh menelusuri setiap
"Tidak", jadi halaman LM BASIC mendaftar isian "Tidak" dengan tautan
**Telusuri** ke `korektif/baru/?lm=<hashid>&jenis=&bay=&sinyal=` — GI, area,
bay, sinyal, dan jenisnya terisi, pelaksana & mengetahui disalin dari LM-nya.
Sinyal yang sudah ditelusuri (bay + sinyal sama, tanpa beda huruf) menunjuk
Corrective LM-nya, bukan Telusuri lagi. Dijaga `lm_scada/tests.py`.

- **Rujukan itu tidak mengikat apa pun**: TTD LM BASIC tidak mengunci
  corrective-nya, menghapus LM BASIC tidak menghapusnya (halaman corrective
  menulis "LM BASIC asalnya sudah dihapus"), dan Excel/PDF LM BASIC tidak lagi
  membawa sheet/halaman corrective. Menelusuri temuan LM yang sudah
  ditandatangani justru alur normalnya, jadi Telusuri tetap tampil di LM
  terkunci (dijaga `can_edit`, bukan kunci LM).
- **Migrasi `0002`–`0004` memindahkan data lama tanpa mengubah artinya**:
  tambah kolom nullable → isi (`0003`, RunPython) → wajibkan. Dipecah karena
  PostgreSQL menolak `ALTER TABLE` setelah `UPDATE` di transaksi yang sama
  ("pending trigger events"). `0003` menyalin GI/area/tanggal dan **TTD** LM
  induknya (dulu TTD LM berlaku untuk corrective-nya, jadi tetap
  tertandatangani & terkunci), menandai terhapus corrective milik LM yang sudah
  terhapus (dulu memang tak terlihat), dan memberi nomor CLM per bulan dibuat.
  Dijaga `MigrasiKorektifMandiriTest`, yang menjalankan migrasinya mundur-maju
  di dalam transaksi tes (PostgreSQL saja).
- **`lm_scada/formulir.py` satu-satunya definisi isi formulir**: label TSD/TM/
  KONTROL, kunci sel (`tsd{i}_panel|rcc`, `tm{i}_…`, `kontrol_open|close`),
  item CORR LM beserta kolom **Berlaku** (TSD/TM/RC), kesimpulan, validasi.
  Halaman lihat, editor, dan ekspor membaca dari sana; tes mencocokkan label
  dan item-nya dengan templat Excel sel per sel.
- **Kesimpulan & capaian = rumus draft, dihitung ulang di Python**
  (`ringkas_lm`, `ringkas_korektif`) untuk layar, sedangkan Excel tetap
  membawa RUMUSNYA (A6/F6/I6, SUMPRODUCT CORR) supaya berkas yang diisi tangan
  sesudahnya tetap menghitung sendiri. Aturannya: ada "Tidak" →
  ADA KETIDAKSESUAIAN; ada sel kosong di bay bernama → DALAM PENGECEKAN; semua
  terisi → SIAP. Capaian CORR hanya menghitung item yang berlaku untuk jenis
  sinyalnya, dan N/A terhitung sudah diperiksa — sama dengan draft.
- **Ekspor menyalin templat, bukan menggambar ulang** (`lm_scada/ekspor.py`):
  kepala, blok bay berselang-seling, kaki, dropdown (Sesuai/Tidak/N/A,
  OK/NOK/N/A, area, tegangan, jenis, protokol), pewarnaan bersyarat, kolom
  bantu L/M (tersembunyi), dan pengaturan cetak. Formulir kertasnya 6 blok;
  bay lebih dari itu menambah blok, lalu rumus, sqref dropdown/pewarnaan, kaki
  tanda tangan, dan area cetak ikut digeser (`fitToHeight=0` + kepala tabel
  8:9 diulang per halaman). `copy_worksheet` openpyxl TIDAK menyalin dropdown
  maupun pewarnaan bersyarat — `_salin_aturan()` memasangnya ulang; jangan
  dihapus karena "templatnya sudah punya". Satu berkas per formulir:
  `tulis_excel(lm)` = sheet LM BASIC, `tulis_excel_korektif(k)` = sheet CORR LM
  (GI & area dari corrective itu sendiri).
- **Mengganti draft = mengganti `aset/lm.xlsx`**, tapi konstanta posisi di
  `ekspor.py` (`KEPALA`, `BLOK`, `KAKI`, `BARIS_PELAKSANA`, `BARIS_MENGETAHUI`)
  dan `formulir.BARIS_BAGIAN_AWAL` harus mengikuti. Templat itu draft asli yang
  dibersihkan dari isian contoh (nama orang, data GI lain) — dijaga tes.
- **Nama bay unik tanpa membedakan huruf besar/kecil**, di form buat LM maupun
  editor: nama bay adalah identitas yang dipakai Telusuri. Bay tanpa nama yang
  masih kosong dibuang diam-diam saat simpan; yang sudah berisi ditolak (tidak
  bisa dicetak).
- Editor LM BASIC (`isian.html`) dan CORR (`korektif_ubah.html`) menyimpan lewat
  POST JSON dengan kunci optimistis `versi` + `tetap`, sama persis dengan
  editor P2P/Tabel Data (409 saat bentrok, simpan tanpa perubahan tidak
  menaikkan versi maupun menulis audit log). GI/area Corrective LM diubah dari
  **Ubah Data** (`korektif/<hid>/data/ubah/`); sisanya dari editor. URL editor
  sengaja berakhiran `/ubah/` dan form buatnya `/baru/` supaya tertangkap
  `POLA_TAUTAN_UBAH` tes Management.

Akses sama dengan P2P: lihat & ekspor = semua yang login; buat/isi/Telusuri =
`require_can_edit`; hapus = `require_can_soft_delete` (soft, dipulihkan dari
Admin → Lead Measure SCADA / Corrective Lead Measure).

**TTD digital per formulir** — LM BASIC dan tiap Corrective LM ditandatangani
sendiri-sendiri, dengan aturan yang SAMA (basis abstrak `_Ttd` di `models.py`):
penanda tangan tiap kotak DIPILIH di formulir (`user_<slot>`) dan hanya orang itu
yang bisa menandatangani kotaknya — superuser pun tidak menandatangani kotak orang
lain. Kotak pelaksana lebih dulu (urutan bebas), lalu Mengetahui (Asisten Manager).
Subkelas cukup mendeklarasikan `SLOT_TTD` (slot, judul, label; `am` selalu
terakhir) + `ROLE_PILIHAN`; `izin_ttd()`, `tolak_ttd()`, `info_slot()`,
`status_ttd`, dan `menunggu_ttd()` generik, jadi view `_tandatangani`/
`_batalkan_ttd`, kartu `_kartu_ttd.html`, dan notifikasinya tidak bercabang per
formulir. **Tidak ada lagi kotak Engineer UP2B** di kedua formulir (Des 2026,
permintaan pengguna — draft kertasnya memang tidak punya).

| | LM BASIC | Corrective LM |
|---|---|---|
| Kotak (kaki kertas) | Mengetahui (kiri) + tabel PELAKSANA 1–5 (kanan), tiap baris ditandatangani pelaksananya | Pelaksana · Team Leader · Mengetahui |
| Pelaksana | `user_pelaksana1..5`, Teknisi; baris kosong dilewati | `user_pelaksana`, `user_team_leader`, Teknisi |
| Mengetahui | `user_am`: Asisten Manager **atau** Teknisi (permintaan pengguna) | sama |
| Siap TTD | ada bay + minimal satu pelaksana + Mengetahui dipilih | ada bay/sinyal + ketiganya dipilih |
| AM boleh TTD | setelah SEMUA pelaksana yang dipilih menandatangani | setelah Pelaksana & Team Leader |

- **Pemilih penanda tangan satu mixin** (`forms._PenandaTangan`, dipakai
  `LeadMeasureForm` & `KorektifForm`): pilihan dari `ROLE_PILIHAN`, satu orang
  tidak boleh mengisi dua kotak, pelaksana pertama bawaan = pembuat formulir (bila
  Teknisi). Dipilih di form buat / **Ubah Data**, bukan di editor — dan tidak bisa
  ditukar setelah ada TTD (Ubah Data ikut terkunci). Orang terpilih yang kemudian
  dinonaktifkan/ganti role tetap tercantum "(tidak aktif)", supaya menyimpan Ubah
  Data tidak diam-diam mengosongkannya. Telusuri dari LM BASIC ikut memilihkan
  Asisten Manager-nya di Corrective LM.
- **Nama ketikan lama tetap jadi cadangan** untuk formulir dari sebelum penanda
  tangan dipilih (`nama_slot()`: nama TTD → user terpilih → `nama_lama()`, yaitu
  `LeadMeasure.pelaksana`/`mengetahui` dan teks `CorrectiveLM.pelaksana`/
  `team_leader`/`mengetahui`), dan form Ubah Data menampilkannya sebagai "Nama
  lama" sampai orangnya dipilih. Migrasi `0005` (Corrective) dan `0006` (LM BASIC)
  membuang kolom `ttd_engineer*`; TTD AM yang sudah ada tetap.
- **Kartu TTD LM BASIC hanya memuat baris pelaksana yang dipilih** (+ Mengetahui,
  `slot_kartu()`), bukan lima baris "Belum dipilih"; kaki kertasnya tetap lima baris.
- **Notifikasi hanya ke orang yang dipilih** (`lm_ttd` ke pelaksana yang belum,
  `lm_ttd_am` ke Asisten Manager terpilih setelah semua pelaksana). **Nomor
  formulir wajib di judulnya** (`LM BASIC LM-… Menunggu TTD AM`):
  `notif_ke_user` tidak membuat notifikasi baru selama yang berjudul sama belum
  dibaca, jadi dengan judul generik formulir kedua yang menunggu tidak pernah
  dikabarkan.
- **Nama/tanggal di kaki: "( Nama / dd-mm-yyyy )" di tengah bawah ruang tanda
  tangan** (Mengetahui LM BASIC, ketiga kotak CORR) di layar, PDF, dan Excel;
  baris PELAKSANA LM BASIC menulis nama + tanggal di sel namanya dan gambar TTD di
  kolom sebelahnya. Tanggal hanya ada setelah ditandatangani digital; Excel tidak
  membawa gambar. Kaki CORR satu partial (`_clm_kaki.html`) untuk halaman lihat,
  PDF, dan editor; Excel CORR menulis `A50/C50/E50` (`ekspor.KAKI_KOREKTIF`),
  LM BASIC `J54..J58` dan `B57`.

---

## Lead Measure — Dashboard, LM Telekomunikasi & LM Prosis (`lead_measure/`)

Bagian sidebar **Lead Measure**: Dashboard LM · LM SCADA (formulir, lihat "LM
SCADA") · LM Telekomunikasi · LM Prosis. Grafik dan progress hanya ada di
**Dashboard LM** (`/lead-measure/`), sedangkan halaman tiap bidang
(`/lead-measure/telekomunikasi/`, `/lead-measure/prosis/`) hanya menampilkan
data rinciannya, satu tab per LM. Pemisahan ini permintaan pengguna (Des 2026).
Nama URL berawalan `lead_`, **bukan `lm_`**, karena sidebar menandai LM SCADA
aktif untuk setiap url_name berawalan `lm_`. Dijaga `lead_measure/tests.py`.

| LM | Singkat | Populasi | Sumber realisasi |
|----|---------|----------|------------------|
| Tel 1 | REC48 | rectifier 48 V di GI | pemeliharaan Preventive |
| Tel 2 | DCMON | GI yang punya rectifier 48 V, kecuali "Tidak ditargetkan" | isian manual `MonitoringBaterai` |
| Tel 3 | VOICE | Radio & VoIP di GI | pemeliharaan Preventive |
| Prosis 1 | SO DSMT | Rele Defense Scheme (**tanpa ADS**), UFLS, Master Trip — tidak dibatasi GI | pemeliharaan Preventive |
| Prosis 2 | SCAN KIT | — (tanpa populasi, target manual saja) | isian kegiatan `ScanKit` + TTD AM |
| Prosis 3 | SO DFR | DFR & PMU | pemeliharaan Preventive |

Singkatan dan cara hitungnya mengikuti Excel "Monitoring LM UIP3BSUL" yang
dipakai UIP3B, supaya angka FASOP bisa disandingkan dengan laporan itu.

**Pembagian modul:**

- `umum.py` memuat aturan bersama: populasi, realisasi pemeliharaan + form
  offline, `ringkas()`, kumulatif.
- `telekomunikasi.py` dan `prosis.py` hanya mendefinisikan LM (`LM`) dan
  populasinya.
- `progress.py` (`hitung()` / `hitung_bidang()`) merakit progress, target, dan
  rekap bulanan untuk dashboard maupun halaman data.
- View hanya menggambar. Ekspor atau API nanti wajib memanggil fungsi yang sama.
- Bidang baru (mis. LM SCADA versi progress) = modul baru dengan `KODE`/`NAMA`/
  `LM`/`baris_semua()`, lalu didaftarkan di `progress.BIDANG` dan `URL_BIDANG`.

### Realisasi = jumlah pekerjaan, cakupan terpisah

- **Realisasi menghitung PEKERJAAN, bukan perangkat unik**, sama seperti Excel
  monitoring LM. Satu perangkat yang dipelihara dua kali terhitung dua, dan
  % realisasi boleh lewat 100 %.
  - Bar kartu dan rata-rata per bidang dibatasi 100 per LM. Kalau tidak, satu
    LM yang 280 % menutupi LM lain yang tertinggal.
  - Jumlah perangkat yang sudah tersentuh minimal sekali disebut **cakupan**
    (unik / populasi). Ia ditampilkan terpisah di kartu, tabel per ULTG, dan
    tab data.
  - LM 2 (baterai) tetap dihitung per GI: satu GI terpasang = satu.
- **Target per LM per tahun diisi di halaman Atur Target**
  (`/lead-measure/target/ubah/`, `require_can_edit`, model
  `TargetLeadMeasure`, unik `kode` + `tahun`).
  - Kosong berarti target = jumlah populasi. Mengosongkan target menghapus
    barisnya.
  - Isian harus bilangan bulat ≥ 1; titik ribuan diterima, koma ditolak. Satu
    isian salah = tidak ada yang tersimpan.
  - Perubahan dicatat ke `auditlog` hanya bila ada yang berubah.
- **Target manual hanya berlaku tanpa saringan ULTG.** Targetnya angka seluruh
  UP2B; dipakai untuk satu ULTG, persennya tidak bermakna. Saat disaring,
  target kembali ke populasi ULTG itu.
- **Rekap per bulan & semester di dashboard** (bentuk kolom Excel monitoring):
  - target bulan = target/12, target semester = target/2;
  - sel hijau = bulan/semester itu mencapai targetnya;
  - bulan yang belum datang = "–";
  - kolom "Sblm" (pemasangan baterai sebelum tahun itu) hanya muncul kalau ada
    isinya.

### Form offline ikut terhitung, dengan status TTD

`umum.realisasi_pemeliharaan()` membaca pemeliharaan Preventive di tahun itu
dari dua query. Jumlah query tidak tumbuh mengikuti jumlah perangkat (dijaga
tes).

| Jalur | Dibaca dari | Status TTD AM |
|---|---|---|
| Pemeliharaan FASOP | `Maintenance.objects` | `status == 'Done'` = sudah TTD, `Open` = belum |
| Form offline **divalidasi** | `Maintenance` hasil validasi (`select_related('form_offline')`) | sudah (dibuat `Done`) |
| Form offline **menunggu** | `FormOffline` berstatus menunggu | belum — menunggu validasi AM |

- **Form yang sudah divalidasi TIDAK dibaca lagi dari `FormOffline`.** Validasi
  membuat baris `Maintenance` sendiri; kalau dua-duanya dibaca, satu pekerjaan
  terhitung dua kali (dijaga tes). Form yang ditolak tidak dihitung.
- Ini **sengaja berbeda dari aturan `FormOffline` di tempat lain** (Laporan
  Pemeliharaan, health index, jadwal tidak menghitung form yang menunggu).
  Lead Measure mengukur pekerjaan yang SUDAH dilaksanakan di lapangan, dan form
  offline yang belum divalidasi adalah pekerjaan yang sudah terlaksana.
  Karena itu statusnya ditandai "belum TTD", bukan disembunyikan.
- Tab data menggambar tiap pekerjaan sebagai lencana tanggal:
  - hijau = sudah TTD AM, kuning = belum;
  - ikon berkas = dari form offline;
  - lencana menaut ke `maintenance_view` bila sudah punya baris `Maintenance`.
  Berkas form yang masih menunggu sengaja tidak ditautkan: hanya pengunggah/AM
  yang boleh membukanya (`offline_form_berkas`).
- Kolom "Status TTD AM" + saringan **Belum TTD** menjawab "pekerjaan mana yang
  masih menunggu tanda tangan".

### Populasi

- **Syarat umum**: belum dihapus, `status_operasi='operasi'`,
  `status_aset='UP2B'` (`umum.aset_dihitung()`).
- **LM Telekomunikasi** hanya di Gardu Induk (`adalah_gi()`: kata pertama
  GI/GIS/GITET — PLTx, PB, UP2B, gudang tidak ikut).
  - Rectifier = `perangkat_catu_daya()` milik dashboard Catu Daya, jadi kedua
    halaman sepakat perangkat mana yang disebut rectifier.
  - `tegangan_output` kosong dianggap 48 V (sepertiga Catu Daya belum diisi
    spesifikasinya); yang diisi selain 48 tidak ikut.
- **LM Prosis tidak dibatasi GI**: rele defense scheme di pembangkit (mis. UFR
  island PLTU) termasuk.
- **ADS dikeluarkan dari SO DSMT** (`prosis.KECUALI_AWALAN`, dikenali dari kata
  pertama nama perangkat). Di Excel monitoring, ADS dicatat sebagai kolom
  tersendiri di luar jumlah SO DSMT. Kalau ADS kelak punya LM sendiri, cukup
  pindahkan awalannya ke populasi LM itu.
- **PMU belum punya jenis di Peralatan.** Begitu `DeviceType` bernama "PMU"
  dibuat, perangkatnya otomatis ikut LM Prosis 3 tanpa perubahan kode (nama
  jenis dicocokkan `iexact`).
- **SCAN KIT (Prosis 2) = isian kegiatan** (`models.ScanKit`, tab LM 2 di
  `/lead-measure/prosis/`), bentuk baris Excel monitoring: tanggal, lokasi
  (pembangkit di atas pilihan), jumlah unit, pelaksana, ketidaksesuaian,
  tindak lanjut.
  - Realisasi = jumlah **unit**, bukan kegiatan (`umum.ringkas_isian()`,
    `jenis_data='isian'`). Tanpa populasi, jadi target HANYA dari halaman
    Target; tanpa target persennya `None` dan tidak ikut rata-rata — bukan
    dihitung terhadap barisnya sendiri (selalu 100 %).
  - Isian langsung terhitung sebagai "belum TTD" sampai Asisten Manager
    (atau superuser, `devices.ttd.bisa_ttd(user, 'am')`) menandatanganinya;
    isian baru mengirim notifikasi `lead_ttd_am` ke AM. Selama sudah TTD,
    ubah/hapus ditolak di server; batal TTD hanya penanda tangan/superuser.
  - Tambah/ubah = `require_can_edit`, hapus = `require_can_soft_delete`
    (soft, dipulihkan dari Admin → Scan KIT). Query baru wajib
    `is_deleted=False` sendiri.
  - Jalur `tanpa_data` (baris `None`) di `progress.py` tetap ada untuk LM
    berikutnya yang belum punya sumber data.

### Lain-lain

- **Pemeliharaan dibaca lewat `Maintenance.objects`** (yang di-soft-delete sudah
  terbuang), dengan rentang `date__gte/__lt` tahun lokal, bukan `date__year`.
  1 Jan 00.30 WITA adalah 31 Des UTC.
- **Lokasi dicocokkan lewat `kunci_lokasi()`** (huruf besar, spasi
  dirapatkan). `Device.lokasi` teks bebas, sedangkan ULTG & `SiteLocation`
  memakai `SiteLocation.nama`. GI yang tidak ada di ULTG mana pun masuk
  "(Tanpa ULTG)".
- **LM Tel 2 tidak punya daftar GI sendiri**: GI target = GI yang punya
  rectifier 48 V di Peralatan; `MonitoringBaterai` (satu baris per
  `SiteLocation`) hanya mencatat statusnya.
  - GI tanpa baris = belum terpasang.
  - "Terpasang" wajib bertanggal, "Tidak ditargetkan" wajib beralasan.
  - Pemasangan sebelum tahun yang dilihat terhitung sejak Januari.
  - Kolom "DC-MON di Peralatan" hanya petunjuk, tidak ikut menghitung.
  - Ubah status = `require_can_edit` (`/telekomunikasi/baterai/<hid>/ubah/`,
    hashid `SiteLocation`), dicatat ke `auditlog` hanya bila berubah.
- **Tombol tulis (Atur Target, ubah status baterai) hanya digambar untuk yang
  boleh.** Karena itu Management melihat dashboard dan semua tab tanpa tautan
  ubah; tesnya membuka setiap tab dengan pemeriksaan tes role Management.

## Tanda Tangan Digital & PDF — LM SCADA dan P2P (`devices/ttd.py`, `fasop/pdf.py`)

**`devices/ttd.py`** memegang aturan siapa boleh menandatangani sebagai apa
(`ROLE_TTD`: `engineer` = Teknisi, `am` = Asisten Manager; superuser selalu
boleh, Management tidak pernah — dipakai P2P; LM SCADA memakai orang yang
dipilih per kotak, lihat "LM SCADA") dan slot TTD di model dokumen: empat field
berawalan sama `ttd_<slot>` (FK User), `_nama`, `_gambar`, `_at`, dibaca/diisi
lewat `slot()`, `isi_slot()`, `kosongkan_slot()`. Dijaga `devices/tests_ttd.py`.

- **Gambar TTD DISALIN ke dokumen saat menandatangani** (PNG ≤ 600×240 sebagai
  data URI di `ttd_<slot>_gambar`), bukan dirujuk ke `UserProfile.signature`.
  Dokumen yang sudah ditandatangani tidak boleh ikut berubah ketika pemiliknya
  mengganti/menghapus tanda tangan di Profil, dan halaman lihat maupun PDF tidak
  perlu membuka berkas media siapa pun. Hanya PNG/JPEG/MPO/WebP/GIF yang
  diterima (isi berkas, bukan nama); pengguna tanpa gambar di Profil ditolak
  dengan pesan yang menunjuk halaman Profil — tidak ada TTD tanpa gambar.
- **Selama ada TTD, dokumennya terkunci**: ubah data, editor isian (GET
  dialihkan, POST JSON `409` + `terkunci: true`), tambah/hapus lembar P2P, dan
  hapus dokumen semuanya ditolak di server, dan tombolnya tidak digambar.
  Kuncinya milik dokumen yang ditandatangani saja — di LM SCADA tiap formulir
  (LM BASIC, Corrective LM) punya TTD & kuncinya sendiri. Simpan dari editor
  mengunci baris dokumennya (`select_for_update`; lembar P2P mengunci P2P
  induknya) dulu, jadi TTD yang masuk bersamaan tidak bisa menyelip di tengah
  simpan.
  **Pemeriksaan kunci dilakukan sebelum validasi isian** — kalau sesudahnya,
  editor yang terbuka saat dokumen ditandatangani menerima pesan validasi yang
  menyesatkan, bukan "terkunci".
- **Membatalkan TTD membuka kuncinya**: penanda tangan sendiri atau superuser;
  di LM SCADA TTD pelaksana juga boleh dikembalikan Asisten Manager yang dipilih
  (untuk diperbaiki), dan tidak bisa ditarik selama AM sudah menandatangani. Semua TTD/batal dicatat ke `auditlog`.
  Viewer/Management: semua endpoint TTD menjawab 403 (dan `KunciTulisMiddleware`).

**`fasop/pdf.py`** → `respons_pdf(template, ctx, nama)`: WeasyPrint dari HTML.
Template PDF (`lm_scada/pdf/lm.html`, `p2p/pdf/p2p.html`) **meng-include
partial yang sama dengan halaman lihat** (`_lm_kepala/_lm_tabel/_lm_kaki`,
`_clm_kertas`, `_lembar_kertas`) dan hanya menambah CSS cetak, jadi PDF tidak
bisa berbeda isi dengan layar. Satu formulir = satu `<section class="halaman">`
(page break): PDF LM SCADA berisi satu formulir (LM BASIC atau satu Corrective
LM, A4 portrait), PDF P2P semua lembarnya (A4 landscape).

- **Dirender tanpa request dan tanpa URL**: gambar (TTD, logo PLN lewat
  `data_uri_static()`) dikirim sebagai data URI, karena WeasyPrint tidak
  memuat `/static/` dari server sendiri. Partial yang memakai `{% static %}`
  (kop P2P) menerima `logo_data` untuk PDF.
- **Tanpa WeasyPrint/GTK** (laptop Windows) dokumen yang sama dikirim sebagai
  HTML siap cetak dengan pita "Ctrl+P → Simpan sebagai PDF" (tersembunyi saat
  dicetak) — bukan 500. Itu juga cara memeriksa tampilan PDF secara lokal.
  Header `X-PDF-Cadangan` wajib `str` polos: `escape()` (SafeString) membuat
  wsgiref/runserver melempar 500 yang tidak tertangkap test client.
- **Aturan `@media (max-width: 767px)` layar ikut terbaca** (kertas A4 lebih
  sempit dari batas itu), jadi template PDF mengunci ulang tata letak kaki/kop
  dengan `!important`. WeasyPrint tidak mendukung `writing-mode` vertikal —
  kolom nama GI P2P di PDF dibuat horizontal; tanpa itu `rotate(180deg)`
  mencetaknya terbalik.
- **Kaki TTD di PDF LM SCADA ditata sebagai tabel, bukan grid/flex.** WeasyPrint 70
  salah menangani `grid-column: 1 / -1` (Keterangan, Mengetahui, dan PELAKSANA
  pernah bertumpuk di satu kolom sempit) dan tidak mencetak gambar TTD di dalam
  `.ttd-ruang` yang flex di sel tabel. Di browser keduanya terlihat benar, jadi
  periksa dengan WeasyPrint sungguhan (dijaga `test_kaki_pdf_tidak_bertumpuk`).
- Tes memalsukan modul `weasyprint` (`tests_ttd.WeasyPalsu`) dan memeriksa HTML
  yang dikirim ke sana; PDF sungguhan hanya bisa dicek di server Linux.

---

## Halaman Daftar — Satu Bentuk dengan Inventory Peralatan (`devices/_gaya_daftar.html`)

Semua halaman LM (LM SCADA, LM Telekomunikasi, LM Prosis, Dashboard LM) mengikuti
bentuk `devices/device_list.html` (permintaan pengguna, Des 2026): judul 20 px + jumlah
data, tombol utama `btn-primary`, kartu filter berlabel (Filter / Reset Filter), tabel
di `.table-card`, lencana pil, kolom **Aksi** (mata / pensil / tempat sampah).

- Halaman daftar baru meng-include `devices/_gaya_daftar.html` (kelas `dft-*`) dan
  `devices/_halaman_daftar.html` untuk nomor halaman (`?hal=`), bukan menulis gaya sendiri.
- Kolom Aksi LM SCADA: isi & hapus tidak digambar untuk formulir yang sudah ada TTD-nya
  atau untuk yang tidak berhak (dijaga `test_kolom_aksi_daftar`).
- Di halaman data Lead Measure, Cari dan Status menyaring baris di browser, tapi ikut di
  URL (`q`, `status`) supaya bertahan saat Tahun/ULTG diganti.
- "Kertas" formulir (`.lm-*`, `.clm-*`) sengaja TIDAK ikut gaya ini: bentuknya dokumen baku.

---

## Label QR — Pita 24 mm (`devices/_label_qr.html`)

Label QR Peralatan dan Fiber Optic memakai satu kerangka: QR 18 mm di kiri, teks di
kanan, ukuran TETAP 50 × 24 mm (permintaan pengguna, Des 2026: label panjang susah
dipasang). Dijaga `devices/tests_label_qr.py`.

- **Teks panjang mengecilkan huruf, tidak memanjangkan label.** Baris yang tetap tidak
  muat dipotong "…". Halaman baru cukup mengisi blok `jenis`/`nama`/`rinci`.
- **`@page` 24 × 50 mm tegak dan labelnya diputar 90°**, supaya arah kertas di driver
  Epson LW-1000P sama dengan label lama. `size: 24mm auto` (dulu dipakai) bukan CSS yang
  sah dan diabaikan browser.
- Isi dibatasi 18 mm di tengah pita; hitam putih saja karena printernya satu warna.

---

## Pengumuman Pemeliharaan — Pop-up Saat Login (`devices.PengumumanPemeliharaan`)

Baris tunggal (pk=1) di **Admin → Devices → Pengumuman Pemeliharaan**: sakelar
on/off, judul, pesan, tingkat (warna), dan jadwal opsional. Selama menyala,
pop-up-nya muncul **sekali per sesi login** di seluruh FASOP — dipakai mis.
mengabarkan rencana restart server sebelum servernya benar-benar dimatikan.

**Bukan pengganti `opsis.ModePemeliharaan`, dan keduanya tidak boleh
disatukan.** ModePemeliharaan MENUTUP `/opsis/*` yang sedang tidak bisa dipakai
(HTTP 503); pengumuman ini MEMBERI TAHU tentang sesuatu yang belum terjadi
sementara aplikasinya masih jalan normal. Menggabungkannya berarti tidak ada
lagi cara mengumumkan pemeliharaan tanpa sekaligus menutup layanan.

Jalurnya: `PengumumanPemeliharaan.untuk(request)` →
`devices.context_processors.pengumuman_pemeliharaan` →
`devices/templates/devices/_pengumuman_modal.html` → `POST /pengumuman/tutup/`
menandai sesi.

Yang perlu diketahui saat mengubahnya:

- **Partial-nya di-include EMPAT template dasar** (`devices/base.html`,
  `opsis/opsis_base.html`, `device_mon/base.html`,
  `up2bmakassar/base.html`) — halaman pertama seseorang setelah login belum
  tentu dashboard utama. Karena itu berkasnya berdiri sendiri: gaya dan
  perilakunya tidak bergantung pada Bootstrap JS atau helper yang kebetulan
  hanya ada di satu base. Base yang lupa di-include tidak memunculkan error apa
  pun, pengumumannya cuma tidak pernah sampai — dijaga tes.
- **`PREFIX_UMUM` di `devices/middleware.py` menyatukan path yang harus terbuka
  untuk SEMUA role**, dan `/pengumuman/` ada di dalamnya. Kelima middleware
  pembatas role (Operator, Opsis, UP2D, Dispatcher, Vendor) memantulkan path di
  luar daftarnya; kalau POST penutup ikut dipantulkan, pop-up tidak akan pernah
  bisa ditutup dan muncul lagi di tiap halaman — dan karena `fetch()` mengikuti
  redirect, JS-nya menyangka penutupan itu berhasil. Tambahkan path lintas-role
  baru ke `PREFIX_UMUM`, jangan ke lima daftar terpisah.
- **Menyimpan barisnya membuat pengumuman muncul lagi ke semua orang**,
  termasuk yang sudah menutup versi sebelumnya di sesi yang sama. `versi` =
  `diubah_pada` dalam **mikrodetik** (bukan detik: dua penyimpanan di detik yang
  sama akan menghasilkan versi kembar, dan perubahan kedua tidak pernah
  terlihat). Jadwal yang digeser tapi tidak terbaca ulang sama buruknya dengan
  tidak diumumkan.
- **Versi penutup diambil dari server, bukan dari body permintaan.** Kalau klien
  yang menentukan, satu POST dengan versi karangan bisa membungkam pengumuman
  yang belum dilihat siapa pun.
- **Pop-up ditutup di layar lebih dulu, tanpa menunggu balasan server.** Kalau
  penandaannya gagal ia hanya muncul lagi di halaman berikutnya, sedangkan
  tombol yang tidak bereaksi akan ditekan berkali-kali.
- **`berhenti_otomatis` + `selesai` mematikannya sendiri** setelah jadwal lewat.
  Pengumuman basi ("server restart 3 hari lalu") mengajari orang mengabaikan
  pop-up berikutnya. Kosongkan `selesai` bila harus tampil sampai dimatikan
  manual.
- `status()` men-cache barisnya `TTL_CACHE` (10) detik per proses dan `save()`
  menyegarkan cache di worker yang menyimpan — pola yang sama dengan
  `ModePemeliharaan`. Ini dibaca tiap render halaman; jangan diganti jadi query
  per request.
- **Kegagalan tidak pernah menjatuhkan halaman.** Tabel belum ada (sebelum
  `migrate`) atau DB bermasalah menghasilkan "tidak ada pengumuman", bukan
  exception di halaman yang sedang dibuka orang.
- Halaman login dan halaman wajib-ganti-password berdiri sendiri (tidak
  meng-extend base mana pun), jadi pop-up tidak pernah menutupi formulirnya.
- **Pengunjung yang belum login melihatnya sebagai banner di landing page**
  (`/`), bukan pop-up — lihat "Landing Page".

---

## Early Warning WhatsApp (WAHA)

One self-hosted **WAHA** gateway (`devlikeapro/waha`) serves **three** alert
sources. All of them go through `device_mon.notifications.kirim_wa()` — the only
place that speaks HTTP to WAHA. If the gateway is ever replaced, adjust
`_build_url` / `_build_headers` / `_build_payload` (plus `sesi_wa()`) there;
don't add a second client per app. That single choke point is why swapping
OpenWA → WAHA touched one module and no app code.

API shape: `POST {WA_API_BASE}/api/sendText`, header `X-Api-Key`, body
`{session, chatId, text}`. Full migration walkthrough (Docker compose, server
move, chatId re-collection): `deploy/WAHA_MIGRASI.md`.

**An empty `WA_SESSION_ID` is a valid configuration, not an unfinished one.**
WAHA names its first session `default` and puts the session in the request
*body*; OpenWA required it in the URL *path*, so the old guard refused to send
when it was blank. Keeping that guard after the swap would silently mute every
blast on a correctly configured single-session install — the failure leaves no
trace until a real incident goes unreported. `sesi_wa()` owns this fallback and
`GatewayWahaTest` guards it.

| Source | Trigger | Who gets sent | Destination |
|---|---|---|---|
| RTU (`alert_rtu`) | `collect_rtu` on UP/DOWN transition | RTU with `wa_alert=True` (default **True** — legacy behaviour) | `WA_CHAT_IDS` |
| `inspection` | Operator inspection alarm | always | `WA_CHAT_IDS_INSPECTION` |
| Zabbix (`alert_zabbix`) | `sync_zabbix` (pull) **and** the webhook (push) | host with `wa_alert=True` (default **False**) and severity ≥ `wa_min_severity` | host's `wa_chat_ids` → `WA_CHAT_IDS_ZABBIX` → `WA_CHAT_IDS` |

The differing defaults are deliberate: the RTU list is curated by hand, whereas
`ZabbixHost` rows are created **automatically** by `sync_zabbix` whenever a new
host appears in Zabbix. If the default were on, adding one host in Zabbix would
immediately flood the WhatsApp group with nobody having decided that. So new
hosts stay silent until ticked in Admin (`/secure-panel/` → Device Mon → Host
Zabbix), per host or via the bulk action "Aktifkan blast WhatsApp".

Rules that are easy to miss when adding a new alert:

- **There are two Zabbix transition points** (`sync_zabbix` and
  `views.zbx_webhook_receiver`), and both call the same `notif_zabbix_transisi()`.
  Add new notification channels inside that function, not in the two callers —
  otherwise the alert lives on the pull path and stays silent on the push path
  (or vice versa).
- **A "recovered" message is only sent if its PROBLEM message actually went out**
  (`_zbx_problem_terkirim()`). Without that the group receives "back to OK" for
  an incident they never heard about — which happens every time the problem was
  below the severity threshold or the gateway was down.
- **Skips are logged too.** `ZabbixAlertLog` / `RTUAlertLog` get a row even for
  deliberately skipped alerts, with the reason in `keterangan`. That is what
  answers "why didn't the notification arrive?" from Admin without reading
  server logs.
- `kirim_wa()` **never raises** — cron and webhook must keep working even when
  the WA gateway is dead. Preserve that property in any new helper.

Test the configuration without waiting for a real incident:

```bash
python manage.py test_wa --hanya-status       # session check only, sends nothing
python manage.py test_wa --target rtu         # WA_CHAT_IDS
python manage.py test_wa --target inspection  # WA_CHAT_IDS_INSPECTION
python manage.py test_wa --target zabbix      # WA_CHAT_IDS_ZABBIX
```

Hosts using their own `wa_chat_ids` are not covered by that command — test them
with the **"Kirim pesan uji WA ke tujuan host terpilih"** action in
Admin > Host Zabbix.

`python manage.py test_wa --hanya-status` checks the WAHA session without
sending anything, and distinguishes the failures that all look like one HTTP
error otherwise: gateway unreachable, wrong API key, session missing, session
not scanned (`SCAN_QR_CODE`), `STOPPED`/`FAILED`, or `WORKING`. Reach for it
before reading server logs.

The WAHA gateway itself (Docker) lives outside this repo:
`https://github.com/devlikeapro/waha`. Two things bite in practice: the
`./.sessions:/app/.sessions` volume is **mandatory** (without it the WhatsApp
session is lost on every container restart and the QR must be rescanned), and
an unset `WAHA_API_KEY` makes WAHA generate a **random** key at startup and
print it to the log — so the key silently changes on each restart and FASOP's
blasts stop with nothing having been edited.

The `HTTP 4xx/5xx` rows in `ZabbixAlertLog` mean WAHA answered but refused. The
alert-log tables are still the first place to look for "why didn't the
notification arrive?" — the gateway swap changed none of that.

---

## API Eksternal — Kunci Baca per Konsumen (`devices.KunciApi`)

FASOP punya **dua** jenis kunci API, dan menyamakannya adalah kesalahan yang
mahal:

| | `settings.API_KEY` (`.env`) | `devices.KunciApi` (baris DB) |
|---|---|---|
| Decorator | `api.auth.require_api_key` | `api.auth.require_kunci_baca` |
| Untuk | integrasi internal (n8n) | konsumen luar (UP2D dsb.) |
| Bisa menulis | **ya** — upsert `Device`, HOP, prakiraan beban | tidak, baca saja |
| Jumlah | satu untuk semua | satu baris per konsumen |
| Mencabut | ubah `.env` + redeploy, semua integrasi ikut mati | hilangkan centang `aktif` di admin |

Karena itu `require_kunci_baca` **sengaja menolak `settings.API_KEY`** (dijaga
tes). Kalau kunci global ikut diterima di endpoint baca, cepat atau lambat kunci
itulah yang dibagikan ke pihak luar "karena bisa" — dan bersamanya ikut
terbagikan akses tulis ke inventaris aset.

Kuncinya diterbitkan dari **Admin → Devices → Kunci API** (kosongkan kolom Kunci
untuk membuat yang acak), lalu **dicentangkan data apa saja yang boleh
dibacanya** — kunci baru tidak bisa membaca apa pun sampai itu dilakukan. Daftar admin hanya menampilkan kunci tersamar
(`abcd…wxyz`) plus kapan & dari IP mana terakhir dipakai — itu yang menjawab
"kenapa data saya berhenti masuk" tanpa membuka log server. Panduan untuk
konsumennya (termasuk contoh Google Apps Script): `docs/API_EKSTERNAL.md`.

Model-nya hidup di app `devices`, bukan `api`, karena `api` sengaja tidak punya
model (tidak terdaftar di `INSTALLED_APPS`).

### Dua sakelar: data apa yang keluar, dan untuk siapa

Izin akses eksternal punya **dua dimensi yang sengaja terpisah**, keduanya di
site admin:

| Pertanyaan | Tempatnya | Efek |
|---|---|---|
| Data ini boleh keluar dari FASOP? | `devices.DatasetApi.aktif` (**Admin → Devices → Data API Eksternal**) | menutupnya menghentikan **semua** konsumen sekaligus |
| Siapa yang boleh membacanya? | `devices.KunciApi.dataset` (M2M, di halaman Kunci API) | per konsumen |

Sebuah permintaan lolos hanya bila **keduanya** terpenuhi. Menyatukannya jadi
satu sakelar akan menghilangkan satu-satunya cara menutup data yang angkanya
sedang diragukan tanpa lebih dulu mengingat-ingat kunci siapa saja yang sudah
diberi izin — dan tanpa harus menyusun ulang izin itu satu per satu setelahnya.

Daftar jenis datanya **deklaratif di `api/registry.py`**, bukan diketik admin,
karena yang benar-benar menyajikan angkanya adalah sebuah view: kode yang
diketik bebas akan melahirkan izin yang kelihatan tercentang di layar padahal
tidak menjaga apa pun. Kodenya dipasangkan ke view lewat dekorator
(`@require_kunci_baca('frekuensi')`), dan `DatasetApi.sinkron()` — dipanggil
dari `changelist_view` halaman adminnya — yang membuat barisnya.

Yang perlu diketahui saat mengubahnya:

- **Data baru lahir TERTUTUP, dan kunci baru lahir tanpa izin apa pun.**
  Menambahkan satu entri di registry tidak boleh diam-diam mengirimkan data
  baru ke konsumen yang sudah ada — alasan yang sama dengan `ZabbixHost.wa_alert`
  yang bawaannya mati. Satu-satunya pengecualian adalah migrasi
  `0070_datasetapi_kunciapi_dataset`, yang membuka keempat data dan
  memberikannya ke kunci yang sudah ada karena `beban_ktt` memang sudah dipakai
  konsumen luar sebelum penjaga ini ada (pola yang sama dengan baris
  `ZabbixInstance` 'telkom' yang lahir dengan kredensial kosong).
- **Ketiga penolakan dibedakan pesannya**: kunci tidak dikenal, data ditutup,
  dan izin kurang. Ketiganya `403` tapi menuntut tindakan berbeda, dan yang
  menerimanya tidak bisa melihat admin FASOP — menyamakannya berarti setiap
  keluhan harus dijawab dengan membuka log server (dijaga tes).
- **Penolakan tidak mencatat `terakhir_dipakai`.** Kalau ikut tercatat, di admin
  ia terbaca seolah integrasinya berjalan normal.
- **`@require_kunci_baca` tanpa kode data melempar `TypeError` saat modul
  dimuat**, bukan diam-diam melayani semua orang — bentuk lama dekorator ini
  memang tanpa argumen, jadi kesalahan itu realistis.
- Kode dataset yang salah ketik di dekorator menghasilkan endpoint yang
  **selalu** `403` (kode tak dikenal diperlakukan sebagai ditutup) — gejala yang
  terbaca seperti izin admin yang kurang, bukan seperti bug. Karena itu ada tes
  yang membuka tiap endpoint di registry dengan kunci ber-izin penuh dan
  menuntut bukan-403.

### Endpoint yang dibuka

| Endpoint | Kode data | Sumber angka |
|---|---|---|
| `GET /api/v1/opsis/beban-ktt/` | `beban_ktt` | `opsis.ktt.baca_beban_ktt()` |
| `GET /api/v1/opsis/beban-pembangkit/` | `beban_pembangkit` | `opsis.beban_kit.baca_live()` (MSSQL) |
| `GET /api/v1/opsis/beban-pembangkit/riwayat/` | `beban_pembangkit` | `opsis.beban_kit.riwayat()` (`SnapLive`) |
| `GET /api/v1/opsis/beban-trafo/` | `beban_trafo` | `opsis.trafo.baca_live()` (MSSQL) |
| `GET /api/v1/opsis/beban-trafo/riwayat/` | `beban_trafo` | `opsis.trafo.riwayat()` (`SnapTrafo`) |
| `GET /api/v1/opsis/frekuensi/` | `frekuensi` | `opsis.freq_history.ambil_range_detail()` |
| `GET /api/v1/logsheet/pembebanan/` | `logsheet` | `logsheet.LogsheetNilai` |
| `GET /api/v1/fasop/status-monitor/` | `status_monitor` | `device_mon.RTU` + `ZabbixHost` (`state_class()` yang sama dengan dashboard) |
| `GET /api/v1/fasop/pemeliharaan/` | `pemeliharaan` | `Maintenance.objects` + `JadwalKunjungan.get_progress()` |
| `GET /api/v1/fasop/peralatan/` | `peralatan` | `devices.Device` + `calculate_hi(save_snapshot=False)` |
| `GET /api/v1/fasop/aset/` (+ `<hid>/`) | `aset` | `devices.Device` + `SiteLocation`/`ULTG` + `calculate_hi`; detail + `DeviceComponent`/`DeviceEvent` |
| `GET /api/v1/fasop/lokasi/` | `lokasi` | `devices.SiteLocation` + `Branch` + `ULTG` |
| `GET /api/v1/fasop/pemeliharaan/riwayat/` (+ `<hid>/`) | `riwayat_pemeliharaan` | `Maintenance.objects` + semua tabel detail `Maintenance*` |

Tiga endpoint `fasop/*` lahir untuk **bot WhatsApp** (`deploy/WA_BOT_OLLAMA.md`):
n8n menariknya, meringkasnya jadi teks, lalu LLM lokal menjawab hanya dari teks
itu. Karena itu balasannya sudah berisi angka jadi (jumlah, durasi, progres) —
model 7B tidak bisa diandalkan untuk berhitung, dan angka karangannya terbaca
sama meyakinkannya dengan angka asli. `peralatan` sengaja **tidak** mengirim
IP, serial number, maupun spesifikasi: tujuannya chat WhatsApp, dan yang sudah
terkirim ke sana tidak bisa ditarik kembali (dijaga tes).

Empat endpoint `fasop/aset/`, `fasop/lokasi/`, `fasop/pemeliharaan/riwayat/`
(+ detailnya) lahir untuk **Fasop Induk** (dashboard UIP3B) yang MENYALIN
seluruh isinya ke PostgreSQL-nya sendiri — bentuknya kebalikan dari endpoint bot:
tiap baris punya `id` hashid, semua daftar berhalaman urut pk
(`halaman`/`per_halaman`, maks 200, lebih dari itu ditolak), dan isinya lengkap
(termasuk IP & serial number). Serialisasinya di `api/inventaris.py`. Yang perlu
diketahui:

- **Kode datanya sengaja baru, bukan perluasan `peralatan`/`pemeliharaan`** —
  kunci bot WhatsApp yang memegang izin lama tidak boleh ikut mendapat
  inventaris lengkap hanya karena endpoint-nya bertambah (dijaga tes).
- **Hasil pengukuran dibaca GENERIK** dari setiap model `Maintenance*` yang
  ber-OneToOne ke `Maintenance` (`inventaris.tabel_detail()`), lengkap dengan
  skema kolom (`verbose_name`, tipe, `choices`). Tabel hasil baru otomatis
  ikut — jangan diganti pemetaan tangan per jenis seperti `maintenance_detail`
  di views, karena tabel berikutnya akan diam-diam tidak pernah terkirim.
  `FormOffline` tersaring oleh prefix namanya.
- **Salinannya penuh, bukan "berubah sejak"**: `Device`/`Maintenance` tidak
  punya kolom diubah-pada, dan isian tabel hasil disimpan terpisah dari baris
  `Maintenance` sehingga kolom seperti itu pun tidak akan bergerak saat yang
  disunting hanya angka ukurnya. Penghapusan sampai ke salinan lewat "baris yang
  tidak muncul lagi" — karena itu pemeliharaan milik Device yang di-soft-delete
  ikut dibuang (`device__is_deleted=False`), supaya tiap pemeliharaan selalu
  menunjuk aset yang ada di `fasop/aset/`.
- **Rute literal `fasop/pemeliharaan/riwayat/` WAJIB sebelum `<hid:hid>/`** —
  regex hashid `[a-zA-Z0-9]+` juga cocok dengan kata "riwayat".
- Health Index di daftar aset ~17 query per peralatan (`calculate_hi`); `hi=0`
  melewatinya. `public_token`, `wiring_json`, dan `komponen_relokasi_ids` tidak
  pernah dikirim (`inventaris.KOLOM_TIDAK_DIKIRIM`).

Yang perlu diketahui saat menambah endpoint baca berikutnya:

- **Angkanya wajib lewat modul bersama, bukan disalin.** Peta nama konsumen KTT
  dan pemisahan baris `IND_TOTAL` dulu tinggal di `opsis/views.py`; sekarang
  rumahnya `opsis/ktt.py` dan dipakai halaman FASOP maupun API luar. Kalau
  disalin, layar ruang kontrol dan spreadsheet pihak luar bisa menyebut konsumen
  yang sama dengan nama berbeda, dan tidak ada yang tahu mana yang benar
  (dijaga tes). Alasan yang sama melahirkan `opsis/beban_kit.py`: daftar
  pembangkit aktif (dulu `opsis.views._pembangkit_aktif`, lengkap dengan
  `select_related('sumber')` + `prefetch_related('tag_unit')` yang menjaganya
  tetap satu query) sekarang tinggal di sana, dan `opsis/views.py` hanya
  menunjuknya lewat alias supaya ~20 call site-nya tidak perlu diubah.
  `opsis/trafo.py` lahir dari alasan yang sama, dan menutup dua cacat sekaligus:
  cron `collect_trafo` dulu mengimpor `_trafo_aktif_saja` **dari `opsis.views`**
  (satu command menarik seluruh modul views hanya untuk sebuah fungsi filter),
  dan payload chart distribusi vs IBT hidup sebagai dua fungsi yang isinya sama
  persis kecuali awalan BAY-nya. Sekarang keduanya satu fungsi ber-parameter
  `jenis`.
- **Frekuensi WAJIB lewat `opsis/freq_history.py`**, jangan
  `mssql.get_freq_range()` langsung — kalau tidak, API luar akan kehilangan
  penggabungan tiga sumber yang justru menutupi mode kegagalan paling mahal
  (job penulis `SYS_FREQ_HIS` berhenti ±42 jam tanpa ketahuan). `sumber_rincian`
  ikut dikirim supaya konsumen tahu bagian mana yang ditambal, bukan cuma
  menerima garis yang terlihat mulus.
- **Cache-nya dipakai bersama** (`opsis/cache.py`, kunci `beban_ktt` /
  `beban_kit_live` / `beban_trafo_distribusi` / `beban_trafo_ibt`, TTL 2 detik). Penarik dari luar karena itu tidak menambah
  satu pun query ke MSSQL selama halamannya juga sedang terbuka.
  `opsis/cache.py` adalah `_hz_cached` lama yang dipindah keluar dari views
  supaya modul non-view bisa memakainya.
- **Historian mati membalas `503`, BUKAN nol.** Bagi konsumen luar angka nol
  tidak bisa dibedakan dari "semuanya padam", dan sekali tercatat di spreadsheet
  mereka, angka palsu itu tidak akan pernah diperbaiki. Aturan yang sama dengan
  MVA/H kosong di kartu Inersia: tidak tahu ≠ nol. **Pengecualiannya endpoint
  RENTANG** (frekuensi, riwayat beban): di sana kosong dibalas `200` dengan
  deret kosong, karena "tidak ada data pada jam itu" adalah jawaban yang sah —
  berbeda dari endpoint terkini yang kekosongannya selalu berarti rusak.
- **Beban trafo: nilai per trafo bertanda, totalnya magnitudo.** `p` minus
  bermakna — arah aliran daya lewat IBT dua arah — jadi nilai per trafo dikirim
  apa adanya. `total_mw`/`site_totals` sebaliknya menjumlahkan `abs(p)`,
  menyamai kartu total di layar: dijumlahkan bertanda, dua trafo berlawanan arah
  saling meniadakan dan GI yang sibuk terlihat nyaris kosong (dijaga tes).
  `SnapTrafo` hanya menyimpan P, jadi Q/V/I cuma ada di endpoint terkini.
- **`?jenis=` yang tidak dikenal DITOLAK, bukan jatuh ke bawaan.** Distribusi
  dan IBT dibedakan hanya oleh awalan BAY dan dilayani endpoint yang sama;
  konsumen yang salah ketik `?jenis=IBT2` akan menerima angka distribusi dan
  menyalinnya sebagai angka IBT tanpa pernah tahu.
- **Riwayat memakai `waktu__gte`/`waktu__lt`, bukan lookup `__date`.** `__date`
  membungkus kolom dalam cast sehingga indeks `(pembangkit, -waktu)` tidak
  terpakai — alasan yang sama dengan ekspor beban pembangkit (18,9 → 5,6 detik).
  Konsekuensinya batas atas eksklusif; ada tesnya supaya tidak diam-diam berubah
  jadi inklusif saat filternya disentuh.
- **Tiap endpoint rentang punya batas lebar** (`MAKS_JAM_FREKUENSI` 6 jam,
  `beban_kit.MAKS_HARI_RIWAYAT` dan `trafo.MAKS_HARI_RIWAYAT` 3 hari). Satu permintaan tidak boleh menahan satu
  worker gunicorn sampai timeout — alasan yang sama dengan
  `EXPORT_KIT_MAKS_HARI`.
- **Endpoint luar tidak mengirim rincian internal.** Logsheet luar sengaja tidak
  memuat sheet/baris/kolom template Excel maupun pemetaan MSSQL-nya (bandingkan
  `/api/v1/logsheet/`, feed n8n, yang justru berisi persis itu): posisi sel bisa
  berubah kapan saja tanpa mengubah arti datanya, dan nama tabel historian
  adalah rincian infrastruktur SCADA. Sekali terkirim, keduanya jadi kontrak tak
  sengaja (dijaga tes). Sebaliknya penanda `data_tidak_sesuai` dari operator
  OPSIS justru IKUT keluar sebagai `diragukan` — kalau ruang kontrol sendiri
  meragukan angkanya, yang menyalinnya ke laporan berhak tahu.
- **`catat_pemakaian()` direm `JEDA_CATAT_DETIK`** (60 detik). Tanpa itu satu
  penarik yang memoll tiap 5 detik menulis ~17 ribu `UPDATE` sehari hanya untuk
  informasi yang dibaca manusia sekali-sekali.
- Pembatasan laju sebaiknya di Cloudflare (WAF rate limiting per path), bukan di
  Django — di sana ia berlaku sebelum request menyentuh gunicorn sama sekali.
- Tesnya di **`api/tests.py`** — ditemukan test runner lewat discovery direktori,
  walau `api` bukan app Django. Tes beban KTT yang lebih lama tetap di
  `opsis/tests.py` (`ApiEksternalBebanKttTest`) karena yang dijaganya adalah
  janji bahwa nama konsumennya sama dengan halaman OPSIS.

---

## Cloudflare Tunnel — Error 1033 (`deploy/CLOUDFLARE_TUNNEL.md`)

Semua akses FASOP dari internet lewat satu tunnel `cloudflared`. **1033 =
tunnel tidak punya satu pun koneksi hidup** (keempat koneksi HA putus
bersamaan), bukan masalah Django/nginx. "Degraded" di dashboard (sebagian koneksi
putus) sudah terasa pengunjung: permintaan yang sedang lewat koneksi yang putus
gagal sebagai Bad Gateway. 502 juga bisa datang dari nginx/gunicorn; cara
membedakannya ada di tabel gejala dokumen.

**Sejak 16 Des 2026 tunnel memakai QUIC, dan itulah yang menghentikan
putus-sambungnya.** Tiga hal yang menjaganya:

- **Penyebab akarnya NAT provider di atas `wan2`, bukan server maupun
  cloudflared.** `wan2` beralamat privat, jadi masih ada NAT lain di atasnya. Saat link tersendat, pemetaan port NAT itu hilang, dan edge
  Cloudflare me-reset setiap koneksi TCP yang datang dari port yang tidak
  dikenalnya. tcpdump 16 Des 16:00:12–16 menangkap RST dari edge ke keempat
  koneksi HTTP/2 dalam 4 detik, sementara IP publiknya tetap sama.
  Tunnel n8n di mesin lain putus di detik yang sama. Terukur ~40 putus/jam
  (14 Des). Restart, upgrade ke 2026.12.0, dan mengeluarkan Starlink dari
  SD-WAN tidak menolong. Perbaikan bersihnya IP publik statis tanpa CGNAT,
  tapi itu berarti mengubah kontrak dengan provider `wan2`.
- **QUIC tahan terhadapnya**, karena koneksi dikenali lewat connection ID,
  bukan alamat dan port. Saat RST 16:00:12, koneksi QUIC tunnel Grafana di VLAN
  yang sama tidak putus. `deploy/cloudflared-fasop.conf` memasang
  `TUNNEL_TRANSPORT_PROTOCOL=auto`: QUIC dulu, HTTP/2 hanya kalau QUIC gagal.
- **QUIC hanya tersambung karena ada FortiGate policy 48** "dmz to cloudflare
  tunnel" (vlan-dmz-30 → 198.41.192.0/24 + 198.41.200.0/24, TCP/UDP 7844,
  tanpa UTM), yang letaknya di atas policy 7 "from vlan to internet".
  - UTM policy 7 (certificate-inspection, AV, IPS, Application Control)
    menolak setiap jabat tangan QUIC dengan `CRYPTO_ERROR 0x178 ... tls: no
    application protocol`.
  - Penolakan itu dulu dibaca sebagai "QUIC diganggu jaringan kantor", dan
    karena itu tunnel sempat dikunci ke HTTP/2 (14–16 Des).
  - Kalau policy 48 hilang atau turun di bawah policy 7, `auto` diam-diam
    jatuh kembali ke HTTP/2 dan putus-sambung kembali. `cek_tunnel.sh`
    melaporkan protokol tiap sambungan dan menandai keadaan ini.

Selain itu:

- **Yang mengubah putus jadi 1033 adalah jeda sambung ulang cloudflared
  sendiri**: dua lapis backoff acak, plafon supervisor 10 s × 2^`retries` =
  320 detik pada bawaan `--retries 5`, dan hitungannya baru kembali ke awal
  setelah semua koneksi stabil. Log 15 Des: koneksi putus BERGANTIAN dan setiap
  percobaan sambung ulang langsung berhasil, tapi jedanya naik dari 3–5 ke
  35–60 detik, sehingga yang putus menumpuk sampai keempatnya kosong (15 detik,
  lalu terulang 3 menit kemudian). `deploy/cloudflared-fasop.conf` (drop-in
  systemd, dipasang `sudo bash deploy/setup_cloudflared.sh --restart`)
  menurunkannya ke `TUNNEL_RETRIES=1` (acak 0–20 detik, tidak naik lagi), dan
  mengunci `TUNNEL_EDGE_IP_VERSION=4` karena bawaannya berubah ke `auto` sejak
  2026.5.0 sementara aturan SD-WAN hanya mencakup IPv4.
  Koneksi tetap dicoba tanpa batas — `retryForever` sejak 2022.10.
- **Pengaturan cloudflared lewat drop-in, jangan menyunting `ExecStart`**:
  `cloudflared service install` menulis ulang unit utamanya (dan pada unit
  `--token` baris itu memuat token). Server FASOP memakai
  `--config /etc/cloudflared/config.yml`. Argumen `ExecStart` mengalahkan
  `TUNNEL_*`, jadi `--protocol http2`, yang ditulis tangan di sana sampai
  16 Des, harus dihapus. Perintahnya ada di dokumen, bagian "Memasang QUIC
  secara permanen". Skrip setup memperingatkan kalau `ExecStart` masih memuat
  `--protocol http2`, dan kalau ada drop-in lain yang menimpa `ExecStart`
  (mis. sisa uji `zz-uji-quic.conf`).
- **Ukur dengan `bash deploy/cek_tunnel.sh <jam> [--jalur]`** (read-only):
  daftar *jendela kosong* (= jam persis pengunjung mendapat 1033), putus per
  jam, lama sambung ulang, protokol tiap sambungan (harus `quic`), error
  terbanyak, dan dengan `--jalur` apakah trafik
  7844 masih lewat Starlink. Jumlah baris error di log menyesatkan — yang
  menentukan 1033 adalah jendela kosongnya. Patokan sehat: putus < 1/jam,
  jendela kosong 0.

---

## OPSIS — Adding a New Power Plant

New plants are added via Django Admin (`/secure-panel/` → Opsis → Pembangkits), **not** through migrations. The `kode_kit` field must match exactly the `KIT` column value in the MSSQL `KIT_REALTIME` table. No redeploy needed.

---

## Production Deployment Checklist

```bash
git pull origin main
pip install -r requirements.txt
python manage.py migrate
python manage.py collectstatic --noinput   # only if static/ changed — WAJIB kalau static/vendor/ berubah
sudo systemctl restart gunicorn
sudo systemctl reload nginx
```

Rollback: `git revert <commit>` then redeploy. Never edit files directly on the server.

If OPSIS worker isolation is set up (`deploy/OPSIS_WORKER_ISOLATION.md` — a
second gunicorn pool dedicated to `/opsis/*` so an MSSQL outage can't
exhaust workers for the rest of FASOP), also `sudo systemctl restart
fasop-opsis` on code deploys, same as the main `gunicorn`/`fasop` service.

**Merestart hanya SATU dari dua pool itu menghasilkan gejala yang menyesatkan:
halaman/menu baru muncul-hilang bergantian tiap refresh, dan 404 saat diklik.**
Bukan cache browser — tiap request mendarat di worker mana saja, dan worker yang
masih memegang kode lama tidak mengenal model/rute barunya sama sekali: ia tidak
menampilkan entrinya di admin DAN menjawab 404 untuk URL-nya, sementara worker
yang sudah diperbarui melayani keduanya dengan normal. Sudah pernah terjadi saat
`SumberKit` dirilis (hanya `fasop-opsis` yang direstart).

Karena itu:

- pakai `restart`, **bukan `reload`** — reload sering menyisakan worker lama yang
  masih memegang modul Python versi sebelumnya;
- pastikan tidak ada proses yang waktu mulainya mendahului `git pull`:
  `ps -eo pid,lstart,args | grep gunicorn | grep -v grep`;
- pastikan kedua service menunjuk direktori checkout yang SAMA:
  `systemctl cat gunicorn fasop-opsis | grep -iE "workingdirectory|execstart"`.
  Kalau berbeda, satu pool selamanya menjalankan kode lama walau `git pull` di
  folder satunya berhasil.

Membedakan "kodenya belum sampai" dari "prosesnya belum direstart" cukup satu
perintah, dan tidak bergantung pada browser:

```bash
python manage.py shell -c "from django.contrib import admin; from opsis.models import SumberKit; print(SumberKit in admin.site._registry)"
```

`True` tapi halamannya tetap tidak ada = kode sudah benar di disk, prosesnya yang
belum diperbarui.
