"""Point to Point SCADA — commissioning P2P per gardu induk.

Aturan formulir (kolom, point baku, validasi) hidup di p2p/formulir.py dan
format Excel di p2p/ekspor.py; view di sini hanya menjaga akses, membaca
request, dan memilih template.

Akses:
- lihat, ekspor Excel              → semua yang login (Management/Viewer lihat-saja)
- buat P2P, tambah & isi lembar    → can_edit (Teknisi, AM, superuser)
- hapus P2P / lembar               → can_soft_delete (Teknisi, superuser) — soft
  delete, dipulihkan dari Admin → Point to Point SCADA.
"""
import json
import re
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_POST

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices import ttd
from devices.permissions import (can_edit, can_soft_delete, require_can_edit,
                                 require_can_soft_delete)

from fasop.pdf import data_uri_static, respons_pdf

from . import ekspor, formulir
from .forms import LembarBaruForm, P2PForm
from .models import LembarP2P, P2P

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PESAN_TERKUNCI = ('P2P ini sudah ditandatangani Pengawas UP2B Sistem Makassar, jadi datanya dan semua '
                  'lembarnya terkunci. Batalkan TTD-nya dulu di halaman P2P untuk mengubahnya.')


def _tolak_terkunci(request, p, ke=None):
    messages.warning(request, PESAN_TERKUNCI)
    return redirect(ke or reverse('p2p_detail', kwargs={'pk': p.pk}))


def _izin_ttd(user, p):
    return {
        'ttd': ttd.bisa_ttd(user, 'engineer') and not p.terkunci,
        'batal': p.terkunci and (user.is_superuser or user.pk == p.ttd_pengawas_id),
    }


def _punya_ttd_profil(user):
    try:
        return bool(user.profile.signature)
    except Exception:
        return False


def _p2p(pk):
    return get_object_or_404(P2P.objects.select_related('lokasi'), pk=pk, is_deleted=False)


def _lembar(pk):
    return get_object_or_404(LembarP2P.objects.select_related('p2p', 'p2p__lokasi'),
                             pk=pk, is_deleted=False, p2p__is_deleted=False)


def _lembar_aktif(p2p):
    return list(p2p.lembar.filter(is_deleted=False).select_related('updated_by'))


def _nama_user(user):
    if not user:
        return '—'
    return user.get_full_name() or user.username


def _log(request, aksi, obj, detail=''):
    if isinstance(obj, LembarP2P):
        log_action(request, aksi, 'p2p', 'LembarP2P', obj.pk,
                   f'{obj.p2p.nomor} — {obj.judul_pendek}', detail)
    else:
        log_action(request, aksi, 'p2p', 'P2P', obj.pk, f'{obj.nomor} — {obj.nama_gi}', detail)


def _ringkas_teks(r):
    return f'{r["total"]} point — {r["ok"]} OK, {r["nok"]} NOK, {r["belum"]} belum'


def _buat_lembar(p2p, jenis_list, nama_bay, isi_baku, user):
    urutan = (p2p.lembar.aggregate(m=Max('urutan'))['m'] or 0) + 1
    dibuat = []
    for i, jenis in enumerate(jenis_list):
        dibuat.append(LembarP2P.objects.create(
            p2p=p2p, jenis=jenis, nama_bay=nama_bay, urutan=urutan + i,
            data=formulir.data_baku(jenis, nama_bay) if isi_baku else formulir.data_kosong(),
            created_by=user, updated_by=user))
    return dibuat


# ── P2P ──────────────────────────────────────────────────────────────────────

@login_required
def p2p_list(request):
    q = request.GET.get('q', '').strip()
    qs = (P2P.objects.filter(is_deleted=False)
          .defer('ttd_pengawas_gambar')
          .select_related('lokasi', 'updated_by')
          .annotate(n_lembar=Count('lembar', filter=Q(lembar__is_deleted=False)))
          .order_by('-tanggal', '-id'))
    if q:
        qs = qs.filter(Q(nomor__icontains=q) | Q(nama_gi__icontains=q) |
                       Q(lokasi__nama__icontains=q) | Q(pekerjaan__icontains=q) |
                       Q(pelaksana_instansi__icontains=q) |
                       Q(lembar__nama_bay__icontains=q, lembar__is_deleted=False)).distinct()
    halaman = Paginator(qs, 30).get_page(request.GET.get('hal'))
    return render(request, 'p2p/list.html', {
        'halaman': halaman,
        'q': q,
        'bisa_ubah': can_edit(request.user),
    })


