"""
devices/permissions.py — Helper terpusat permission checking.
"""
from functools import wraps


def _forbidden(request, message='Anda tidak memiliki akses untuk melakukan tindakan ini.'):
    from django.shortcuts import render
    return render(request, '403.html', {'message': message}, status=403)


def get_profile(user):
    try:
        return user.profile
    except Exception:
        return None


def can_delete(user):
    """Hanya superuser -- hapus PERMANEN (fiber optic, foto lapangan, icon, dst)."""
    return user.is_superuser


def can_soft_delete(user):
    """
    Superuser & Teknisi -- soft-delete saja (Peralatan, Pemeliharaan, Eviden
    Tambahan perangkat): baris ditandai is_deleted=True, tetap ada di
    database dan bisa dipulihkan dari site admin. Untuk hapus permanen (tidak bisa dipulihkan) tetap pakai
    can_delete (superuser only). Aturan rolenya hidup di
    UserProfile.bisa_soft_delete -- jangan menuliskan ulang di sini.
    """
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_soft_delete if p else False


def can_edit(user):
    """Superuser, AM, Technician — bukan Viewer."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.can_edit if p else False


def can_lihat_peralatan(user):
    """Boleh membuka Detail Perangkat (role yang tidak dibatasi middleware)."""
    if not user.is_authenticated:
        return False
    p = get_profile(user)
    return p.bisa_lihat_peralatan if p else True


def can_isi_asesmen(user):
    """Boleh mengisi Asesmen Optik — vendor, teknisi, AM, superuser."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_isi_asesmen if p else False


def is_vendor(user):
    p = get_profile(user)
    return bool(p and p.is_vendor)


def is_meter(user):
    if user.is_superuser:
        return False
    p = get_profile(user)
    return bool(p and p.is_meter)


def can_kelola_kwh(user):
    """kWh Meter (app kwh_meter) — superuser, Teknisi, Meter. Aturannya di
    UserProfile.bisa_kelola_kwh; jangan menuliskan ulang tuple role di sini."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_kelola_kwh if p else False


def can_lihat_kwh(user):
    """Membuka dashboard/daftar/detail kWh Meter — pengelola + Management.
    Aturannya di UserProfile.bisa_lihat_kwh."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_lihat_kwh if p else False


def can_manage_lokasi(user):
    """Superuser dan AM."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.can_manage_lokasi if p else False


def tulis_dikunci(user):
    """Semua aksi tulis akun ini ditolak KunciTulisMiddleware (role Management).
    Aturannya di UserProfile.tulis_dikunci / KUNCI_TULIS_ROLE."""
    if user.is_superuser:
        return False
    p = get_profile(user)
    return bool(p and p.tulis_dikunci)


def can_lihat_semua(user):
    """
    Boleh MEMBUKA halaman informasi yang biasanya dibatasi role (Approval,
    Form Offline, Galeri Foto, Inspeksi, ...) — superuser dan Management.
    Ini izin melihat, bukan izin bertindak: setiap tombol aksi di halaman itu
    tetap dijaga izinnya sendiri. Aturannya di UserProfile.bisa_lihat_semua.
    """
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_lihat_semua if p else False


def is_viewer_only(user):
    """Akun lihat-saja: Viewer dan Management (UserProfile.hanya_lihat)."""
    if user.is_superuser:
        return False
    p = get_profile(user)
    return p.hanya_lihat if p else False


def is_operator(user):
    if user.is_superuser:
        return False
    p = get_profile(user)
    return p.is_operator if p else False


def is_dispatcher(user):
    if user.is_superuser:
        return False
    p = get_profile(user)
    return p.is_dispatcher if p else False


# ── OPSIS ─────────────────────────────────────────────────────────────
# Pembungkus properti UserProfile (devices.models) supaya view tidak perlu
# menangani sendiri kasus user tanpa profile. Aturan role-nya HANYA ada di
# model — jangan menuliskan ulang tuple role di sini atau di view.

def can_view_opsis(user):
    """Halaman OPSIS terbatas: Respons Pembangkit & Logsheet."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_lihat_opsis if p else False


def can_write_opsis(user):
    """Input HOP, penanda 'data tidak sesuai', mode Atur Peta."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_tulis_opsis if p else False


def can_edit_ews(user):
    """Sunting ambang setting rele di EWS Defense Scheme."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return p.bisa_sunting_ews if p else False


def require_can_edit(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_edit(request.user):
            return _forbidden(request, 'Akun Viewer tidak bisa melakukan perubahan data.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_isi_asesmen(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_isi_asesmen(request.user):
            return _forbidden(request, 'Akun Anda tidak berhak mengisi Asesmen Optik.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_delete(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_delete(request.user):
            return _forbidden(request, 'Hanya Administrator yang bisa menghapus data.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_soft_delete(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_soft_delete(request.user):
            return _forbidden(request, 'Anda tidak memiliki akses untuk menghapus data ini.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_kelola_kwh(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_kelola_kwh(request.user):
            return _forbidden(request, 'Halaman kWh Meter hanya untuk role Meter, Teknisi, dan Administrator.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_lihat_kwh(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_lihat_kwh(request.user):
            return _forbidden(request, 'Halaman kWh Meter hanya untuk role Meter, Teknisi, Management, dan Administrator.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_edit_atau_lihat_semua(view_func):
    """Halaman yang isinya boleh DILIHAT Management, sementara aksinya tetap
    hanya untuk yang can_edit (mis. Galeri Foto Lapangan). Tombol aksi di
    templatenya wajib dijaga user_can_edit."""
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not (can_edit(request.user) or can_lihat_semua(request.user)):
            return _forbidden(request, 'Akun Viewer tidak bisa membuka halaman ini.')
        return view_func(request, *args, **kwargs)
    return wrapper


def require_can_manage_lokasi(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_manage_lokasi(request.user):
            return _forbidden(request, 'Hanya Asisten Manager yang bisa mengelola lokasi.')
        return view_func(request, *args, **kwargs)
    return wrapper
