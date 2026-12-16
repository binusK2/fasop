"""
Tabel Data — tabel dinamis di menu Dokumentasi.

Semua aturan (validasi, simpan, duplikat, urutan, Excel) hidup di
dokumentasi/tabel_data.py; view di sini hanya menjaga akses, membaca request,
dan memilih template.

Akses:
- lihat, cari, ekspor, riwayat  → semua yang login (Management/Viewer lihat-saja)
- buat, ubah, impor, pulihkan    → can_edit (Teknisi, AM, superuser)
- hapus                          → can_soft_delete (Teknisi, superuser) —
  soft delete, dipulihkan dari Admin → Dokumentasi → Tabel Data.
"""
import json
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, IntegerField, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_POST

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices.permissions import (can_edit, can_soft_delete, require_can_edit,
                                 require_can_soft_delete)

from . import tabel_data as td
from .forms import TabelImporForm, TabelKosongForm
from .models import BarisTabel, KolomTabel, RevisiTabel, TabelData

PER_HALAMAN = 100


def _tabel(pk):
    return get_object_or_404(TabelData, pk=pk, is_deleted=False)


def _nama_user(user):
    if not user:
        return '—'
    return user.get_full_name() or user.username


def _log(request, aksi, tabel, detail=''):
    log_action(request, aksi, 'dokumentasi', 'TabelData', tabel.pk,
               f'{tabel.nomor} — {tabel.judul}', detail)


def _jumlah(model):
    return Coalesce(Subquery(
        model.objects.filter(tabel=OuterRef('pk')).order_by().values('tabel')
        .annotate(n=Count('pk')).values('n'),
        output_field=IntegerField()), 0)


@login_required
def tabel_list(request):
    q = request.GET.get('q', '').strip()
    qs = (TabelData.objects.filter(is_deleted=False)
          .select_related('updated_by')
          .annotate(n_kolom=_jumlah(KolomTabel), n_baris=_jumlah(BarisTabel)))
    if q:
        # Judul/deskripsi DAN isi sel — "200.40.1.61 ada di tabel mana?"
        qs = qs.filter(Q(judul__icontains=q) | Q(deskripsi__icontains=q) |
                       Q(nomor__icontains=q) |
                       Q(pk__in=BarisTabel.objects.filter(nilai__icontains=q).values('tabel')))
    halaman = Paginator(qs, 50).get_page(request.GET.get('hal'))
    return render(request, 'dokumentasi/tabel_list.html', {
        'halaman': halaman,
        'q': q,
        'bisa_ubah': can_edit(request.user),
    })


@login_required
@require_can_edit
def tabel_baru(request):
    form_kosong = TabelKosongForm(prefix='kosong')
    form_impor = TabelImporForm(prefix='impor')
    mode = request.POST.get('mode', '')

    if request.method == 'POST' and mode == 'kosong':
        form_kosong = TabelKosongForm(request.POST, prefix='kosong')
        if form_kosong.is_valid():
            d = form_kosong.cleaned_data
            isi = td.isi_kosong(d['judul'], d['deskripsi'], d['jumlah_kolom'], d['jumlah_baris'])
            t = td.buat_tabel(isi, request.user,
                              f'Tabel dibuat ({d["jumlah_kolom"]} kolom, {d["jumlah_baris"]} baris)')
            _log(request, AuditLog.CREATE, t, 'Tabel kosong')
            messages.success(request, 'Tabel dibuat. Isi nama kolom dan datanya, lalu Simpan.')
            return redirect('tabel_data_ubah', pk=t.pk)

    elif request.method == 'POST' and mode == 'impor':
        form_impor = TabelImporForm(request.POST, request.FILES, prefix='impor')
        if form_impor.is_valid():
            d = form_impor.cleaned_data
            try:
                isi = td.baca_berkas(d['berkas'], judul=d['judul'], nama_sheet=d['nama_sheet'],
                                     baris_header=d['baris_header'])
            except td.IsiTidakValid as e:
                form_impor.add_error('berkas', str(e))
            else:
                ringkas = (f'Diimpor dari {d["berkas"].name} '
                           f'({len(isi["kolom"])} kolom, {len(isi["baris"])} baris)')
                t = td.buat_tabel(isi, request.user, ringkas)
                _log(request, AuditLog.CREATE, t, ringkas)
                messages.success(request, f'{ringkas}. Periksa nama kolom — dan atur penanda '
                                          f'duplikat lewat Ubah bila perlu.')
                return redirect('tabel_data_detail', pk=t.pk)

    return render(request, 'dokumentasi/tabel_baru.html', {
        'form_kosong': form_kosong,
        'form_impor': form_impor,
        'mode': mode,
    })


def _konteks_tampilan(request, isi):
    q = request.GET.get('q', '').strip()
    tampil = td.siapkan_tampilan(
        isi, q=q, urut=request.GET.get('urut', ''), arah=request.GET.get('arah', 'asc'),
        hanya_duplikat=request.GET.get('dup') == '1')
    halaman = Paginator(tampil['baris'], PER_HALAMAN).get_page(request.GET.get('hal'))
    return {**tampil, 'halaman': halaman, 'q': q, 'hanya_dup': request.GET.get('dup') == '1',
            'total_baris': len(isi['baris'])}