@login_required
@require_can_edit
def p2p_baru(request):
    form = P2PForm(request.POST or None, initial={'tanggal': timezone.localdate()})
    form_lembar = LembarBaruForm(request.POST or None, prefix='lembar')
    if request.method == 'POST' and form.is_valid() and form_lembar.is_valid():
        with transaction.atomic():
            p = form.save(commit=False)
            p.created_by = p.updated_by = request.user
            p.save()
            d = form_lembar.cleaned_data
            dibuat = _buat_lembar(p, d['jenis'], d['nama_bay'], d['isi_baku'], request.user)
        _log(request, AuditLog.CREATE, p,
             f'{len(dibuat)} lembar: ' + ', '.join(l.judul_pendek for l in dibuat))
        messages.success(request, f'P2P {p.nomor} dibuat untuk {p.nama_gi}. '
                                  f'Buka lembarnya untuk mulai mengisi.')
        return redirect('p2p_detail', pk=p.pk)
    return render(request, 'p2p/form.html', {
        'form': form,
        'form_lembar': form_lembar,
        'jenis_list': list(formulir.JENIS.values()),
        'judul': 'P2P Baru',
    })


@login_required
def p2p_detail(request, pk):
    p = _p2p(pk)
    lembar = _lembar_aktif(p)
    for l in lembar:
        l.r = l.ringkas()
    total = {k: sum(l.r[k] for l in lembar) for k in ('total', 'ok', 'nok', 'belum')}
    return render(request, 'p2p/detail.html', {
        'p': p,
        'tanggal_panjang': ekspor.tanggal_panjang(p.tanggal),
        'lembar': lembar,
        'total': total,
        'form_lembar': LembarBaruForm(prefix='lembar'),
        'jenis_list': list(formulir.JENIS.values()),
        'bisa_ubah': can_edit(request.user) and not p.terkunci,
        'bisa_hapus': can_soft_delete(request.user) and not p.terkunci,
        'izin_ttd': _izin_ttd(request.user, p),
        'punya_ttd_profil': _punya_ttd_profil(request.user),
    })


@login_required
@require_can_edit
def p2p_ubah(request, pk):
    p = _p2p(pk)
    if p.terkunci:
        return _tolak_terkunci(request, p)
    form = P2PForm(request.POST or None, instance=p)
    if request.method == 'POST' and form.is_valid():
        if form.has_changed():
            p = form.save(commit=False)
            p.updated_by = request.user
            with transaction.atomic():
                if P2P.objects.select_for_update().get(pk=p.pk).terkunci:
                    return _tolak_terkunci(request, p)
                p.save()
            _log(request, AuditLog.UPDATE, p, 'Diubah: ' + ', '.join(
                str(form.fields[f].label) for f in form.changed_data))
            messages.success(request, 'Data P2P disimpan.')
        else:
            messages.info(request, 'Tidak ada perubahan.')
        return redirect('p2p_detail', pk=p.pk)
    return render(request, 'p2p/form.html', {'form': form, 'p': p, 'judul': f'Ubah {p.nomor}'})


@login_required
@require_can_soft_delete
@require_POST
def p2p_hapus(request, pk):
    p = _p2p(pk)
    if p.terkunci:
        messages.error(request, 'P2P yang sudah ditandatangani tidak bisa dihapus. Batalkan TTD-nya dulu.')
        return redirect('p2p_detail', pk=p.pk)
    p.is_deleted = True
    p.deleted_by = request.user
    p.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, p, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'P2P {p.nomor} dihapus. Administrator bisa memulihkannya dari '
                              f'Admin → Point to Point SCADA.')
    return redirect('p2p_list')


