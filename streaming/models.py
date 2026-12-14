import re
import secrets
import time
from types import SimpleNamespace

from django.conf import settings
from django.db.utils import OperationalError, ProgrammingError
from django.contrib.auth.models import User
from django.db import models
from django.db.models import Q
from django.utils import timezone


def host_ezopen():
    """
    Host yang ditulis DI DALAM alamat `ezopen://` — bukan host API.

    Seluruh dokumentasi Ezviz mencontohkan `open.ys7.com`, dan itu memang
    benar untuk platform Tiongkok. Platform internasional MENOLAKNYA: server
    membalas `illegal parameter ezopen` (kode 10001) untuk host itu, dan hanya
    menerima `open.ezviz.com`. Terbukti di akun region Singapura milik UP2B —
    5 dari 5 kamera ditolak dengan open.ys7.com maupun host region-nya
    sendiri, dan diterima semua dengan open.ezviz.com.

    Pesan errornya tidak menyebut host, serial, maupun apa pun yang bisa
    ditindaklanjuti, jadi menebaknya mahal. Karena itu disimpulkan sendiri di
    sini dari platform yang dipakai, bukan dibebankan ke orang yang memasang.
    `EZVIZ_EZOPEN_HOST` tetap ada untuk menimpanya kalau suatu saat ada region
    yang tidak mengikuti pola ini — `manage.py cek_ezviz` yang menemukannya.
    """
    konf = konfigurasi_ezviz()
    if konf.ezopen_host:
        return konf.ezopen_host
    return 'open.ys7.com' if 'ys7.com' in konf.api_base else 'open.ezviz.com'


def _gen_token():
    return secrets.token_urlsafe(24)


# Sesi dianggap TIDAK sedang tersiar kalau penyiarnya tidak mengirim kabar
# selama sekian detik. Harus lebih besar dari interval kirim di broadcast.html
# (10 detik) supaya toleran jaringan lambat, tapi tetap cepat terasa: inilah
# yang membedakan "live beneran" dari "live tapi kotaknya hitam".
PUBLISHER_STALE_SECONDS = 30

# Setelah sekian detik tanpa penyiar, sesi diakhiri sendiri. Ini yang
# membereskan sesi hantu: teknisi tidak sengaja refresh/back/tab tertutup,
# lalu sesinya menggantung "Sedang Live" selamanya karena satu-satunya yang
# bisa mengakhiri adalah orang yang sudah pergi dari halamannya.
PUBLISHER_ABANDON_SECONDS = 300

# Ambang TERPISAH, dan jauh lebih longgar, untuk sesi yang belum pernah
# menyiar sekali pun. Teknisi lazim menekan "Mulai Live" dari kantor lalu
# berjalan dulu ke peralatannya; menutup sesinya setelah 5 menit berarti
# tombol "Mulai Kirim" ditolak MediaMTX (webhook auth mensyaratkan sesi masih
# live) tepat saat ia akhirnya siap. Yang dibereskan ambang ini cuma kasus
# jelas: sesi dibuat lalu tabnya ditutup dan tidak pernah disentuh lagi.
NEVER_STARTED_ABANDON_SECONDS = 1800


