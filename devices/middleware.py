from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.contrib.auth import logout


# Path yang harus tetap terbuka untuk SEMUA role, sesempit apa pun batasannya.
# Selain login/logout/static, di sini ada endpoint penutup pop-up pengumuman:
# pop-up itu muncul di halaman mana pun termasuk halaman yang boleh dibuka role
# terbatas, jadi kalau POST penutupnya ikut dipantulkan ke dashboard
# masing-masing, pengumumannya tidak akan pernah bisa ditutup — dan karena
# fetch() mengikuti redirect, JS-nya menyangka penutupan itu berhasil.
# Halaman hasil scan QR label. Siapa pun tanpa akun bisa membukanya, jadi login
# (role apa pun) tidak boleh membuatnya jadi tertutup.
PREFIX_HALAMAN_PUBLIK = (
    '/public/',
    '/fo/public/',
)

PREFIX_UMUM = (
    '/static/',
    '/media/',
    '/logout/',
    '/login/',
    '/ganti-password/',
    '/pengumuman/',
) + PREFIX_HALAMAN_PUBLIK


class OpsisMaintenanceMiddleware:
    """
    Mode pemeliharaan OPSIS — selama opsis.ModePemeliharaan.aktif dicentang di
    site admin, semua permintaan ke /opsis/* dijawab halaman pemeliharaan
    (HTTP 503) alih-alih halamannya sendiri.

    Ditangani di middleware, bukan di tiap view, supaya rute OPSIS yang baru
    otomatis ikut tertutup tanpa perlu diingat satu per satu.

    Dua pengecualian:
    - Superuser tetap bisa masuk bila "Superuser Tetap Bisa Masuk" dicentang;
      request-nya ditandai `request.opsis_pemeliharaan = True` sehingga
      opsis_base.html menampilkan pita penanda bahwa OPSIS sedang ditutup
      untuk pengguna lain.
    - Permintaan ke /opsis/api/* (dan XHR lain) dijawab JSON, bukan HTML,
      supaya poller di halaman lain tidak menelan HTML sebagai JSON.

    Cron pengumpul data tidak lewat sini sama sekali — sakelar ini hanya
    menutup akses web.
    """

    PREFIX = '/opsis/'
    API_PREFIX = '/opsis/api/'
    RETRY_AFTER = '1800'          # detik — saran ke klien/monitoring kapan mencoba lagi

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(self.PREFIX):
            return self.get_response(request)

        from opsis.models import ModePemeliharaan
        mode = ModePemeliharaan.status()
        if mode is None or not mode.aktif:
            return self.get_response(request)

        user = getattr(request, 'user', None)
        if mode.boleh_superuser and user is not None and user.is_authenticated and user.is_superuser:
            request.opsis_pemeliharaan = True
            return self.get_response(request)

        if (request.path.startswith(self.API_PREFIX)
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'):
            resp = JsonResponse({'ok': False, 'pemeliharaan': True, 'error': mode.judul},
                                status=503)
        else:
            resp = render(request, 'opsis/pemeliharaan.html', {'mode': mode}, status=503)
        resp['Retry-After'] = self.RETRY_AFTER
        return resp


class ForcePasswordChangeMiddleware:
    """
    Middleware yang memeriksa apakah user wajib ganti password.
    Jika UserProfile.force_password_change == True, redirect ke halaman
    ganti password. Hanya mengizinkan akses ke:
    - halaman force-change-password itu sendiri
    - logout
    - static / media files
    """

    ALLOWED_URLS = None  # akan di-set saat pertama kali

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            # Skip untuk static/media
            path = request.path
            if path.startswith('/static/') or path.startswith('/media/'):
                return self.get_response(request)

            # Build allowed URLs list
            allowed = [
                reverse('force_change_password'),
                reverse('logout'),
            ]

            if path not in allowed:
                try:
                    profile = request.user.profile
                    if profile.force_password_change:
                        return redirect('force_change_password')
                except Exception:
                    pass

        return self.get_response(request)


class OperatorAccessMiddleware:
    """
    Middleware untuk role Operator — hanya bisa akses:
    - Dashboard (/)
    - Inspection (/inspection/...) KECUALI /inspection/pengujian-* (milik Dispatcher)
    - Logout, login, password change, static, media
    Semua URL lain → redirect ke inspection_lokasi.
    """

    # Prefix URL yang boleh diakses operator
    ALLOWED_PREFIXES = (
        '/inspection/',
        '/notifikasi/',
    ) + PREFIX_UMUM

    # Prefix yang TIDAK boleh diakses operator meski masuk ALLOWED_PREFIXES
    BLOCKED_PREFIXES = (
        '/inspection/pengujian-',
    )

    # Exact URL yang boleh (dashboard)
    ALLOWED_EXACT = ('/',)

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role == 'operator':
                path = request.path
                blocked = any(path.startswith(p) for p in self.BLOCKED_PREFIXES)
                allowed = (
                    not blocked
                    and (
                        any(path.startswith(p) for p in self.ALLOWED_PREFIXES)
                        or path in self.ALLOWED_EXACT
                    )
                )
                if not allowed:
                    return redirect('inspection_lokasi')

        return self.get_response(request)


class OpsisAccessMiddleware:
    """
    Middleware untuk role Opsis — hanya bisa akses:
    - /opsis/ dan sub-URL-nya
    - /login/, /logout/, /ganti-password/
    - static, media
    Semua URL lain → redirect ke /opsis/.
    """

    ALLOWED_PREFIXES = (
        '/opsis/',
    ) + PREFIX_UMUM

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role in ('opsis', 'opsis_view'):
                path = request.path
                allowed = any(path.startswith(p) for p in self.ALLOWED_PREFIXES)
                if not allowed:
                    return redirect('/opsis/')

        return self.get_response(request)


class Up2dAccessMiddleware:
    """
    Middleware untuk role UP2D — hanya bisa akses:
    - /opsis/up2d/
    - /opsis/beban-trafo/, /opsis/beban-trafo-chart/, /opsis/beban-ktt/
      (halaman yang ada di menu sidebar UP2D)
    - API OPSIS yang dibutuhkan dashboard UP2D
    - /login/, /logout/, /ganti-password/
    - static, media
    Semua URL lain → redirect ke /opsis/up2d/.
    """

    ALLOWED_EXACT = (
        '/opsis/up2d/',
        '/opsis/beban-trafo/',
        '/opsis/beban-trafo-chart/',
        '/opsis/beban-ktt/',
    )
    # CATATAN: prefix diuji dengan startswith, dan '/opsis/api/beban-trafo/'
    # TIDAK cocok dengan '/opsis/api/beban-trafo-chart/' (karakter setelah
    # 'beban-trafo' berbeda: '-' vs '/'). Jadi tiap endpoint chart harus
    # didaftarkan sendiri — halamannya ada di menu UP2D tapi datanya kosong
    # kalau baris ini terlewat.
    ALLOWED_PREFIXES = (
        '/opsis/api/hz/',
        '/opsis/api/hz-sultra/',
        '/opsis/api/hz-baubau/',
        '/opsis/api/freq/',
        '/opsis/api/beban-trafo/',
        '/opsis/api/beban-trafo-chart/',
        '/opsis/api/beban-ktt/',
        '/opsis/api/beban-ktt-chart/',
    ) + PREFIX_UMUM

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role == 'up2d':
                path = request.path
                allowed = (
                    path in self.ALLOWED_EXACT
                    or any(path.startswith(p) for p in self.ALLOWED_PREFIXES)
                )
                if not allowed:
                    return redirect('/opsis/up2d/')

        return self.get_response(request)


class DispatcherAccessMiddleware:
    """
    Middleware untuk role Dispatcher — hanya bisa akses:
    - /inspection/pengujian-* (Pengujian Telekomunikasi)
    - /opsis/ (monitoring pembangkit) dan /device-mon/ (status RTU & Zabbix)
    - /profile/, /logout/, /login/, /ganti-password/
    - /static/, /media/, /notifikasi/
    Semua URL lain → redirect ke pengujian_telecom_dashboard.

    OPSIS & Device Monitoring dibuka per PREFIX, jadi API yang dipoll halamannya
    (/opsis/api/*, /device-mon/api/*) ikut terbuka tanpa didaftarkan satu per
    satu — jebakan yang pernah menggigit role UP2D. Yang dibatasi di dalam
    OPSIS (Logsheet, Respons Pembangkit, Input HOP, Config Inersia, sunting
    EWS) tetap dijaga properti UserProfile di view-nya; Dispatcher tidak
    termasuk di sana, jadi aksesnya lihat-saja.
    """

    ALLOWED_PREFIXES = (
        '/inspection/pengujian-',
        '/opsis/',
        '/device-mon/',
        '/notifikasi/',
        '/maintenance/profile/',
    ) + PREFIX_UMUM

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role == 'dispatcher':
                path = request.path
                allowed = any(path.startswith(p) for p in self.ALLOWED_PREFIXES)
                if not allowed:
                    return redirect('pengujian_telecom_dashboard')

        return self.get_response(request)


class VendorAccessMiddleware:
    """Membatasi role Vendor hanya ke Asesmen Optik.

    Vendor adalah pihak LUAR yang diberi akun untuk mengisi asesmen di
    lapangan. Tanpa pembatasan ini, akun itu bisa menelusuri seluruh
    inventaris perangkat, riwayat pemeliharaan, dan OPSIS — jauh melewati
    keperluannya.

    Pola & alasannya sama dengan OperatorAccessMiddleware dan
    DispatcherAccessMiddleware: dibatasi di satu tempat berdasar PREFIX URL,
    supaya halaman baru di luar prefix itu otomatis ikut tertutup tanpa perlu
    diingat satu per satu.
    """

    ALLOWED_PREFIXES = (
        '/fiber-optic/asesmen/',
        '/notifikasi/',
        '/maintenance/profile/',
    ) + PREFIX_UMUM

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role == 'vendor':
                if not any(request.path.startswith(p) for p in self.ALLOWED_PREFIXES):
                    return redirect('asesmen_optik_list')

        return self.get_response(request)


class MeterAccessMiddleware:
    """Membatasi role Meter hanya ke kWh Meter (/kwh-meter/).

    kWh Meter adalah sistem aset yang sengaja terpisah dari Peralatan
    (Device) milik Teknisi; akun Meter tidak perlu — dan tidak boleh —
    menelusuri inventaris peralatan, pemeliharaan, maupun OPSIS. Pola sama
    dengan VendorAccessMiddleware: dibatasi per PREFIX URL, jadi halaman baru
    di luar /kwh-meter/ otomatis ikut tertutup.

    "/" (dashboard utama, tujuan LOGIN_REDIRECT_URL) sengaja TIDAK diizinkan:
    akun Meter dipantulkan ke dashboard kWh Meter tepat setelah login.
    """

    ALLOWED_PREFIXES = (
        '/kwh-meter/',
        '/notifikasi/',
        '/maintenance/profile/',
    ) + PREFIX_UMUM

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and not request.user.is_superuser:
            try:
                role = request.user.profile.role
            except Exception:
                role = ''

            if role == 'meter':
                if not any(request.path.startswith(p) for p in self.ALLOWED_PREFIXES):
                    return redirect('kwh_meter:dashboard_aset')

        return self.get_response(request)


class KunciTulisMiddleware:
    """
    Role Management (UserProfile.KUNCI_TULIS_ROLE): boleh MELIHAT semua menu,
    tapi tidak boleh mengubah apa pun — tidak approve/TTD, tidak menambah,
    menyunting, atau menghapus peralatan maupun data lain.

    Ditegakkan di sini, bukan hanya di tiap view, karena banyak view tulis
    FASOP hanya dijaga @login_required (mis. maintenance_edit,
    maintenance_update_status, ba_create, mutasi spare part). Menambal satu
    per satu pasti ada yang terlewat; menolak di satu tempat membuat view
    tulis yang baru otomatis ikut terkunci tanpa perlu diingat.

    Dua aturan:

    1. Setiap permintaan dengan metode tidak aman (POST/PUT/PATCH/DELETE)
       ditolak 403, kecuali view di BOLEH_TULIS — semuanya urusan akun
       sendiri, bukan data operasional.
    2. GET ke HALAMAN_FORM ditolak 403. Isinya halaman form yang hanya
       dijaga login, supaya pengguna tidak sempat mengisi form panjang lalu
       baru ditolak saat menyimpan. Form yang sudah dijaga izin role
       (require_can_edit, can_manage, require_can_kelola_kwh, ...) tidak
       perlu didaftarkan — role Management memang tidak termasuk di sana.

    GET yang MENGUBAH data (device_delete, maintenance_delete, alat_delete,
    sparepart_delete) dijaga izin role di view-nya, dan Management tidak
    termasuk — lihat komentar di UserProfile.KUNCI_TULIS_ROLE.

    Memakai process_view (bukan __call__) karena butuh request.resolver_match
    untuk mencocokkan nama view, bukan potongan path.
    """

    METODE_AMAN = frozenset({'GET', 'HEAD', 'OPTIONS', 'TRACE'})

    # Nama view (dengan namespace bila ada) yang tetap boleh di-POST.
    BOLEH_TULIS = frozenset({
        'login',                     # ganti akun tanpa logout lebih dulu
        'logout',
        'force_change_password',     # wajib ganti password saat login pertama
        'pengumuman_tutup',          # menutup pop-up pengumuman (status sesi)
        'profile_view',              # nama tampilan & profil sendiri
        'notifikasi_read',           # menandai notifikasi sendiri dibaca
        'notifikasi_read_all',
        'streaming:heartbeat',       # tanda sedang menonton (hitung penonton)
    })

    # Halaman form yang hanya dijaga @login_required — ditolak sejak GET.
    HALAMAN_FORM = frozenset({
        'maintenance_add_device',
        'maintenance_edit',
        'ba_create',
        'ba_upload',
        'gudang:mutasi_create',
        'scada_av_upload',
    })

    PESAN = ('Akun Management hanya untuk melihat data — approval, tanda tangan, '
             'menambah, mengubah, dan menghapus data tidak diizinkan.')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or user.is_superuser:
            return None
        try:
            dikunci = user.profile.tulis_dikunci
        except Exception:
            return None
        if not dikunci:
            return None

        match = getattr(request, 'resolver_match', None)
        nama = match.view_name if match else ''
        if request.method not in self.METODE_AMAN:
            if nama in self.BOLEH_TULIS:
                return None
            return self._tolak(request)
        if nama in self.HALAMAN_FORM:
            return self._tolak(request)
        return None

    def _tolak(self, request):
        ingin_json = (
            '/api/' in request.path
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or 'application/json' in request.headers.get('Accept', '')
            or request.content_type == 'application/json'
        )
        if ingin_json:
            return JsonResponse({'ok': False, 'error': self.PESAN}, status=403)
        return render(request, '403.html', {'message': self.PESAN}, status=403)


class SingleSessionMiddleware:
    """
    Middleware single active session per user.
    Dikecualikan untuk role Operator, Opsis View, dan UP2D — akun-akun ini
    dipakai bersama di beberapa perangkat/layar monitoring sekaligus.
    Role Opsis (bisa input data HOP) TIDAK dikecualikan → sesi tunggal.
    """

    # Opsis View & UP2D dipakai bersama di banyak layar → multi-sesi.
    # Role Opsis (input data) sengaja TIDAK di sini → dibatasi sesi tunggal.
    MULTI_SESSION_ROLES = ('operator', 'opsis_view', 'up2d')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            path = request.path
            if path.startswith('/static/') or path.startswith('/media/'):
                return self.get_response(request)

            # Admin panel dikecualikan — Django admin merotasi session key setelah
            # password change (update_session_auth_hash), sehingga stored_key
            # tidak cocok dan menyebabkan admin ter-logout.
            if path.startswith('/secure-panel/'):
                return self.get_response(request)

            try:
                logout_url = reverse('logout')
                login_url  = reverse('login')
            except Exception:
                logout_url = '/logout/'
                login_url  = '/login/'

            if path not in (logout_url, login_url):
                try:
                    profile = request.user.profile
                    # ── Operator/Opsis/UP2D dikecualikan dari single-session ──
                    if profile.role in self.MULTI_SESSION_ROLES:
                        return self.get_response(request)

                    current_key = request.session.session_key or ''
                    stored_key  = profile.active_session_key or ''

                    if stored_key and current_key and stored_key != current_key:
                        logout(request)
                        # Halaman publik tetap tampil, sebagai pengunjung biasa
                        # (dengan tombol login), bukan dilempar ke form login.
                        if path.startswith(PREFIX_HALAMAN_PUBLIK):
                            return self.get_response(request)
                        return redirect(f"{login_url}?session_expired=1")
                except Exception:
                    pass

        return self.get_response(request)

