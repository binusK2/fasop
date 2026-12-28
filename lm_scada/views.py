"""LM SCADA — dua formulir mandiri: LM BASIC per gardu induk dan Corrective LM per sinyal.

Saat membuat LM baru pengguna memilih jenisnya (``lm_baru``); sesudah itu
keduanya punya nomor, gardu induk, TTD, Excel, dan PDF sendiri. Corrective LM
boleh merujuk LM BASIC asal penelusurannya (tombol "Telusuri" di isian "Tidak"),
tapi rujukan itu tidak mengikat apa pun.

Aturan formulir (sel, item periksa, kesimpulan, validasi) hidup di
lm_scada/formulir.py dan format Excel di lm_scada/ekspor.py; view di sini hanya
menjaga akses, membaca request, dan memilih template.

Akses (sama dengan Point to Point SCADA):
- lihat, ekspor Excel & PDF               → semua yang login
- buat & isi kedua formulir               → can_edit (Teknisi, AM, superuser)
- hapus                                   → can_soft_delete (Teknisi, superuser),
  soft delete — dipulihkan dari Admin.
- TTD (devices/ttd.py, aturannya di models._Ttd.izin_ttd/tolak_ttd): pelaksana dulu, lalu
  Asisten Manager — tiap kotak hanya oleh orang yang dipilih di formulirnya.
  LM BASIC: PELAKSANA 1–5; Corrective LM: Pelaksana & Team Leader. Selama ada TTD,
  formulir itu terkunci — ubah, isi, dan hapus ditolak sampai TTD dibatalkan.
"""
import json
import re
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header, urlencode
from django.views.decorators.http import require_POST

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices import ttd
from devices.permissions import (can_edit, can_soft_delete, require_can_edit,
                                 require_can_soft_delete)
from fasop.hashids_helper import decode, encode
from fasop.pdf import respons_pdf

from . import ekspor, formulir
from .forms import KorektifForm, LeadMeasureForm
from .models import CorrectiveLM, LeadMeasure

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
# Penanda tangan yang dipilih + profilnya (nama tampilan) — dibaca kartu TTD & kaki formulir.
USER_LM = tuple(f'{f}__profile' for f in LeadMeasure.field_user())
USER_KOREKTIF = tuple(f'{f}__profile' for f in CorrectiveLM.field_user())


def _pesan_terkunci(obj):
    return (f'{obj.JENIS_DOK} ini sudah ditandatangani, jadi isinya terkunci. Batalkan TTD-nya dulu '
            f'di halaman formulir ini untuk mengubahnya.')


def _lm(pk):
    return get_object_or_404(LeadMeasure.objects.select_related('lokasi', *USER_LM), pk=pk, is_deleted=False)


def _korektif(pk):
    return get_object_or_404(CorrectiveLM.objects.select_related('lokasi', 'lm', *USER_KOREKTIF),
                             pk=pk, is_deleted=False)


def _korektif_terkait(lm):
    """Corrective LM yang menelusuri LM BASIC ini (rujukan saja, bukan bagiannya)."""
    return list(lm.korektif.filter(is_deleted=False).defer(*CorrectiveLM.field_gambar())
                .select_related('updated_by').order_by('tanggal', 'id'))


def _nama_user(user):
    if not user:
        return '—'
    return user.get_full_name() or user.username


def _log(request, aksi, obj, detail=''):
    if isinstance(obj, CorrectiveLM):
        log_action(request, aksi, 'lm_scada', 'CorrectiveLM', obj.pk,
                   f'{obj.nomor} — {obj.nama_gi} — {obj.judul_pendek}', detail)
    else:
        log_action(request, aksi, 'lm_scada', 'LeadMeasure', obj.pk, f'{obj.nomor} — {obj.nama_gi}', detail)


def _teks_lm(r):
    return (f'{r["bay"]} bay — {r["sesuai"]} sesuai, {r["tidak"]} tidak sesuai, '
            f'{r["kosong"]} belum diisi ({r["kesimpulan"]})')


def _teks_korektif(r):
    return f'{r["item"]} item — {r["ok"]} OK, {r["nok"]} NOK, {r["belum"]} belum ({r["capaian"]}%)'


def _teks_ringkas(obj):
    if isinstance(obj, CorrectiveLM):
        return _teks_korektif(obj.ringkas())
    return _teks_lm(obj.ringkas())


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