class PengaturanEzviz(models.Model):
    """
    Satu baris (pk=1) berisi kredensial & endpoint Ezviz, disunting dari site
    admin supaya kredensial bisa diganti tanpa akses SSH ke server.

    `.env` tetap jadi cadangan: kolom yang DIKOSONGKAN di sini jatuh ke
    setting-nya masing-masing. Jadi pemasangan lama yang sudah mengisi .env
    tidak berubah perilakunya sama sekali sampai ada yang benar-benar mengisi
    baris ini.

    Yang dikonfigurasi di sini cuma kredensial akun. Daftar kameranya tetap
    di KameraEzviz, dan accessToken tetap diurus sendiri oleh
    streaming.ezviz — token berumur ~7 hari dan diperbarui otomatis; appKey
    dan appSecret sendiri TIDAK kedaluwarsa.
    """
    app_key    = models.CharField(max_length=128, blank=True, verbose_name='appKey',
                                  help_text='Dari console Ezviz Open Platform. Kosong = pakai EZVIZ_APP_KEY di .env.')
    app_secret = models.CharField(max_length=128, blank=True, verbose_name='appSecret',
                                  help_text='Kosong = pakai EZVIZ_APP_SECRET di .env.')
    api_base   = models.CharField(max_length=200, blank=True, verbose_name='Host API',
                                  help_text='Mis. https://isgpopen.ezvizlife.com. Kosong = pakai EZVIZ_API_BASE di .env. '
                                            'Region persisnya tetap ditentukan Ezviz sendiri lewat areaDomain.')
    ezopen_host = models.CharField(max_length=200, blank=True, verbose_name='Host di alamat ezopen',
                                   help_text='Kosong = disimpulkan otomatis (open.ys7.com untuk platform Tiongkok, '
                                             'open.ezviz.com untuk yang lain). Isi hanya kalau manage.py cek_ezviz '
                                             'menemukan host lain yang diterima.')
    updated_at = models.DateTimeField(auto_now=True)

    # Dibaca berkali-kali per permintaan (host ezopen dirakit per kamera per
    # poll Multi View), jadi hasilnya di-cache per proses seperti
    # opsis.ModePemeliharaan.status() — bukan query per pemanggilan.
    TTL_CACHE = 30
    _cache = None
    _cache_pada = 0.0

    class Meta:
        verbose_name = 'Pengaturan Ezviz'
        verbose_name_plural = 'Pengaturan Ezviz'

    def __str__(self):
        return 'Pengaturan Ezviz'

    @classmethod
    def ambil(cls):
        """Baris pk=1 (atau instance kosong kalau belum ada), di-cache TTL_CACHE detik."""
        sekarang = time.monotonic()
        if cls._cache is not None and sekarang - cls._cache_pada < cls.TTL_CACHE:
            return cls._cache
        try:
            baris = cls.objects.filter(pk=1).first() or cls()
        except (OperationalError, ProgrammingError):
            # Tabelnya belum ada (mis. saat migrate pertama) — jangan sampai
            # ini menghalangi manage.py apa pun.
            baris = cls()
        cls._cache = baris
        cls._cache_pada = sekarang
        return baris

    def save(self, *args, **kwargs):
        self.pk = 1
        for field in ('app_key', 'app_secret', 'api_base', 'ezopen_host'):
            nilai = getattr(self, field)
            setattr(self, field, (nilai or '').strip())

        # Kredensial berubah = token lama tidak lagi sah. Kalau tidak dibuang,
        # token milik akun sebelumnya tetap dipakai sampai ~7 hari ke depan dan
        # perubahan di halaman ini terlihat "tidak berpengaruh".
        lama = PengaturanEzviz.objects.filter(pk=1).first()
        kredensial_berubah = lama is None or (
            lama.app_key != self.app_key
            or lama.app_secret != self.app_secret
            or lama.api_base != self.api_base
        )
        super().save(*args, **kwargs)
        if kredensial_berubah:
            EzvizToken.objects.filter(pk=1).delete()
        type(self).kosongkan_cache()

    @classmethod
    def kosongkan_cache(cls):
        cls._cache = None
        cls._cache_pada = 0.0


def konfigurasi_ezviz():
    """
    Nilai efektif kredensial & endpoint Ezviz: baris PengaturanEzviz kalau
    diisi, kalau tidak jatuh ke .env. Satu-satunya sumber yang boleh dibaca
    kode lain — jangan membaca settings.EZVIZ_* langsung, kalau tidak
    perubahan dari halaman admin akan diam-diam diabaikan di satu jalur.
    """
    baris = PengaturanEzviz.ambil()
    return SimpleNamespace(
        app_key=baris.app_key or settings.EZVIZ_APP_KEY,
        app_secret=baris.app_secret or settings.EZVIZ_APP_SECRET,
        api_base=baris.api_base or settings.EZVIZ_API_BASE,
        ezopen_host=baris.ezopen_host or settings.EZVIZ_EZOPEN_HOST,
    )