def _nama_berkas(p, akhiran='', ext='xlsx'):
    dasar = re.sub(r'[^\w\- ]+', '', f'P2P {p.nama_gi} {akhiran}').strip()
    return f'{re.sub(r" +", " ", dasar)[:80]} {p.tanggal:%Y-%m-%d}.{ext}'


def _respons_excel(isi, nama):
    resp = HttpResponse(isi, content_type=XLSX)
    resp['Content-Disposition'] = content_disposition_header(True, nama)
    return resp


@login_required
def p2p_ekspor(request, pk):
    p = _p2p(pk)
    lembar = _lembar_aktif(p)
    if not lembar:
        messages.warning(request, 'P2P ini belum punya lembar untuk diekspor.')
        return redirect('p2p_detail', pk=p.pk)
    return _respons_excel(ekspor.tulis_excel(p, lembar), _nama_berkas(p))


# ── Lembar ───────────────────────────────────────────────────────────────────

@login_required
@require_can_edit
@require_POST
def lembar_tambah(request, pk):
    p = _p2p(pk)
    if p.terkunci:
        return _tolak_terkunci(request, p)
    form = LembarBaruForm(request.POST, prefix='lembar')
    if not form.is_valid():
        messages.error(request, 'Pilih minimal satu formulir.')
        return redirect('p2p_detail', pk=p.pk)
    d = form.cleaned_data
    dibuat = _buat_lembar(p, d['jenis'], d['nama_bay'], d['isi_baku'], request.user)
    for l in dibuat:
        _log(request, AuditLog.CREATE, l, 'Lembar ditambahkan')
    if len(dibuat) == 1:
        messages.success(request, f'Lembar {dibuat[0].judul_pendek} ditambahkan.')
        return redirect('p2p_lembar_ubah', pk=dibuat[0].pk)
    messages.success(request, f'{len(dibuat)} lembar ditambahkan: '
                              + ', '.join(l.judul_pendek for l in dibuat) + '.')
    return redirect('p2p_detail', pk=p.pk)


@login_required
def lembar_detail(request, pk):
    l = _lembar(pk)
    return render(request, 'p2p/lembar_detail.html', {
        **_konteks_lembar(l),
        'r': l.ringkas(),
        'bisa_ubah': can_edit(request.user) and not l.p2p.terkunci,
        'bisa_hapus': can_soft_delete(request.user) and not l.p2p.terkunci,
    })


def _konteks_lembar(l):
    """Isi kertas satu lembar — dipakai halaman lihat dan PDF."""
    data = l.data or formulir.data_kosong()
    return {
        'l': l,
        'p': l.p2p,
        'j': l.spek,
        'titik': formulir.baris_tampilan(l.jenis, data),
        'jumlah_baris': formulir.jumlah_baris(data),
        'tanggal_panjang': ekspor.tanggal_panjang(l.tanggal_uji),
    }


def _meta_lembar(payload):
    """nama_bay / tanggal / catatan dari payload editor."""
    bay = formulir.teks(payload.get('nama_bay'), 'Bay', 100)
    catatan = payload.get('catatan') or ''
    if not isinstance(catatan, str):
        raise formulir.DataTidakValid('Catatan tidak dikenali.')
    catatan = catatan.strip()
    if len(catatan) > formulir.MAKS_CATATAN:
        raise formulir.DataTidakValid(f'Catatan maksimal {formulir.MAKS_CATATAN} karakter.')
    tgl = payload.get('tanggal') or None
    if tgl is not None:
        try:
            tgl = date.fromisoformat(str(tgl))
        except ValueError:
            raise formulir.DataTidakValid('Tanggal uji tidak dikenali.')
    return {'nama_bay': bay, 'catatan': catatan, 'tanggal': tgl}