def _nama_berkas(obj, akhiran='', ext='xlsx'):
    awal = f'CLM {obj.nama_gi} {obj.judul_pendek}' if isinstance(obj, CorrectiveLM) else f'LM {obj.nama_gi}'
    dasar = re.sub(r'[^\w\- ]+', '', f'{awal} {akhiran}').strip()
    return f'{re.sub(r" +", " ", dasar)[:80]} {obj.tanggal:%Y-%m-%d}.{ext}'


def _terkunci_json(obj):
    return JsonResponse({'ok': False, 'terkunci': True, 'error': _pesan_terkunci(obj)}, status=409)


def _tolak_terkunci(request, obj):
    """Halaman ubah dibuka padahal formulirnya terkunci → kembali ke halaman lihat."""
    messages.warning(request, _pesan_terkunci(obj))
    return redirect(obj.get_absolute_url())


def _konteks_ttd(request, obj, url_ttd, url_batal):
    """Isi kartu tanda tangan (_kartu_ttd.html): satu baris per kotak TTD formulirnya."""
    izin = obj.izin_ttd(request.user)
    baris = []
    for i, (slot, _, label) in enumerate(obj.slot_kartu(), 1):
        baris.append({**obj.info_slot(slot), 'urutan': i, 'slot': slot, 'label': label,
                      's': ttd.slot(obj, slot, label),
                      'bisa_ttd': izin[f'ttd_{slot}'], 'bisa_batal': izin[f'batal_{slot}']})
    return {'baris_ttd': baris, 'boleh_ttd': any(b['bisa_ttd'] for b in baris),
            'punya_ttd_profil': _punya_ttd_profil(request.user), 'url_ttd': url_ttd, 'url_batal': url_batal}


# ── Lead Measure ─────────────────────────────────────────────────────────────

JENIS_DAFTAR = ('basic', 'korektif')


@login_required
def lm_list(request):
    """Dua tab: LM BASIC dan Corrective LM — dua formulir, dua daftar."""
    q = request.GET.get('q', '').strip()
    jenis = request.GET.get('jenis')
    if jenis not in JENIS_DAFTAR:
        jenis = 'basic'
    lm_qs = LeadMeasure.objects.filter(is_deleted=False)
    k_qs = CorrectiveLM.objects.filter(is_deleted=False)
    if q:
        lm_qs = lm_qs.filter(Q(nomor__icontains=q) | Q(nama_gi__icontains=q) | Q(lokasi__nama__icontains=q) |
                             Q(area__icontains=q))
        k_qs = k_qs.filter(Q(nomor__icontains=q) | Q(nama_gi__icontains=q) | Q(lokasi__nama__icontains=q) |
                           Q(area__icontains=q) | Q(bay__icontains=q) | Q(nama_sinyal__icontains=q) |
                           Q(lm__nomor__icontains=q))
    jumlah = {'basic': lm_qs.count(), 'korektif': k_qs.count()}
    if jenis == 'basic':
        qs = (lm_qs.defer(*LeadMeasure.field_gambar()).select_related('lokasi', 'updated_by')
              .annotate(n_korektif=Count('korektif', filter=Q(korektif__is_deleted=False)))
              .order_by('-tanggal', '-id'))
    else:
        qs = k_qs.defer(*CorrectiveLM.field_gambar()).select_related('lokasi', 'updated_by', 'lm').order_by('-tanggal', '-id')
    halaman = Paginator(qs, 30).get_page(request.GET.get('hal'))
    for obj in halaman.object_list:
        obj.r = obj.ringkas()
    return render(request, 'lm_scada/list.html', {
        'halaman': halaman,
        'q': q,
        'jenis': jenis,
        'jumlah': jumlah,
        'bisa_ubah': can_edit(request.user),
        'bisa_hapus': can_soft_delete(request.user),
    })


@login_required
@require_can_edit
def lm_baru(request):
    """Pilih jenis formulir: LM BASIC atau Corrective LM."""
    return render(request, 'lm_scada/baru.html')


@login_required
@require_can_edit
def lm_baru_basic(request):
    form = LeadMeasureForm(request.POST or None, buat=True, initial={'tanggal': timezone.localdate()},
                           pembuat=request.user)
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
    return render(request, 'lm_scada/form.html', {'form': form, 'judul': 'LM BASIC Baru'})


def _punya_ttd_profil(user):
    try:
        return bool(user.profile.signature)
    except Exception:
        return False


def _kunci_sinyal(bay, sinyal):
    return (bay or '').strip().lower(), (sinyal or '').strip().lower()