class KameraEzviz(models.Model):
    """
    Satu kamera CCTV Ezviz yang boleh dipakai sebagai sumber sesi live.

    Didaftarkan lewat site admin (Streaming → Kamera CCTV Ezviz) ATAU
    ditarik otomatis dari akun Ezviz lewat tombol "Sinkronkan dari Ezviz"
    di halaman daftar live — pola yang sama dengan Pembangkit/Titik EWS:
    menambah kamera tidak butuh migrasi maupun redeploy.

    Yang menentukan video mana yang diputar cuma `serial` + `channel`;
    `nama`/`lokasi` murni label untuk manusia, jadi hasil sinkronisasi dari
    Ezviz tidak pernah menimpa nama yang sudah diedit orang di sini (lihat
    streaming.ezviz.sinkron_kamera).
    """
    nama       = models.CharField(max_length=150, verbose_name='Nama Kamera')
    serial     = models.CharField(max_length=64, verbose_name='Serial Perangkat', help_text='Device serial di akun Ezviz, mis. BD3957004')
    channel    = models.PositiveSmallIntegerField(default=1, verbose_name='Channel', help_text='Nomor channel kamera. NVR punya banyak channel; kamera tunggal biasanya 1.')
    lokasi     = models.CharField(max_length=150, blank=True, verbose_name='Lokasi / Gardu Induk')
    hd         = models.BooleanField(default=True, verbose_name='Putar Kualitas HD', help_text='Nonaktifkan kalau jaringan lokasi lemah — kualitas turun, tapi lebih jarang buffering.')
    kode_verifikasi = models.CharField(
        max_length=32, blank=True, verbose_name='Kode Verifikasi Perangkat',
        help_text=(
            'Wajib diisi kalau enkripsi video kamera masih aktif (bawaan pabrik EZVIZ). '
            'Kodenya tercetak di stiker badan kamera dan terlihat di aplikasi EZVIZ. '
            'Kosongkan kalau enkripsi sudah dimatikan dari aplikasi EZVIZ.'
        ),
    )
    aktif      = models.BooleanField(default=True, verbose_name='Aktif', help_text='Hanya kamera aktif yang muncul di pilihan sumber saat memulai live.')
    keterangan = models.CharField(max_length=250, blank=True, verbose_name='Keterangan')

    # Diisi sinkronisasi dari API Ezviz — sekadar informasi di admin/daftar,
    # TIDAK dipakai untuk memblokir pemutaran: status di cloud kadang basi
    # beberapa menit, dan kamera yang dilaporkan offline masih sering bisa
    # ditarik streamnya.
    status_cloud     = models.CharField(max_length=20, blank=True, editable=False, verbose_name='Status di Cloud Ezviz')
    terakhir_sinkron = models.DateTimeField(null=True, blank=True, editable=False, verbose_name='Terakhir Disinkronkan')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['lokasi', 'nama']
        unique_together = ('serial', 'channel')
        verbose_name = 'Kamera CCTV Ezviz'
        verbose_name_plural = 'Kamera CCTV Ezviz'

    def __str__(self):
        if self.lokasi:
            return f'{self.nama} — {self.lokasi}'
        return self.nama

    def save(self, *args, **kwargs):
        # Serial dinormalkan di satu tempat, bukan saat merakit URL: dokumentasi
        # Ezviz mensyaratkan huruf pada serial ditulis KAPITAL, dan serial yang
        # tidak memenuhi itu ditolak server dengan "illegal parameter ezopen"
        # (kode 10001) — pesan yang sama sekali tidak menyebut serialnya.
        # Spasi ikut dibuang karena serial lazim disalin-tempel dari email/WA.
        if self.serial:
            self.serial = self.serial.strip().upper()
        if self.kode_verifikasi:
            # Kode verifikasi EZVIZ selalu huruf kapital + angka; disalin dari
            # stiker kamera, jadi lazim membawa spasi ikut tersalin.
            self.kode_verifikasi = self.kode_verifikasi.strip().upper()
        # Channel 0 bukan nilai yang sah di Ezviz; kamera tunggal selalu 1.
        if not self.channel:
            self.channel = 1
        super().save(*args, **kwargs)

    @property
    def ezopen_url(self):
        """
        Alamat ezopen:// yang dimakan EZUIKitPlayer di browser.
        Format live: ezopen://<host>/{serial}/{channel}.live
        (varian HD menyisipkan ".hd" sebelum ".live").

        Host-nya ditentukan `host_ezopen()` (lihat catatan panjang di sana —
        open.ys7.com untuk platform Tiongkok, open.ezviz.com untuk yang lain).
        Ini BUKAN host API; region API ditentukan terpisah lewat areaDomain
        (lihat streaming.ezviz.domain_aktif).
        """
        return self._alamat('hd.live' if self.hd else 'live')

    @property
    def ezopen_url_sd(self):
        """
        Varian sub-stream (SD), apa pun setelan `hd` kamera ini.

        Dipakai Multi View. Tanpa cross-origin isolation, browser tidak bisa
        memakai SharedArrayBuffer sehingga EZUIKit jatuh ke decoder perangkat
        lunak satu utas (terlihat di console sebagai "not support V3hard and
        V3Soft, switch V3 to V1"). Satu stream utama 2K/4MP saja sudah berat
        di jalur itu; sembilan sekaligus tidak akan pernah mengejar, dan
        gejalanya bukan error melainkan kotak yang memuat selamanya.

        Ini juga cara kerja dinding CCTV sungguhan: sub-stream di grid, stream
        utama baru saat satu kamera dibuka sendiri.
        """
        return self._alamat('live')

    def _alamat(self, mutu):
        """
        Rakit satu alamat ezopen, termasuk kode verifikasi kalau ada.

        Bentuk berkode: ezopen://<kode>@host/serial/channel.live — segmen
        antara "//" dan "@" dibaca EZUIKit sebagai validateCode (terverifikasi
        di ezuikit.js). Tanpa itu, kamera yang enkripsi videonya masih aktif
        (bawaan pabrik EZVIZ) berhenti di "perangkat dienkripsi" saat memuat.
        """
        awalan = f'{self.kode_verifikasi}@' if self.kode_verifikasi else ''
        return f'ezopen://{awalan}{host_ezopen()}/{self.serial}/{self.channel}.{mutu}'


