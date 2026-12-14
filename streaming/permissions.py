"""streaming/permissions.py — role checks khusus fitur Live Streaming.

Menu Live Streaming hanya untuk Teknisi & Asisten Manager. Semua Teknisi
boleh memulai siaran; hanya Asisten Manager yang bisa menjadi Pengawas
(satu-satunya role dengan komunikasi 2 arah ke teknisi yang live).
"""
from functools import wraps

from django.shortcuts import render


def _forbidden(request, message='Anda tidak memiliki akses untuk fitur Live Streaming.'):
    return render(request, '403.html', {'message': message}, status=403)


def get_profile(user):
    try:
        return user.profile
    except Exception:
        return None


def can_access_streaming(user):
    """
    Teknisi & Asisten Manager (+ superuser) bisa buka menu Live Streaming.
    Management ikut, tapi hanya sebagai PENONTON: memulai siaran
    (can_start_stream), menjadi Pengawas (can_join_as_pengawas), dan
    sinkron kamera (can_manage_ezviz) sengaja tidak memasukkannya.
    """
    if user.is_superuser:
        return True
    p = get_profile(user)
    return bool(p and p.role in ('technician', 'asisten_manager', 'management'))


def can_start_stream(user):
    """Semua Teknisi bisa memulai live streaming."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return bool(p and p.is_technician)


def can_join_as_pengawas(user):
    """Hanya Asisten Manager yang bisa jadi Pengawas (talkback 2 arah)."""
    if user.is_superuser:
        return True
    p = get_profile(user)
    return bool(p and p.is_asisten_manager)


def can_manage_ezviz(user):
    """
    Siapa yang boleh menyinkronkan daftar kamera dari akun Ezviz.

    Sengaja lebih sempit daripada can_start_stream: sinkronisasi menyentuh
    master data (membuat baris KameraEzviz untuk SELURUH akun Ezviz), bukan
    sekadar memulai satu sesi. Teknisi tetap bisa memakai kamera yang sudah
    terdaftar, cuma tidak menambah/menandai yang hilang.
    """
    if user.is_superuser:
        return True
    p = get_profile(user)
    return bool(p and p.is_asisten_manager)


def require_streaming_access(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not can_access_streaming(request.user):
            return _forbidden(request)
        return view_func(request, *args, **kwargs)
    return wrapper