@login_required
@require_can_edit
def lembar_ubah(request, pk):
    l = _lembar(pk)

    if request.method == 'POST':
        if l.p2p.terkunci:     # sebelum validasi: isian apa pun tidak akan tersimpan
            return JsonResponse({'ok': False, 'terkunci': True, 'error': PESAN_TERKUNCI}, status=409)
        try:
            payload = json.loads(request.body or b'{}')
            if not isinstance(payload, dict):
                raise ValueError
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Data yang dikirim tidak bisa dibaca.'},
                                status=400)
        versi = payload.get('versi')
        try:
            if not isinstance(versi, int) or isinstance(versi, bool):
                raise formulir.DataTidakValid('Versi lembar tidak dikirim — muat ulang halaman.')
            meta = _meta_lembar(payload)
            data = formulir.bersihkan_data(l.jenis, payload.get('data'))
        except formulir.DataTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)

        with transaction.atomic():
            # Baris P2P dikunci lebih dulu: TTD yang masuk bersamaan menunggu simpan ini.
            if P2P.objects.select_for_update().get(pk=l.p2p_id).terkunci:
                return JsonResponse({'ok': False, 'terkunci': True, 'error': PESAN_TERKUNCI}, status=409)
            l = LembarP2P.objects.select_for_update().select_related('p2p').get(pk=l.pk)
            if l.versi != versi:
                return JsonResponse({'ok': False, 'bentrok': True, 'error': (
                    f'Lembar ini sudah disimpan {_nama_user(l.updated_by)} pukul '
                    f'{timezone.localtime(l.updated_at):%H:%M} setelah halaman ini dibuka. '
                    f'Isian Anda BELUM tersimpan — salin bagian yang Anda ubah, lalu muat ulang '
                    f'halaman untuk melihat versi terbaru.')}, status=409)
            berubah = (data != l.data or meta['nama_bay'] != l.nama_bay
                       or meta['catatan'] != l.catatan or meta['tanggal'] != l.tanggal)
            if berubah:
                l.data = data
                l.nama_bay, l.catatan, l.tanggal = meta['nama_bay'], meta['catatan'], meta['tanggal']
                l.versi += 1
                l.updated_by = request.user
                l.save()
        ringkas = _ringkas_teks(l.ringkas())
        if berubah:
            _log(request, AuditLog.UPDATE, l, f'Versi {l.versi}: {ringkas}')
        # "Simpan" tetap di halaman isian (tetap=True) — pesannya ditampilkan
        # editor sendiri; hanya "Simpan & Selesai" yang pindah halaman.
        if not payload.get('tetap'):
            if berubah:
                messages.success(request, f'Lembar {l.judul_pendek} tersimpan — {ringkas}.')
            else:
                messages.info(request, 'Tidak ada perubahan.')
        return JsonResponse({'ok': True, 'versi': l.versi, 'berubah': berubah, 'ringkas': ringkas,
                             'url': reverse('p2p_lembar_detail', kwargs={'pk': l.pk})})

    if l.p2p.terkunci:
        return _tolak_terkunci(request, l.p2p, reverse('p2p_lembar_detail', kwargs={'pk': l.pk}))
    j = l.spek
    return render(request, 'p2p/lembar_ubah.html', {
        'l': l,
        'p': l.p2p,
        'j': j,
        'data_editor': {
            'versi': l.versi,
            'nama_bay': l.nama_bay,
            'tanggal': l.tanggal.isoformat() if l.tanggal else '',
            'catatan': l.catatan,
            'data': l.data or formulir.data_kosong(),
            'nama_gi': l.p2p.nama_gi,
            'hasil_per': j.hasil_per,
            'kolom': [{'kunci': k.kunci, 'label': k.label, 'tingkat': k.tingkat, 'tipe': k.tipe,
                       'lebar': k.lebar, 'pilihan': k.pilihan, 'gabung_sama': k.gabung_sama}
                      for k in j.kolom],
            'kepala': [[{'label': lb, 'colspan': c, 'rowspan': r} for lb, c, r in baris]
                       for baris in j.kepala_web],
            'preset': [{'kode': pr.kode, 'nama': pr.nama, 'langkah': list(pr.langkah)}
                       for pr in j.preset],
            'titik_baku': [{'nama': n, 'bay': b or '', 'preset': pr} for n, b, pr in j.titik_baku],
            'field_titik': j.field_titik,
            'field_langkah': j.field_langkah,
            'maks_titik': formulir.MAKS_TITIK,
            'maks_langkah': formulir.MAKS_LANGKAH,
        },
    })