def _gen_kunci_kamera():
    # Heksadesimal, bukan token_urlsafe: kuncinya ikut tertulis di alamat RTMP
    # yang dimasukkan ke aplikasi DJI Mimo di HP, dan kadang harus diketik
    # atau dibacakan. 24 karakter hex = 96 bit, tetap mustahil ditebak.
    return secrets.token_hex(12)


class KameraRtmp(models.Model):
    """
    Kamera action (DJI Osmo Action, GoPro, drone, encoder apa pun) yang
    mengirim siaran RTMP LANGSUNG ke MediaMTX FASOP.

    Beda bentuk dari dua sumber lain:
      - Sesi kamera perangkat dibuka teknisi dari tombol "Mulai Live", lalu
        browsernya mem-publish lewat WHIP.
      - Sesi kamera RTMP TIDAK dibuka dari FASOP. Kameranya diberi alamat
        RTMP tetap (`alamat_rtmp`) sekali saja di aplikasi DJI Mimo; begitu
        kamera mulai mengirim, MediaMTX menjalankan
        deploy/kamera_rtmp_relay.sh, yang membuka sesinya sendiri lewat
        streaming.views.kamera_rtmp_webhook. Itu yang diminta pengguna:
        "mulai sesi live ketika kamera ready", tanpa ada yang membuka FASOP.

    Kunci di path (`kamera/<kunci>`) adalah satu-satunya kredensial kamera:
    RTMP tidak punya tantangan kredensial seperti RTSP, dan DJI Mimo hanya
    menyediakan satu kolom alamat. Path ini TIDAK PERNAH dibaca penonton —
    yang mereka tonton adalah salinan relay di path sesi (`live-<stream_key>`),
    jadi kuncinya tidak pernah sampai ke browser siapa pun selain pemiliknya.
    """
    AWALAN_PATH = 'kamera/'
    _POLA_PATH = re.compile(r'^kamera/([A-Za-z0-9_-]+)$')

    nama       = models.CharField(max_length=150, verbose_name='Nama Kamera',
                                  help_text='Mis. "Osmo Action — Tim HAR ULTG Makassar". Jadi judul sesi yang terbuka otomatis.')
    lokasi     = models.CharField(max_length=150, blank=True, verbose_name='Lokasi / Unit')
    pemilik    = models.ForeignKey(
        User, on_delete=models.PROTECT, related_name='kamera_rtmp',
        verbose_name='Teknisi Penanggung Jawab',
        help_text='Sesi yang terbuka otomatis dari kamera ini tercatat atas nama teknisi ini, '
                  'dan hanya dia (selain superuser) yang melihat alamat RTMP-nya di FASOP.',
    )
    kunci      = models.CharField(max_length=64, unique=True, editable=False, default=_gen_kunci_kamera,
                                  verbose_name='Kunci Siaran')
    aktif      = models.BooleanField(default=True, verbose_name='Aktif',
                                     help_text='Kamera nonaktif ditolak MediaMTX saat mencoba mengirim siaran.')
    keterangan = models.CharField(max_length=250, blank=True, verbose_name='Keterangan')

    terakhir_tersambung = models.DateTimeField(null=True, blank=True, editable=False,
                                               verbose_name='Terakhir Mengirim Siaran')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['lokasi', 'nama']
        verbose_name = 'Kamera Action (RTMP)'
        verbose_name_plural = 'Kamera Action (RTMP)'

    def __str__(self):
        if self.lokasi:
            return f'{self.nama} — {self.lokasi}'
        return self.nama

    @property
    def path_mediamtx(self):
        return f'{self.AWALAN_PATH}{self.kunci}'

    @property
    def alamat_rtmp(self):
        """
        Alamat yang dimasukkan ke DJI Mimo (Live Stream → RTMP). Kosong kalau
        MEDIAMTX_RTMP_URL belum diatur — lebih baik tidak menampilkan apa pun
        daripada alamat localhost yang tidak akan pernah dijangkau kamera.
        """
        base = (settings.MEDIAMTX_RTMP_URL or '').strip().rstrip('/')
        return f'{base}/{self.path_mediamtx}' if base else ''

    @classmethod
    def dari_path(cls, path):
        """Kamera AKTIF pemilik path MediaMTX `kamera/<kunci>`, atau None."""
        cocok = cls._POLA_PATH.match(path or '')
        if not cocok:
            return None
        return cls.objects.filter(kunci=cocok.group(1), aktif=True).select_related('pemilik').first()

    def ganti_kunci(self):
        """Kunci baru = alamat lama di DJI Mimo berhenti diterima seketika."""
        self.kunci = _gen_kunci_kamera()
        self.save(update_fields=['kunci', 'updated_at'])

    def sesi_live(self):
        return self.sesi.filter(status='live').order_by('-started_at').first()

    def mulai_siaran(self):
        """
        Dipanggil saat kamera mulai mengirim. Kembalikan (sesi, baru).

        Sesi yang masih live MILIK KAMERA INI dipakai lagi, bukan dibuatkan
        yang baru: sinyal seluler di lapangan lazim putus beberapa detik dan
        kamera menyambung ulang sendiri. Membuka sesi baru tiap kali berarti
        penonton terlempar ke sesi lain dan notifikasi "live dimulai" terkirim
        berulang. Batasnya sama dengan sesi kamera perangkat: setelah
        PUBLISHER_ABANDON_SECONDS tanpa kabar, sesi lama diakhiri dulu oleh
        akhiri_yang_terbengkalai() sehingga sambungan berikutnya membuka sesi
        baru.
        """
        LiveSession.akhiri_yang_terbengkalai()
        sekarang = timezone.now()
        sesi = self.sesi_live()
        baru = sesi is None
        if baru:
            sesi = LiveSession.objects.create(
                teknisi_id=self.pemilik_id,
                judul=str(self)[:200],
                sumber='rtmp',
                kamera_rtmp=self,
                publisher_last_seen=sekarang,
            )
        else:
            LiveSession.objects.filter(pk=sesi.pk).update(publisher_last_seen=sekarang)
            sesi.publisher_last_seen = sekarang
        KameraRtmp.objects.filter(pk=self.pk).update(terakhir_tersambung=sekarang)
        return sesi, baru