@login_required
def tabel_detail(request, pk):
    t = _tabel(pk)
    isi = td.snapshot(t)
    return render(request, 'dokumentasi/tabel_detail.html', {
        't': t,
        **_konteks_tampilan(request, isi),
        'bisa_ubah': can_edit(request.user),
        'bisa_hapus': can_soft_delete(request.user),
    })


@login_required
@require_can_edit
def tabel_ubah(request, pk):
    t = _tabel(pk)

    if request.method == 'POST':
        try:
            data = json.loads(request.body or b'{}')
        except ValueError:
            return JsonResponse({'ok': False, 'error': 'Data yang dikirim tidak bisa dibaca.'},
                                status=400)
        try:
            isi = td.bersihkan_isi(data)
            versi = data.get('versi')
            if not isinstance(versi, int) or isinstance(versi, bool):
                raise td.IsiTidakValid('Versi tabel tidak dikirim — muat ulang halaman.')
        except td.IsiTidakValid as e:
            return JsonResponse({'ok': False, 'error': str(e)}, status=400)
        try:
            ringkasan, berubah = td.terapkan(t, isi, request.user, versi_dasar=versi)
        except td.Bentrok as e:
            baru = e.tabel
            return JsonResponse({'ok': False, 'bentrok': True, 'error': (
                f'Tabel ini sudah disimpan {_nama_user(baru.updated_by)} pukul '
                f'{timezone.localtime(baru.updated_at):%H:%M} setelah halaman ini dibuka. '
                f'Isian Anda BELUM tersimpan — salin bagian yang Anda ubah, lalu muat ulang '
                f'halaman untuk melihat versi terbaru.')}, status=409)

        if berubah:
            _log(request, AuditLog.UPDATE, t, ringkasan)
            messages.success(request, f'Tersimpan — {ringkasan}.')
        else:
            messages.info(request, 'Tidak ada perubahan.')
        return JsonResponse({'ok': True, 'url': reverse('tabel_data_detail', kwargs={'pk': t.pk})})

    return render(request, 'dokumentasi/tabel_ubah.html', {
        't': t,
        'data_editor': {
            'versi': t.versi,
            **td.snapshot(t),
            'maks_kolom': td.MAKS_KOLOM,
            'maks_baris': td.MAKS_BARIS,
            'pilihan_duplikat': list(KolomTabel.DUPLIKAT_CHOICES),
        },
    })


def _nama_berkas(t, akhiran=''):
    dasar = re.sub(r'[^\w\- ]+', '', t.judul).strip()[:60] or t.nomor
    return f'{dasar}{akhiran}.xlsx'


def _respons_excel(isi, nama, keterangan):
    resp = HttpResponse(
        td.tulis_excel(isi, keterangan),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    resp['Content-Disposition'] = content_disposition_header(True, nama)
    return resp


@login_required
def tabel_ekspor(request, pk):
    t = _tabel(pk)
    waktu = timezone.localtime()
    return _respons_excel(td.snapshot(t), _nama_berkas(t),
                          f'{t.nomor} · versi {t.versi} · diekspor {waktu:%d-%m-%Y %H:%M}')


@login_required
def tabel_riwayat(request, pk):
    t = _tabel(pk)
    revisi = t.revisi.select_related('dibuat_oleh').defer('isi')
    return render(request, 'dokumentasi/tabel_riwayat.html', {
        't': t,
        'revisi': revisi,
        'maks_revisi': td.MAKS_REVISI,
        'bisa_ubah': can_edit(request.user),
    })


@login_required
def tabel_revisi(request, pk, versi):
    t = _tabel(pk)
    rev = get_object_or_404(RevisiTabel.objects.select_related('dibuat_oleh'), tabel=t, versi=versi)
    if request.GET.get('ekspor') == '1':
        return _respons_excel(rev.isi, _nama_berkas(t, f' v{versi}'),
                              f'{t.nomor} · versi {versi} · disimpan '
                              f'{timezone.localtime(rev.dibuat_pada):%d-%m-%Y %H:%M}')
    return render(request, 'dokumentasi/tabel_revisi.html', {
        't': t,
        'rev': rev,
        **_konteks_tampilan(request, rev.isi),
        'bisa_ubah': can_edit(request.user),
    })


@login_required
@require_can_edit
@require_POST
def tabel_pulihkan(request, pk, versi):
    t = _tabel(pk)
    rev = get_object_or_404(RevisiTabel, tabel=t, versi=versi)
    try:
        isi = td.bersihkan_isi(rev.isi)
    except td.IsiTidakValid as e:
        messages.error(request, f'Versi {versi} tidak bisa dipulihkan: {e}')
        return redirect('tabel_data_riwayat', pk=t.pk)
    ringkasan, berubah = td.terapkan(t, isi, request.user, ringkasan=f'Dipulihkan ke versi {versi}')
    if berubah:
        _log(request, AuditLog.UPDATE, t, ringkasan)
        messages.success(request, f'Tabel dipulihkan ke isi versi {versi} (sekarang versi {t.versi}).')
    else:
        messages.info(request, f'Isi tabel sudah sama dengan versi {versi} — tidak ada yang diubah.')
    return redirect('tabel_data_detail', pk=t.pk)


@login_required
@require_can_soft_delete
@require_POST
def tabel_hapus(request, pk):
    t = _tabel(pk)
    t.is_deleted = True
    t.deleted_by = request.user
    t.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, t, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'Tabel "{t.judul}" dihapus. Administrator bisa memulihkannya '
                              f'dari Admin → Dokumentasi → Tabel Data.')
    return redirect('tabel_data_list')
