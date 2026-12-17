"""Tanda tangan digital pada dokumen formulir (LM SCADA, Point to Point SCADA).

Aturan siapa boleh menandatangani sebagai apa, dan pengambilan gambar tanda
tangan dari Profil (``UserProfile.signature``) — dipakai bersama oleh semua
dokumen supaya aturannya tidak disalin per app.

Gambar tanda tangan DISALIN ke dokumen saat ditandatangani (data URI PNG yang
sudah diperkecil), bukan dirujuk ke berkas Profil. Dokumen yang sudah
ditandatangani karena itu tidak ikut berubah kalau pemiliknya kelak mengganti
atau menghapus tanda tangan di Profil, dan halaman lihat tidak perlu membuka
alamat berkas Profil siapa pun.
"""
import base64
import io

# Peran penanda tangan → role UserProfile yang boleh (superuser selalu boleh).
# Management sengaja tidak pernah ada di sini — role itu lihat-saja.
ROLE_TTD = {
    'engineer': ('technician',),
    'am': ('asisten_manager',),
}

FORMAT_GAMBAR = ('PNG', 'JPEG', 'MPO', 'WEBP', 'GIF')
UKURAN_MAKS = (600, 240)  # px — cukup tajam untuk cetak kotak tanda tangan ±5 cm


class TtdTidakSiap(Exception):
    """Pengguna belum bisa menandatangani; pesannya ditampilkan apa adanya."""


def _role(user):
    try:
        return user.profile.role
    except Exception:
        return ''


def bisa_ttd(user, peran):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return _role(user) in ROLE_TTD.get(peran, ())


def nama_ttd(user):
    """Nama di bawah tanda tangan: alias Profil > nama lengkap > username."""
    if not user:
        return ''
    try:
        return user.profile.get_display_name()
    except Exception:
        return user.get_full_name() or user.username


def gambar_ttd(user):
    """Data URI PNG tanda tangan Profil pengguna, diperkecil. TtdTidakSiap bila tidak ada."""
    from PIL import Image, ImageOps

    try:
        berkas = user.profile.signature
    except Exception:
        berkas = None
    if not berkas:
        raise TtdTidakSiap('Anda belum mengunggah gambar tanda tangan. Unggah dulu di halaman Profil, '
                           'lalu tandatangani lagi.')
    try:
        with berkas.open('rb') as f:
            img = Image.open(f)
            if img.format not in FORMAT_GAMBAR:
                raise TtdTidakSiap(f'Gambar tanda tangan di Profil berformat {img.format}; '
                                   'unggah ulang sebagai PNG atau JPG.')
            img.load()
    except TtdTidakSiap:
        raise
    except Exception:
        raise TtdTidakSiap('Gambar tanda tangan di Profil tidak bisa dibaca — unggah ulang di halaman Profil.')
    img = ImageOps.exif_transpose(img)
    if img.mode not in ('RGBA', 'RGB', 'LA', 'L'):
        img = img.convert('RGBA')
    img.thumbnail(UKURAN_MAKS)
    buf = io.BytesIO()
    img.save(buf, 'PNG', optimize=True)
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


# ── Slot tanda tangan pada model dokumen ─────────────────────────────────────
#
# Model dokumen menyimpan satu slot per peran dengan empat field berawalan sama:
#   ttd_<slot> (FK User), ttd_<slot>_nama, ttd_<slot>_gambar (data URI), ttd_<slot>_at
# Helper di bawah membaca/mengisi slot berdasarkan awalan itu saja.

def field_ttd(slot):
    """Nama keempat field satu slot (untuk update_fields). Field-nya sendiri
    ditulis eksplisit di tiap model supaya migrasinya mudah dibaca."""
    return [f'ttd_{slot}', f'ttd_{slot}_nama', f'ttd_{slot}_gambar', f'ttd_{slot}_at']


def slot(obj, nama_slot, label, keterangan=''):
    """Isi satu slot untuk template: dict ada/nama/gambar/waktu/label."""
    waktu = getattr(obj, f'ttd_{nama_slot}_at')
    return {
        'slot': nama_slot,
        'label': label,
        'keterangan': keterangan,
        'ada': waktu is not None,
        'user_id': getattr(obj, f'ttd_{nama_slot}_id'),
        'nama': getattr(obj, f'ttd_{nama_slot}_nama') if waktu else '',
        'gambar': getattr(obj, f'ttd_{nama_slot}_gambar') if waktu else '',
        'waktu': waktu,
    }


def isi_slot(obj, nama_slot, user, waktu):
    """Tandatangani: salin nama + gambar Profil ke dokumen. TtdTidakSiap bila belum bisa."""
    gambar = gambar_ttd(user)
    setattr(obj, f'ttd_{nama_slot}', user)
    setattr(obj, f'ttd_{nama_slot}_nama', nama_ttd(user)[:150])
    setattr(obj, f'ttd_{nama_slot}_gambar', gambar)
    setattr(obj, f'ttd_{nama_slot}_at', waktu)
    return field_ttd(nama_slot)


def kosongkan_slot(obj, nama_slot):
    setattr(obj, f'ttd_{nama_slot}', None)
    setattr(obj, f'ttd_{nama_slot}_nama', '')
    setattr(obj, f'ttd_{nama_slot}_gambar', '')
    setattr(obj, f'ttd_{nama_slot}_at', None)
    return field_ttd(nama_slot)