class EzvizToken(models.Model):
    """
    Satu baris (pk=1) penampung accessToken akun Ezviz.

    Disimpan di DB, BUKAN di cache proses, karena FASOP jalan multi-worker
    gunicorn: dengan cache lokal tiap worker akan meminta token sendiri ke
    Ezviz dan gampang kena rate limit endpoint /api/lapp/token/get. Token
    berumur ~7 hari, jadi satu baris DB yang dibagi semua worker jauh lebih
    hemat daripada satu token per worker.
    """
    token      = models.CharField(max_length=255, blank=True)
    expire_at  = models.DateTimeField(null=True, blank=True)

    # `areaDomain` dari balasan /api/lapp/token/get. Dokumentasi Ezviz
    # menyebutnya "the open api domain name of the user's region, the
    # accessToken is valid only in this region" — jadi host inilah yang
    # benar untuk SEMUA panggilan berikutnya, dan juga yang harus dipakai
    # EZUIKit di browser sebagai env.domain.
    #
    # Menyimpannya berarti operator cukup mengarahkan EZVIZ_API_BASE ke
    # platform yang benar (Tiongkok vs internasional); region persisnya
    # ditentukan sendiri oleh Ezviz, tidak perlu ditebak manual.
    area_domain = models.CharField(max_length=200, blank=True, verbose_name='Domain Region dari Ezviz')

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Token Ezviz'
        verbose_name_plural = 'Token Ezviz'

    def __str__(self):
        return f'Token Ezviz (kedaluwarsa {self.expire_at:%d/%m/%Y %H:%M})' if self.expire_at else 'Token Ezviz (belum ada)'

    @property
    def masih_berlaku(self):
        # Margin 1 jam — jangan tunggu benar-benar kedaluwarsa, kalau tidak
        # sesi yang sedang diputar bisa mati di tengah jalan saat token habis.
        if not self.token or not self.expire_at:
            return False
        return self.expire_at > timezone.now() + timezone.timedelta(hours=1)