@login_required
def lembar_ekspor(request, pk):
    l = _lembar(pk)
    return _respons_excel(ekspor.tulis_excel(l.p2p, [l]), _nama_berkas(l.p2p, l.judul_pendek))


@login_required
@require_can_soft_delete
@require_POST
def lembar_hapus(request, pk):
    l = _lembar(pk)
    if l.p2p.terkunci:
        messages.error(request, 'Lembar dari P2P yang sudah ditandatangani tidak bisa dihapus. '
                                'Batalkan TTD-nya dulu.')
        return redirect('p2p_lembar_detail', pk=l.pk)
    l.is_deleted = True
    l.deleted_by = request.user
    l.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, l, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'Lembar {l.judul_pendek} dihapus. Administrator bisa memulihkannya '
                              f'dari Admin → Lembar P2P.')
    return redirect('p2p_detail', pk=l.p2p.pk)


# ── Tanda tangan Pengawas UP2B ───────────────────────────────────────────────

@login_required
@require_POST
def p2p_ttd(request, pk):
    """Engineer UP2B menandatangani kolom Pengawas UP2B Sistem Makassar."""
    if not ttd.bisa_ttd(request.user, 'engineer'):
        raise PermissionDenied
    p = _p2p(pk)
    with transaction.atomic():
        p = P2P.objects.select_for_update().get(pk=p.pk)
        if p.terkunci:
            messages.info(request, f'P2P ini sudah ditandatangani {p.ttd_pengawas_nama}.')
            return redirect('p2p_detail', pk=p.pk)
        if not p.lembar.filter(is_deleted=False).exists():
            messages.error(request, 'P2P ini belum punya lembar — tambahkan dan isi dulu sebelum ditandatangani.')
            return redirect('p2p_detail', pk=p.pk)
        try:
            field = ttd.isi_slot(p, 'pengawas', request.user, timezone.now())
        except ttd.TtdTidakSiap as e:
            messages.error(request, str(e))
            return redirect('p2p_detail', pk=p.pk)
        p.save(update_fields=field + ['updated_at'])
    _log(request, AuditLog.UPDATE, p, f'TTD Pengawas UP2B oleh {p.ttd_pengawas_nama}')
    messages.success(request, 'P2P ditandatangani sebagai Pengawas UP2B Sistem Makassar. Data P2P dan '
                              'semua lembarnya terkunci sampai TTD dibatalkan.')
    return redirect('p2p_detail', pk=p.pk)


@login_required
@require_POST
def p2p_ttd_batal(request, pk):
    p = _p2p(pk)
    with transaction.atomic():
        p = P2P.objects.select_for_update().get(pk=p.pk)
        if not _izin_ttd(request.user, p)['batal']:
            raise PermissionDenied
        nama = p.ttd_pengawas_nama
        p.save(update_fields=ttd.kosongkan_slot(p, 'pengawas') + ['updated_at'])
    _log(request, AuditLog.UPDATE, p, f'TTD Pengawas UP2B ({nama}) dibatalkan oleh {_nama_user(request.user)}')
    messages.success(request, f'TTD Pengawas UP2B ({nama}) dibatalkan. P2P bisa diubah lagi.')
    return redirect('p2p_detail', pk=p.pk)


# ── PDF ──────────────────────────────────────────────────────────────────────

def _respons_pdf(p, lembar, nama):
    return respons_pdf('p2p/pdf/p2p.html', {
        'p': p,
        'daftar': [_konteks_lembar(l) for l in lembar],
        'logo_data': data_uri_static('img/pln_logo_conv.png'),
    }, nama)


@login_required
def p2p_pdf(request, pk):
    p = _p2p(pk)
    lembar = _lembar_aktif(p)
    if not lembar:
        messages.warning(request, 'P2P ini belum punya lembar untuk dicetak.')
        return redirect('p2p_detail', pk=p.pk)
    return _respons_pdf(p, lembar, _nama_berkas(p, ext='pdf'))


@login_required
def lembar_pdf(request, pk):
    l = _lembar(pk)
    return _respons_pdf(l.p2p, [l], _nama_berkas(l.p2p, l.judul_pendek, ext='pdf'))
