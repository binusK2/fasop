"""LM SCADA — Lead Measure (LM BASIC) per gardu induk + Corrective LM per sinyal.

Aturan formulir (sel, item periksa, kesimpulan, validasi) hidup di
lm_scada/formulir.py dan format Excel di lm_scada/ekspor.py; view di sini hanya
menjaga akses, membaca request, dan memilih template.

Akses (sama dengan Point to Point SCADA):
- lihat, ekspor Excel                     → semua yang login
- buat LM, isi LM BASIC, corrective       → can_edit (Teknisi, AM, superuser)
- hapus LM / corrective                   → can_soft_delete (Teknisi, superuser),
  soft delete — dipulihkan dari Admin → Lead Measure SCADA.
- TTD Engineer UP2B → Teknisi (+superuser); TTD AM → Asisten Manager (+superuser),
  hanya setelah Engineer (devices/ttd.py). Selama ada TTD, LM dan semua
  corrective-nya terkunci: ubah, isi, tambah, dan hapus ditolak sampai TTD dibatalkan.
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
from fasop.pdf import respons_pdf

from . import ekspor, formulir
from .forms import KorektifBaruForm, LeadMeasureForm
from .models import CorrectiveLM, LeadMeasure

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PESAN_TERKUNCI = ('Lead Measure ini sudah ditandatangani, jadi isinya terkunci. Batalkan TTD-nya dulu '
                  'di halaman Lead Measure untuk mengubahnya.')


def _lm(pk):
    return get_object_or_404(LeadMeasure.objects.select_related('lokasi'), pk=pk, is_deleted=False)


def _korektif(pk):
    return get_object_or_404(CorrectiveLM.objects.select_related('lm', 'lm__lokasi'),
                             pk=pk, is_deleted=False, lm__is_deleted=False)


def _korektif_aktif(lm):
    return list(lm.korektif.filter(is_deleted=False).select_related('updated_by'))


def _nama_user(user):
    if not user:
        return '—'
    return user.get_full_name() or user.username


def _log(request, aksi, obj, detail=''):
    if isinstance(obj, CorrectiveLM):
        log_action(request, aksi, 'lm_scada', 'CorrectiveLM', obj.pk,
                   f'{obj.lm.nomor} — {obj.judul_pendek}', detail)
    else:
        log_action(request, aksi, 'lm_scada', 'LeadMeasure', obj.pk, f'{obj.nomor} — {obj.nama_gi}', detail)


def _teks_lm(r):
    return (f'{r["bay"]} bay — {r["sesuai"]} sesuai, {r["tidak"]} tidak sesuai, '
            f'{r["kosong"]} belum diisi ({r["kesimpulan"]})')


def _teks_korektif(r):
    return f'{r["item"]} item — {r["ok"]} OK, {r["nok"]} NOK, {r["belum"]} belum ({r["capaian"]}%)'


def _baca_json(request):
    try:
        payload = json.loads(request.body or b'{}')
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise formulir.DataTidakValid('Data yang dikirim tidak bisa dibaca.')
    versi = payload.get('versi')
    if not isinstance(versi, int) or isinstance(versi, bool):
        raise formulir.DataTidakValid('Versi formulir tidak dikirim — muat ulang halaman.')
    return payload


def _bentrok(obj):
    return JsonResponse({'ok': False, 'bentrok': True, 'error': (
        f'Formulir ini sudah disimpan {_nama_user(obj.updated_by)} pukul '
        f'{timezone.localtime(obj.updated_at):%H:%M} setelah halaman ini dibuka. '
        f'Isian Anda BELUM tersimpan — salin bagian yang Anda ubah, lalu muat ulang '
        f'halaman untuk melihat versi terbaru.')}, status=409)


def _respons_excel(isi, nama):
    resp = HttpResponse(isi, content_type=XLSX)
    resp['Content-Disposition'] = content_disposition_header(True, nama)
    return resp


def _nama_berkas(lm, akhiran='', ext='xlsx'):
    dasar = re.sub(r'[^\w\- ]+', '', f'LM {lm.nama_gi} {akhiran}').strip()
    return f'{re.sub(r" +", " ", dasar)[:80]} {lm.tanggal:%Y-%m-%d}.{ext}'


def _terkunci_json():
    return JsonResponse({'ok': False, 'terkunci': True, 'error': PESAN_TERKUNCI}, status=409)


def _tolak_terkunci(request, lm, ke=None):
    """Halaman ubah dibuka padahal LM terkunci → kembali ke halaman lihat."""
    messages.warning(request, PESAN_TERKUNCI)
    return redirect(ke or reverse('lm_detail', kwargs={'pk': lm.pk}))


def _izin_ttd(user, lm):
    """Tombol TTD/batal mana yang boleh tampil & dipakai user ini."""
    ada_bay = bool(lm.nama_bay)
    return {
        'ttd_engineer': (ttd.bisa_ttd(user, 'engineer') and not lm.ttd_engineer_at and not lm.ttd_am_at
                         and ada_bay),
        'ttd_am': ttd.bisa_ttd(user, 'am') and bool(lm.ttd_engineer_at) and not lm.ttd_am_at,
        'batal_am': bool(lm.ttd_am_at) and (user.is_superuser or user.pk == lm.ttd_am_id),
        # Engineer membatalkan miliknya; AM boleh mengembalikannya untuk diperbaiki.
        'batal_engineer': (bool(lm.ttd_engineer_at) and not lm.ttd_am_at and
                           (user.is_superuser or user.pk == lm.ttd_engineer_id or ttd.bisa_ttd(user, 'am'))),
    }


# ── Lead Measure ─────────────────────────────────────────────────────────────

@login_required
def lm_list(request):
    q = request.GET.get('q', '').strip()
    qs = (LeadMeasure.objects.filter(is_deleted=False)
          .defer('ttd_engineer_gambar', 'ttd_am_gambar')
          .select_related('lokasi', 'updated_by')
          .annotate(n_korektif=Count('korektif', filter=Q(korektif__is_deleted=False)))
          .order_by('-tanggal', '-id'))
    if q:
        # Lewat subquery, bukan join: join ke korektif di sini ikut menggandakan hitungan n_korektif.
        cocok = (CorrectiveLM.objects.filter(is_deleted=False)
                 .filter(Q(bay__icontains=q) | Q(nama_sinyal__icontains=q)).values('lm_id'))
        qs = qs.filter(Q(nomor__icontains=q) | Q(nama_gi__icontains=q) | Q(lokasi__nama__icontains=q) |
                       Q(area__icontains=q) | Q(pk__in=cocok))
    halaman = Paginator(qs, 30).get_page(request.GET.get('hal'))
    for lm in halaman.object_list:
        lm.r = lm.ringkas()
    return render(request, 'lm_scada/list.html', {
        'halaman': halaman,
        'q': q,
        'bisa_ubah': can_edit(request.user),
    })


@login_required
@require_can_edit
def lm_baru(request):
    form = LeadMeasureForm(request.POST or None, buat=True, initial={'tanggal': timezone.localdate()})
    if request.method == 'POST' and form.is_valid():
        bay = form.cleaned_data['daftar_bay']
        with transaction.atomic():
            lm = form.save(commit=False)
            lm.data = formulir.data_lm_dari_daftar(bay)
            lm.created_by = lm.updated_by = request.user
            lm.save()
        _log(request, AuditLog.CREATE, lm, f'{len(bay)} bay: ' + ', '.join(bay) if bay else 'Tanpa bay')
        messages.success(request, f'{lm.nomor} dibuat untuk {lm.nama_gi}. Isi formulir LM BASIC-nya di bawah ini.')
        return redirect('lm_isian', pk=lm.pk)
    return render(request, 'lm_scada/form.html', {'form': form, 'judul': 'Lead Measure Baru'})


def _punya_ttd_profil(user):
    try:
        return bool(user.profile.signature)
    except Exception:
        return False


@login_required
def lm_detail(request, pk):
    lm = _lm(pk)
    korektif = _korektif_aktif(lm)
    for k in korektif:
        k.r = k.ringkas()
    data = lm.data or formulir.data_lm_kosong()
    bay = [b for b in data.get('bay') or [] if b.get('bay')]
    form_k = KorektifBaruForm(initial={'jenis_sinyal': 'TSD'})
    return render(request, 'lm_scada/detail.html', {
        'lm': lm,
        'r': formulir.ringkas_lm(data),
        'blok': [{'nomor': i, 'bay': b, 'baris': formulir.baris_bay(b)} for i, b in enumerate(bay, 1)],
        'temuan': formulir.ketidaksesuaian(data),
        'keterangan': formulir.KETERANGAN_LM,
        'korektif': korektif,
        'form_k': form_k,
        'bisa_ubah': can_edit(request.user) and not lm.terkunci,
        'bisa_hapus': can_soft_delete(request.user) and not lm.terkunci,
        'izin_ttd': _izin_ttd(request.user, lm),
        'punya_ttd_profil': _punya_ttd_profil(request.user),
    })


@login_required
@require_can_edit
def lm_ubah(request, pk):
    lm = _lm(pk)
    if lm.terkunci:
        return _tolak_terkunci(request, lm)
    form = LeadMeasureForm(request.POST or None, instance=lm)
    if request.method == 'POST' and form.is_valid():
        if form.has_changed():
            lm = form.save(commit=False)
            lm.updated_by = request.user
            with transaction.atomic():
                if LeadMeasure.objects.select_for_update().get(pk=lm.pk).terkunci:
                    return _tolak_terkunci(request, lm)
                lm.save()
            _log(request, AuditLog.UPDATE, lm, 'Data kepala/tanda tangan diubah')
            messages.success(request, 'Data Lead Measure disimpan.')
        else:
            messages.info(request, 'Tidak ada perubahan.')
        return redirect('lm_detail', pk=lm.pk)
    return render(request, 'lm_scada/form.html', {'form': form, 'lm': lm, 'judul': f'Ubah {lm.nomor}'})


@login_required
@require_can_edit
def lm_isian(request, pk):
    """Editor formulir LM BASIC (blok per bay), simpan lewat POST JSON."""
    lm = _lm(pk)
    if request.method == 'POST':
        if lm.terkunci:        # sebelum validasi: isian apa pun tidak akan tersimpan
            return _terkunci_json()
        try:
            payload = _baca_json(request)
            data = formulir.bersihkan_lm(payload.get('data'))
        except formulir.DataTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        with transaction.atomic():
            lm = LeadMeasure.objects.select_for_update().get(pk=lm.pk)
            if lm.terkunci:
                return _terkunci_json()
            if lm.versi != payload['versi']:
                return _bentrok(lm)
            berubah = data != lm.data
            if berubah:
                lm.data = data
                lm.versi += 1
                lm.updated_by = request.user
                lm.save()
        ringkas = lm.ringkas()
        if berubah:
            _log(request, AuditLog.UPDATE, lm, f'LM BASIC versi {lm.versi}: {_teks_lm(ringkas)}')
        if not payload.get('tetap'):
            if berubah:
                messages.success(request, f'Formulir LM BASIC tersimpan — {_teks_lm(ringkas)}.')
            else:
                messages.info(request, 'Tidak ada perubahan.')
        return JsonResponse({'ok': True, 'versi': lm.versi, 'berubah': berubah, 'data': data,
                             'ringkas': ringkas, 'url': reverse('lm_detail', kwargs={'pk': lm.pk})})

    if lm.terkunci:
        return _tolak_terkunci(request, lm)
    return render(request, 'lm_scada/isian.html', {
        'lm': lm,
        'r': lm.ringkas(),
        'keterangan': formulir.KETERANGAN_LM,
        'data_editor': {
            'versi': lm.versi,
            'data': lm.data or formulir.data_lm_kosong(),
            'tsd': formulir.TSD,
            'tm': formulir.TM,
            'pilihan': formulir.PILIHAN,
            'sel_pilihan': formulir.SEL_PILIHAN,
            'sel_teks': formulir.SEL_TEKS,
            'maks_bay': formulir.MAKS_BAY,
            'maks_keterangan': formulir.MAKS_KETERANGAN,
            'kesimpulan': formulir.KESIMPULAN,
        },
    })


@login_required
def lm_ekspor(request, pk):
    lm = _lm(pk)
    return _respons_excel(ekspor.tulis_excel(lm, _korektif_aktif(lm)), _nama_berkas(lm))


@login_required
@require_can_soft_delete
@require_POST
def lm_hapus(request, pk):
    lm = _lm(pk)
    if lm.terkunci:
        messages.error(request, 'Lead Measure yang sudah ditandatangani tidak bisa dihapus. Batalkan TTD-nya dulu.')
        return redirect('lm_detail', pk=lm.pk)
    lm.is_deleted = True
    lm.deleted_by = request.user
    lm.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, lm, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'{lm.nomor} dihapus. Administrator bisa memulihkannya dari '
                              f'Admin → Lead Measure SCADA.')
    return redirect('lm_list')


# ── Corrective LM ────────────────────────────────────────────────────────────

@login_required
@require_can_edit
@require_POST
def korektif_tambah(request, pk):
    lm = _lm(pk)
    if lm.terkunci:
        return _tolak_terkunci(request, lm)
    form = KorektifBaruForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Pilih jenis sinyal (TSD / TM / RC) untuk corrective LM.')
        return redirect('lm_detail', pk=lm.pk)
    k = form.save(commit=False)
    k.lm = lm
    k.tanggal = timezone.localdate()
    k.pelaksana = (lm.pelaksana or [''])[0]
    k.mengetahui = lm.mengetahui
    k.urutan = (lm.korektif.aggregate(m=Max('urutan'))['m'] or 0) + 1
    k.created_by = k.updated_by = request.user
    k.save()
    _log(request, AuditLog.CREATE, k, 'Corrective LM ditambahkan')
    messages.success(request, f'Corrective LM {k.judul_pendek} dibuat. Lengkapi isiannya di bawah ini.')
    return redirect('lm_korektif_ubah', pk=k.pk)


def _konteks_korektif(k):
    return {
        'k': k,
        'lm': k.lm,
        'r': k.ringkas(),
        'baris': formulir.baris_korektif_tampilan(k.jenis_sinyal, k.data),
        'penjelasan': formulir.JENIS_SINYAL.get(k.jenis_sinyal, ''),
    }


@login_required
def korektif_detail(request, pk):
    k = _korektif(pk)
    return render(request, 'lm_scada/korektif_detail.html', {
        **_konteks_korektif(k),
        'bisa_ubah': can_edit(request.user) and not k.lm.terkunci,
        'bisa_hapus': can_soft_delete(request.user) and not k.lm.terkunci,
    })


_FIELD_KOREKTIF = {
    # field: (label, maks)
    'pelaksana': ('Pelaksana', 100),
    'bay': ('Bay / Peralatan', 100),
    'rtu': ('RTU / Gateway SAS', 100),
    'nama_sinyal': ('Nama Sinyal / Point', 150),
    'asdu_ioa': ('ASDU / IOA', 50),
    'team_leader': ('Team Leader', 100),
    'mengetahui': ('Mengetahui', 100),
}


def _bersihkan_korektif(payload):
    hasil = {f: formulir.teks(payload.get(f), label, maks) for f, (label, maks) in _FIELD_KOREKTIF.items()}
    jenis = payload.get('jenis_sinyal')
    if jenis not in formulir.JENIS_SINYAL:
        raise formulir.DataTidakValid('Pilih jenis sinyal: TSD, TM, atau RC.')
    hasil['jenis_sinyal'] = jenis
    protokol = payload.get('protokol') or ''
    if protokol and protokol not in formulir.PROTOKOL:
        raise formulir.DataTidakValid('Protokol tidak dikenali (IEC 104 / IEC 101).')
    hasil['protokol'] = protokol
    tgl = payload.get('tanggal') or None
    if tgl is not None:
        try:
            tgl = date.fromisoformat(str(tgl))
        except ValueError:
            raise formulir.DataTidakValid('Tanggal tidak dikenali.')
    hasil['tanggal'] = tgl
    hasil['temuan'] = formulir.teks_panjang(payload.get('temuan'), 'Temuan & tindak lanjut',
                                            formulir.MAKS_TEMUAN)
    hasil['data'] = formulir.bersihkan_korektif(payload.get('data'))
    return hasil


@login_required
@require_can_edit
def korektif_ubah(request, pk):
    k = _korektif(pk)
    if request.method == 'POST':
        if k.lm.terkunci:      # sebelum validasi: isian apa pun tidak akan tersimpan
            return _terkunci_json()
        try:
            payload = _baca_json(request)
            baru = _bersihkan_korektif(payload)
        except formulir.DataTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        with transaction.atomic():
            # Kunci baris LM lebih dulu: TTD yang masuk bersamaan menunggu simpan ini, atau sebaliknya.
            if LeadMeasure.objects.select_for_update().get(pk=k.lm_id).terkunci:
                return _terkunci_json()
            k = CorrectiveLM.objects.select_for_update().select_related('lm').get(pk=k.pk)
            if k.versi != payload['versi']:
                return _bentrok(k)
            berubah = any(getattr(k, f) != v for f, v in baru.items())
            if berubah:
                for f, v in baru.items():
                    setattr(k, f, v)
                k.versi += 1
                k.updated_by = request.user
                k.save()
        ringkas = k.ringkas()
        if berubah:
            _log(request, AuditLog.UPDATE, k, f'Versi {k.versi}: {_teks_korektif(ringkas)}')
        if not payload.get('tetap'):
            if berubah:
                messages.success(request, f'Corrective LM tersimpan — {_teks_korektif(ringkas)}.')
            else:
                messages.info(request, 'Tidak ada perubahan.')
        return JsonResponse({'ok': True, 'versi': k.versi, 'berubah': berubah, 'ringkas': ringkas,
                             'url': reverse('lm_korektif_detail', kwargs={'pk': k.pk})})

    if k.lm.terkunci:
        return _tolak_terkunci(request, k.lm, reverse('lm_korektif_detail', kwargs={'pk': k.pk}))
    return render(request, 'lm_scada/korektif_ubah.html', {
        **_konteks_korektif(k),
        'jenis_list': list(formulir.JENIS_SINYAL),
        'protokol_list': formulir.PROTOKOL,
        'status_list': formulir.STATUS,
        'data_editor': {
            'versi': k.versi,
            'jenis': {kode: list(it.berlaku) for kode, it in formulir.ITEM.items()},
            'penjelasan': formulir.JENIS_SINYAL,
            'status': formulir.STATUS,
        },
    })


@login_required
def korektif_ekspor(request, pk):
    k = _korektif(pk)
    return _respons_excel(ekspor.tulis_excel_korektif(k), _nama_berkas(k.lm, f'CORR {k.judul_pendek}'))


@login_required
@require_can_soft_delete
@require_POST
def korektif_hapus(request, pk):
    k = _korektif(pk)
    if k.lm.terkunci:
        messages.error(request, 'Corrective LM dari Lead Measure yang sudah ditandatangani tidak bisa dihapus. '
                                'Batalkan TTD-nya dulu.')
        return redirect('lm_korektif_detail', pk=k.pk)
    k.is_deleted = True
    k.deleted_by = request.user
    k.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, k, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'Corrective LM {k.judul_pendek} dihapus. Administrator bisa memulihkannya '
                              f'dari Admin → Corrective Lead Measure.')
    return redirect('lm_detail', pk=k.lm.pk)


# ── Tanda tangan ─────────────────────────────────────────────────────────────


@login_required
@require_POST
def lm_ttd(request, pk):
    """Tandatangani LM sebagai Engineer UP2B atau AM (field POST ``peran``)."""
    peran = request.POST.get('peran')
    if peran not in ('engineer', 'am'):
        raise PermissionDenied
    if not ttd.bisa_ttd(request.user, peran):
        raise PermissionDenied
    lm = _lm(pk)
    with transaction.atomic():
        lm = LeadMeasure.objects.select_for_update().get(pk=lm.pk)
        if peran == 'engineer':
            if lm.ttd_engineer_at:
                messages.info(request, f'Lead Measure ini sudah ditandatangani Engineer ({lm.ttd_engineer_nama}).')
                return redirect('lm_detail', pk=lm.pk)
            if not lm.nama_bay:
                messages.error(request, 'Belum ada bay di formulir LM BASIC — isi dulu sebelum ditandatangani.')
                return redirect('lm_detail', pk=lm.pk)
        else:
            if not lm.ttd_engineer_at:
                messages.error(request, 'Lead Measure ini belum ditandatangani Engineer UP2B Sistem Makassar.')
                return redirect('lm_detail', pk=lm.pk)
            if lm.ttd_am_at:
                messages.info(request, f'Lead Measure ini sudah ditandatangani AM ({lm.ttd_am_nama}).')
                return redirect('lm_detail', pk=lm.pk)
        try:
            field = ttd.isi_slot(lm, peran, request.user, timezone.now())
        except ttd.TtdTidakSiap as e:
            messages.error(request, str(e))
            return redirect('lm_detail', pk=lm.pk)
        lm.save(update_fields=field + ['updated_at'])
    label = 'Engineer UP2B' if peran == 'engineer' else 'AM'
    _log(request, AuditLog.UPDATE, lm, f'TTD {label} oleh {getattr(lm, f"ttd_{peran}_nama")} — {_teks_lm(lm.ringkas())}')
    if peran == 'engineer':
        _kabari_am(request, lm)
        messages.success(request, 'Lead Measure ditandatangani sebagai Engineer UP2B Sistem Makassar dan kini '
                                  'menunggu TTD Assistant Manager. Isinya terkunci sampai TTD dibatalkan.')
    else:
        messages.success(request, 'Lead Measure ditandatangani sebagai Assistant Manager — dokumen selesai.')
    return redirect('lm_detail', pk=lm.pk)


def _kabari_am(request, lm):
    try:
        from notifikasi.views import notif_ke_am
        notif_ke_am(
            tipe='lm_ttd_am',
            judul='Lead Measure SCADA Menunggu TTD AM',
            pesan=(f'{lm.ttd_engineer_nama} menandatangani {lm.nomor} — {lm.nama_gi} '
                   f'({lm.ringkas()["kesimpulan"]}). Menunggu tanda tangan Asisten Manager.'),
            level='info',
            url=reverse('lm_detail', kwargs={'pk': lm.pk}),
        )
    except Exception:
        pass


@login_required
@require_POST
def lm_ttd_batal(request, pk):
    """Batalkan TTD (field POST ``peran``) — membuka kunci isian lagi."""
    peran = request.POST.get('peran')
    lm = _lm(pk)
    with transaction.atomic():
        lm = LeadMeasure.objects.select_for_update().get(pk=lm.pk)
        izin = _izin_ttd(request.user, lm)
        if peran not in ('engineer', 'am') or not izin[f'batal_{peran}']:
            raise PermissionDenied
        nama = getattr(lm, f'ttd_{peran}_nama')
        lm.save(update_fields=ttd.kosongkan_slot(lm, peran) + ['updated_at'])
    label = 'Engineer UP2B' if peran == 'engineer' else 'AM'
    _log(request, AuditLog.UPDATE, lm, f'TTD {label} ({nama}) dibatalkan oleh {_nama_user(request.user)}')
    messages.success(request, f'TTD {label} ({nama}) dibatalkan.' +
                     ('' if lm.terkunci else ' Isi Lead Measure bisa diubah lagi.'))
    return redirect('lm_detail', pk=lm.pk)


# ── PDF ──────────────────────────────────────────────────────────────────────

def _konteks_pdf(lm, korektif, lm_basic=True):
    data = lm.data or formulir.data_lm_kosong()
    bay = [b for b in data.get('bay') or [] if b.get('bay')]
    return {
        'lm': lm,
        'lm_basic': lm_basic,
        'r': formulir.ringkas_lm(data),
        'blok': [{'nomor': i, 'bay': b, 'baris': formulir.baris_bay(b)} for i, b in enumerate(bay, 1)],
        'keterangan': formulir.KETERANGAN_LM,
        'korektif': [_konteks_korektif(k) for k in korektif],
    }


@login_required
def lm_pdf(request, pk):
    """LM BASIC + semua Corrective LM dalam satu PDF, urutan sama dengan Excel."""
    lm = _lm(pk)
    return respons_pdf('lm_scada/pdf/lm.html', _konteks_pdf(lm, _korektif_aktif(lm)),
                       _nama_berkas(lm, ext='pdf'))


@login_required
def korektif_pdf(request, pk):
    k = _korektif(pk)
    return respons_pdf('lm_scada/pdf/lm.html', _konteks_pdf(k.lm, [k], lm_basic=False),
                       _nama_berkas(k.lm, f'CORR {k.judul_pendek}', ext='pdf'))