class LiveSession(models.Model):
    """
    Satu sesi live streaming pemeliharaan lapangan.

    Video utama dipublish oleh `teknisi` dan dibaca semua viewer (Teknisi/AM).
    Talkback audio (komunikasi 2 arah) hanya antara `teknisi` dan `pengawas` —
    dipublish oleh pengawas, dibaca hanya oleh teknisi. Semua akses ke media
    server (MediaMTX) divalidasi lewat token di bawah, dicek via webhook auth
    (lihat streaming.views.mediamtx_auth_webhook) — bukan lewat sesi Django,
    karena request WHIP/WHEP dikirim langsung oleh browser ke MediaMTX.
    """
    STATUS_CHOICES = (
        ('live',  'Live'),
        ('ended', 'Selesai'),
    )

    # Dari mana videonya datang. Dua sumber ini menempuh jalur yang BERBEDA
    # total sampai ke mata penonton:
    #   perangkat — kamera HP/laptop teknisi → WHIP → MediaMTX → WHEP ke
    #               penonton; ikut direkam server (recording_path).
    #   ezviz     — kamera CCTV di cloud Ezviz; browser penonton menarik
    #               langsung dari Ezviz lewat EZUIKit, TIDAK lewat MediaMTX
    #               dan karena itu TIDAK direkam FASOP (rekamannya ada di
    #               cloud/SD card kamera itu sendiri).
    #   rtmp      — kamera action (DJI Osmo dll.) mengirim RTMP langsung ke
    #               MediaMTX; sesinya dibuka OTOMATIS saat kamera mulai
    #               mengirim (lihat KameraRtmp). Video direlay ke video_path
    #               sesi, jadi penonton, Multi View, dan rekaman memakai jalur
    #               yang sama persis dengan sumber perangkat.
    # Talkback pengawas tetap lewat MediaMTX untuk sumber perangkat & ezviz.
    # Sumber rtmp TIDAK punya pengawas: teknisinya memegang aplikasi DJI Mimo,
    # bukan halaman FASOP, jadi tidak ada yang mendengar talkback-nya.
    SUMBER_CHOICES = (
        ('perangkat', 'Kamera HP / Laptop'),
        ('ezviz',     'Kamera CCTV Ezviz'),
        ('rtmp',      'Kamera Action (RTMP)'),
    )

    teknisi      = models.ForeignKey(User, on_delete=models.CASCADE, related_name='live_sessions', verbose_name='Teknisi')
    pengawas     = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='live_sessions_pengawas', verbose_name='Pengawas (AM)')
    judul        = models.CharField(max_length=200, blank=True, verbose_name='Judul / Lokasi Pemeliharaan')
    sumber       = models.CharField(max_length=10, choices=SUMBER_CHOICES, default='perangkat', verbose_name='Sumber Video')
    kamera       = models.ForeignKey(
        'KameraEzviz', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sesi', verbose_name='Kamera CCTV Ezviz',
        help_text='Hanya dipakai kalau sumber = Kamera CCTV Ezviz.',
    )
    kamera_rtmp  = models.ForeignKey(
        'KameraRtmp', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='sesi', verbose_name='Kamera Action (RTMP)',
        help_text='Hanya dipakai kalau sumber = Kamera Action (RTMP).',
    )

    # Token rahasia untuk otorisasi publish/read di MediaMTX — jangan pernah ditampilkan di UI publik
    stream_key   = models.CharField(max_length=64, unique=True, editable=False, verbose_name='Token Publish Video')
    pengawas_key = models.CharField(max_length=64, blank=True, editable=False, verbose_name='Token Publish Talkback')
    view_token   = models.CharField(max_length=64, unique=True, editable=False, verbose_name='Token Baca Video')

    status       = models.CharField(max_length=10, choices=STATUS_CHOICES, default='live')
    started_at   = models.DateTimeField(auto_now_add=True)
    ended_at     = models.DateTimeField(null=True, blank=True)

    # Kapan terakhir kali browser teknisi mengabarkan bahwa WHIP publish-nya
    # masih hidup (lihat streaming.views.publisher_heartbeat).
    #
    # `status` saja tidak cukup untuk tahu sebuah sesi benar-benar tersiar:
    # status hanya berubah kalau ADA YANG MENEKAN "Akhiri Live". Begitu
    # teknisi tidak sengaja me-refresh, menekan back, atau tabnya tertutup,
    # publish-nya mati tapi barisnya tetap 'live' — sesi tampil "Sedang Live"
    # ke semua orang padahal tidak ada apa-apa untuk ditonton, dan orang yang
    # bisa mengakhirinya sudah pergi dari halaman itu. Kolom inilah yang
    # membuat keadaan tersebut bisa dilihat (dan dibereskan sendiri).
    #
    # NULL = tidak sedang menyiar. Kosong sejak awal (sesi baru dibuat, belum
    # menekan Mulai Kirim) DAN dikosongkan lagi secara eksplisit saat teknisi
    # berhenti/menutup halaman, supaya statusnya berubah seketika alih-alih
    # menunggu PUBLISHER_STALE_SECONDS lewat.
    publisher_last_seen = models.DateTimeField(
        null=True, blank=True, editable=False, verbose_name='Penyiar Terakhir Terlihat',
    )

    # Path absolut file rekaman di disk (ditulis MediaMTX, didaftarkan lewat
    # webhook streaming.views.mediamtx_record_webhook). Kosong = belum/tidak
    # ada rekaman. Dihapus otomatis oleh manage.py purge_old_recordings
    # setelah STREAMING_RECORDING_RETENTION_DAYS hari sejak ended_at.
    recording_path = models.CharField(max_length=500, blank=True, editable=False, verbose_name='Path Rekaman')

    # Klip audio talkback pengawas — file TERPISAH dari recording_path di
    # atas (bukan digabung/di-mix jadi satu file dengan video). Pengawas
    # bisa join/aktifkan-matikan mic kapan saja setelah teknisi live, jadi
    # mixing real-time ke satu file video berisiko rekaman video utama
    # terpecah tiap kali mic pengawas toggle — direkam terpisah supaya
    # pipeline rekaman video (yang sudah stabil) tidak ikut berisiko.
    # Kosong = tidak ada pengawas/mic tidak pernah diaktifkan sesi ini.
    talkback_recording_path = models.CharField(max_length=500, blank=True, editable=False, verbose_name='Path Rekaman Audio Pengawas')

    class Meta:
        ordering = ['-started_at']
        verbose_name = 'Sesi Live Streaming'
        verbose_name_plural = 'Sesi Live Streaming'

    def __str__(self):
        nama = self.teknisi.get_full_name() or self.teknisi.username
        return f'{self.judul or "Live"} — {nama} ({self.get_status_display()})'

    def save(self, *args, **kwargs):
        if not self.stream_key:
            self.stream_key = _gen_token()
        if not self.view_token:
            self.view_token = _gen_token()
        super().save(*args, **kwargs)

    @property
    def is_live(self):
        return self.status == 'live'

    @property
    def siaran_aktif(self):
        """
        True kalau sesi ini benar-benar mengalirkan video SEKARANG.

        Beda dari `is_live` (yang cuma bilang sesinya belum diakhiri).
        Sesi Ezviz selalu dianggap tersiar: videonya datang dari cloud, tidak
        ada browser yang mem-publish, jadi tidak ada yang bisa "putus" di
        sisi FASOP.
        """
        if not self.is_live:
            return False
        if self.is_ezviz:
            return True
        if not self.publisher_last_seen:
            return False
        return self.publisher_last_seen >= timezone.now() - timezone.timedelta(seconds=PUBLISHER_STALE_SECONDS)

    @property
    def pernah_tersiar(self):
        """
        True kalau sesi ini pernah benar-benar mengirim video.

        Dipakai broadcast.html untuk membedakan "sesi baru, teknisi masih
        memilih kamera" dari "sesi yang tadi sudah jalan lalu halamannya
        ter-refresh" — hanya kasus kedua yang disambung ulang otomatis.
        """
        return self.publisher_last_seen is not None or bool(self.recording_path)

    @classmethod
    def akhiri_yang_terbengkalai(cls):
        """
        Akhiri sesi yang penyiarnya sudah lama menghilang. Dipanggil sambil
        lalu dari halaman daftar & API Multi View — sengaja BUKAN cron: kondisi
        ini hanya perlu benar saat ada yang melihat daftarnya, dan satu
        UPDATE murah jauh lebih sederhana daripada satu job terjadwal lagi.

        Sesi Ezviz dikecualikan: tidak ada penyiar yang bisa menghilang, dan
        kameranya memang masih mengalir walau tidak ada yang menonton.
        """
        sekarang = timezone.now()
        batas_putus = sekarang - timezone.timedelta(seconds=PUBLISHER_ABANDON_SECONDS)
        batas_diam = sekarang - timezone.timedelta(seconds=NEVER_STARTED_ABANDON_SECONDS)
        return (
            cls.objects
            .filter(status='live')
            .exclude(sumber='ezviz')
            .filter(
                # Pernah menyiar lalu hilang (cepat dibereskan), ATAU tidak
                # pernah menyiar sama sekali sejak dibuat (dibereskan jauh
                # lebih lambat — lihat catatan di NEVER_STARTED_ABANDON_SECONDS).
                Q(publisher_last_seen__lt=batas_putus)
                | Q(publisher_last_seen__isnull=True, started_at__lt=batas_diam)
            )
            .update(status='ended', ended_at=sekarang)
        )

    @property
    def is_ezviz(self):
        """True kalau video sesi ini datang dari cloud Ezviz, bukan dari MediaMTX."""
        return self.sumber == 'ezviz'

    @property
    def is_rtmp(self):
        """True kalau video sesi ini datang dari kamera action lewat RTMP (lihat KameraRtmp)."""
        return self.sumber == 'rtmp'

    @property
    def ezopen_url(self):
        return self.kamera.ezopen_url if self.kamera_id and self.kamera else ''

    @property
    def video_path(self):
        """Path MediaMTX untuk video utama: publish oleh teknisi, dibaca semua viewer."""
        return f'live-{self.stream_key}'

    @property
    def talkback_path(self):
        """Path MediaMTX untuk audio talkback: publish oleh pengawas, dibaca hanya teknisi."""
        return f'live-{self.stream_key}-talk'

    @property
    def has_recording(self):
        return bool(self.recording_path)

    @property
    def has_talkback_recording(self):
        return bool(self.talkback_recording_path)

    def assign_pengawas(self, user):
        self.pengawas = user
        self.pengawas_key = _gen_token()
        self.save(update_fields=['pengawas', 'pengawas_key'])

    def end(self):
        self.status = 'ended'
        self.ended_at = timezone.now()
        self.save(update_fields=['status', 'ended_at'])


class LiveViewerHeartbeat(models.Model):
    """
    Dipakai untuk hitung penonton aktif secara perkiraan — browser viewer
    (viewer.html/pengawas.html) kirim heartbeat berkala selama nonton.
    Baris ini dianggap "aktif" kalau last_seen dalam beberapa detik terakhir
    (lihat streaming.views.session_status) — tidak perlu event "berhenti
    nonton" eksplisit, cukup biarkan basi kalau tab ditutup.
    """
    session   = models.ForeignKey(LiveSession, on_delete=models.CASCADE, related_name='viewer_heartbeats')
    user      = models.ForeignKey(User, on_delete=models.CASCADE)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('session', 'user')
        verbose_name = 'Heartbeat Penonton'
        verbose_name_plural = 'Heartbeat Penonton'