@login_required
def lm_detail(request, pk):
    lm = _lm(pk)
    korektif = _korektif_terkait(lm)
    for k in korektif:
        k.r = k.ringkas()
    data = lm.data or formulir.data_lm_kosong()
    bay = [b for b in data.get('bay') or [] if b.get('bay')]
    # Tiap isian "Tidak": Corrective LM yang sudah menelusurinya, atau tautan membuat yang baru
    # dengan gardu induk, bay, sinyal, dan jenisnya sudah terisi.
    sudah = {_kunci_sinyal(k.bay, k.nama_sinyal): k for k in korektif}
    url_baru = reverse('lm_korektif_baru')
    temuan = [{'bay': b, 'sinyal': s, 'jenis': j, 'posisi': p,
               'korektif': sudah.get(_kunci_sinyal(b, s)),
               'url': f'{url_baru}?{urlencode({"lm": encode(lm.pk), "jenis": j, "bay": b, "sinyal": s})}'}
              for b, s, j, p in formulir.ketidaksesuaian(data)]
    return render(request, 'lm_scada/detail.html', {
        'lm': lm,
        'r': formulir.ringkas_lm(data),
        'blok': [{'nomor': i, 'bay': b, 'baris': formulir.baris_bay(b)} for i, b in enumerate(bay, 1)],
        'temuan': temuan,
        'keterangan': formulir.KETERANGAN_LM,
        'korektif': korektif,
        'bisa_ubah': can_edit(request.user) and not lm.terkunci,
        'bisa_telusuri': can_edit(request.user),
        'bisa_hapus': can_soft_delete(request.user) and not lm.terkunci,
        **_konteks_ttd(request, lm, 'lm_ttd', 'lm_ttd_batal'),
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
            _log(request, AuditLog.UPDATE, lm, 'Data diubah: ' + ', '.join(
                str(form.fields[f].label) for f in form.changed_data))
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
            return _terkunci_json(lm)
        try:
            payload = _baca_json(request)
            data = formulir.bersihkan_lm(payload.get('data'))
        except formulir.DataTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        with transaction.atomic():
            lm = LeadMeasure.objects.select_for_update().get(pk=lm.pk)
            if lm.terkunci:
                return _terkunci_json(lm)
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
    return _respons_excel(ekspor.tulis_excel(lm), _nama_berkas(lm))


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

def _lm_asal(hid):
    """LM BASIC dari ``?lm=<hashid>`` tombol Telusuri — None bila tidak ada/terhapus."""
    pk = decode(hid) if hid else None
    if not pk:
        return None
    return LeadMeasure.objects.filter(pk=pk, is_deleted=False).select_related('lokasi').first()


@login_required
@require_can_edit
def korektif_baru(request):
    """Corrective LM baru. Dari tombol Telusuri (``?lm=&jenis=&bay=&sinyal=``) gardu induk,
    bay, dan sinyalnya sudah terisi, dan formulirnya merujuk LM BASIC asal itu."""
    asal = _lm_asal(request.GET.get('lm'))
    awal = {'tanggal': timezone.localdate(), 'jenis_sinyal': 'TSD'}
    if asal:
        awal.update(lokasi=asal.lokasi, nama_gi=asal.nama_gi, area=asal.area,
                    bay=request.GET.get('bay', ''), nama_sinyal=request.GET.get('sinyal', ''))
        if request.GET.get('jenis') in formulir.JENIS_SINYAL:
            awal['jenis_sinyal'] = request.GET['jenis']
        if asal.user_am_id:     # Asisten Manager yang mengetahui LM BASIC-nya
            awal['user_am'] = asal.user_am_id
    form = KorektifForm(request.POST or None, buat=True, initial=awal, pembuat=request.user)
    if request.method == 'POST' and form.is_valid():
        k = form.save(commit=False)
        if asal:
            k.lm = asal
        k.created_by = k.updated_by = request.user
        k.save()
        _log(request, AuditLog.CREATE, k, f'Ditelusuri dari {asal.nomor}' if asal else 'Corrective LM baru')
        messages.success(request, f'{k.nomor} dibuat untuk {k.nama_gi}. Lengkapi isian Corrective LM di bawah ini.')
        return redirect('lm_korektif_ubah', pk=k.pk)
    return render(request, 'lm_scada/korektif_form.html', {
        'form': form, 'asal': asal, 'buat': True, 'judul': 'Corrective LM Baru',
        'daftar_bay': asal.nama_bay if asal else [],
    })


@login_required
@require_can_edit
def korektif_data(request, pk):
    """Ubah gardu induk & penanda tangan Corrective LM. Isian lain diubah dari editor."""
    k = _korektif(pk)
    if k.terkunci:
        return _tolak_terkunci(request, k)
    form = KorektifForm(request.POST or None, instance=k)
    if request.method == 'POST' and form.is_valid():
        if form.has_changed():
            k = form.save(commit=False)
            k.updated_by = request.user
            with transaction.atomic():
                if CorrectiveLM.objects.select_for_update().get(pk=k.pk).terkunci:
                    return _tolak_terkunci(request, k)
                k.save(update_fields=['lokasi', 'nama_gi', 'area', *KorektifForm.FIELD_USER,
                                      'updated_by', 'updated_at'])
            _log(request, AuditLog.UPDATE, k, 'Data diubah: ' + ', '.join(
                str(form.fields[f].label) for f in form.changed_data))
            messages.success(request, 'Data Corrective LM disimpan.')
        else:
            messages.info(request, 'Tidak ada perubahan.')
        return redirect('lm_korektif_detail', pk=k.pk)
    return render(request, 'lm_scada/korektif_form.html', {
        'form': form, 'k': k, 'buat': False, 'judul': f'Ubah {k.nomor}'})


def _konteks_korektif(k):
    return {
        'k': k,
        'r': k.ringkas(),
        'baris': formulir.baris_korektif_tampilan(k.jenis_sinyal, k.data),
        'penjelasan': formulir.JENIS_SINYAL.get(k.jenis_sinyal, ''),
    }


@login_required
def korektif_detail(request, pk):
    k = _korektif(pk)
    return render(request, 'lm_scada/korektif_detail.html', {
        **_konteks_korektif(k),
        'bisa_ubah': can_edit(request.user) and not k.terkunci,
        'bisa_hapus': can_soft_delete(request.user) and not k.terkunci,
        **_konteks_ttd(request, k, 'lm_korektif_ttd', 'lm_korektif_ttd_batal'),
    })


_FIELD_KOREKTIF = {
    # field: (label, maks)
    'bay': ('Bay / Peralatan', 100),
    'rtu': ('RTU / Gateway SAS', 100),
    'nama_sinyal': ('Nama Sinyal / Point', 150),
    'asdu_ioa': ('ASDU / IOA', 50),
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
        if k.terkunci:         # sebelum validasi: isian apa pun tidak akan tersimpan
            return _terkunci_json(k)
        try:
            payload = _baca_json(request)
            baru = _bersihkan_korektif(payload)
        except formulir.DataTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        with transaction.atomic():
            # Dikunci barisnya: TTD yang masuk bersamaan menunggu simpan ini, atau sebaliknya.
            k = CorrectiveLM.objects.select_for_update().get(pk=k.pk)
            if k.terkunci:
                return _terkunci_json(k)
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

    if k.terkunci:
        return _tolak_terkunci(request, k)
    return render(request, 'lm_scada/korektif_ubah.html', {
        **_konteks_korektif(k),
        'daftar_bay': k.lm_asal.nama_bay if k.lm_asal else [],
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
    return _respons_excel(ekspor.tulis_excel_korektif(k), _nama_berkas(k))


@login_required
@require_can_soft_delete
@require_POST
def korektif_hapus(request, pk):
    k = _korektif(pk)
    if k.terkunci:
        messages.error(request, 'Corrective LM yang sudah ditandatangani tidak bisa dihapus. Batalkan TTD-nya dulu.')
        return redirect('lm_korektif_detail', pk=k.pk)
    k.is_deleted = True
    k.deleted_by = request.user
    k.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, k, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'{k.nomor} dihapus. Administrator bisa memulihkannya '
                              f'dari Admin → Corrective Lead Measure.')
    return redirect(reverse('lm_list') + '?jenis=korektif')


# ── Tanda tangan (sama untuk LM BASIC & Corrective LM) ───────────────────────


def _tandatangani(request, obj):
    """Tandatangani kotak ``peran`` (field POST) — aturannya di ``obj.tolak_ttd``."""
    peran = request.POST.get('peran')
    url = obj.get_absolute_url()
    with transaction.atomic():
        obj = type(obj).objects.select_for_update().get(pk=obj.pk)
        tolak = obj.tolak_ttd(request.user, peran)
        if tolak:
            jenis, pesan = tolak
            if jenis == 'izin':
                raise PermissionDenied
            getattr(messages, jenis)(request, pesan)
            return redirect(url)
        try:
            field = ttd.isi_slot(obj, peran, request.user, timezone.now())
        except ttd.TtdTidakSiap as e:
            messages.error(request, str(e))
            return redirect(url)
        obj.save(update_fields=field + ['updated_at'])
    label = obj.label_slot(peran)
    _log(request, AuditLog.UPDATE, obj,
         f'TTD {label} oleh {getattr(obj, f"ttd_{peran}_nama")} — {_teks_ringkas(obj)}')
    berikut = obj.menunggu_ttd()
    _kabari_penanda_tangan(obj, berikut)
    if berikut:
        messages.success(request, f'{obj.JENIS_DOK} ditandatangani sebagai {label} dan kini menunggu TTD '
                                  f'{" & ".join(berikut)}. Isinya terkunci sampai TTD dibatalkan.')
    else:
        messages.success(request, f'{obj.JENIS_DOK} ditandatangani sebagai {label} — dokumen selesai.')
    return redirect(url)


def _kabari_penanda_tangan(obj, berikut):
    """Notifikasi untuk orang yang dipilih di kotak yang masih menunggu: pelaksana lain yang
    belum, lalu Asisten Manager setelah semua pelaksana. Nomor formulir ikut di judul:
    notif_ke_user melewati notifikasi berjudul sama yang belum dibaca, jadi tanpa nomor
    formulir kedua yang menunggu TTD orang yang sama tidak pernah dikabarkan."""
    if not berikut:
        return
    if isinstance(obj, CorrectiveLM):
        isi = f'{obj.judul_pendek} — capaian {obj.ringkas()["capaian"]}%'
    else:
        isi = obj.ringkas()['kesimpulan']
    try:
        from notifikasi.views import notif_ke_user
        for slot, _, label in obj.SLOT_TTD:
            user = getattr(obj, f'user_{slot}')
            if label not in berikut or not user:
                continue
            am = slot == 'am'
            notif_ke_user(
                user,
                tipe='lm_ttd_am' if am else 'lm_ttd',
                judul=f'{obj.JENIS_DOK} {obj.nomor} Menunggu TTD {"AM" if am else "Anda"}',
                pesan=(f'{obj.nomor} — {obj.nama_gi} ({isi}) menunggu tanda tangan Anda sebagai {label}.'),
                level='info', url=obj.get_absolute_url())
    except Exception:
        pass


def _batalkan_ttd(request, obj):
    """Batalkan TTD (field POST ``peran``) — membuka kunci isian lagi."""
    peran = request.POST.get('peran')
    with transaction.atomic():
        obj = type(obj).objects.select_for_update().get(pk=obj.pk)
        slot = {s for s, _, _ in obj.SLOT_TTD}
        if peran not in slot or not obj.izin_ttd(request.user)[f'batal_{peran}']:
            raise PermissionDenied
        nama = getattr(obj, f'ttd_{peran}_nama')
        obj.save(update_fields=ttd.kosongkan_slot(obj, peran) + ['updated_at'])
    label = obj.label_slot(peran)
    _log(request, AuditLog.UPDATE, obj, f'TTD {label} ({nama}) dibatalkan oleh {_nama_user(request.user)}')
    messages.success(request, f'TTD {label} ({nama}) dibatalkan.' +
                     ('' if obj.terkunci else f' Isi {obj.JENIS_DOK} bisa diubah lagi.'))
    return redirect(obj.get_absolute_url())


@login_required
@require_POST
def lm_ttd(request, pk):
    return _tandatangani(request, _lm(pk))


@login_required
@require_POST
def lm_ttd_batal(request, pk):
    return _batalkan_ttd(request, _lm(pk))


@login_required
@require_POST
def korektif_ttd(request, pk):
    return _tandatangani(request, _korektif(pk))


@login_required
@require_POST
def korektif_ttd_batal(request, pk):
    return _batalkan_ttd(request, _korektif(pk))


# ── PDF ──────────────────────────────────────────────────────────────────────

@login_required
def lm_pdf(request, pk):
    """Formulir LM BASIC saja — Corrective LM punya PDF sendiri."""
    lm = _lm(pk)
    data = lm.data or formulir.data_lm_kosong()
    bay = [b for b in data.get('bay') or [] if b.get('bay')]
    return respons_pdf('lm_scada/pdf/lm.html', {
        'judul': f'{lm.nomor} — LM BASIC {lm.nama_gi}',
        'lm': lm,
        'r': formulir.ringkas_lm(data),
        'blok': [{'nomor': i, 'bay': b, 'baris': formulir.baris_bay(b)} for i, b in enumerate(bay, 1)],
        'keterangan': formulir.KETERANGAN_LM,
    }, _nama_berkas(lm, ext='pdf'))


@login_required
def korektif_pdf(request, pk):
    k = _korektif(pk)
    return respons_pdf('lm_scada/pdf/lm.html', {
        'judul': f'{k.nomor} — Corrective LM {k.nama_gi}',
        'korektif': _konteks_korektif(k),
    }, _nama_berkas(k, ext='pdf'))
