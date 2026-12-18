"""Halaman Lead Measure — progress dihitung `telekomunikasi.py`, view hanya menggambar."""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices.models import ULTG, SiteLocation
from devices.permissions import can_edit, require_can_edit
from fasop.hashids_helper import decode, encode

from . import telekomunikasi as tel
from .forms import MonitoringBateraiForm
from .models import MonitoringBaterai

TAHUN_MIN = 2020
TAB = ('tel1', 'tel2', 'tel3')


def _tahun(nilai):
    sekarang = timezone.localdate().year
    try:
        tahun = int(nilai)
    except (TypeError, ValueError):
        return sekarang
    return tahun if TAHUN_MIN <= tahun <= sekarang + 1 else sekarang


def _ultg(hid):
    pk = decode(hid) if hid else None
    return ULTG.objects.filter(pk=pk).first() if pk else None


def _url_dashboard(tahun, ultg=None, tab=None):
    q = {'tahun': tahun}
    if ultg:
        q['ultg'] = encode(ultg.pk)
    if tab:
        q['tab'] = tab
    return f"{reverse('lead_tel')}?{urlencode(q)}"


@login_required
def telekomunikasi(request):
    tahun = _tahun(request.GET.get('tahun'))
    ultg = _ultg(request.GET.get('ultg'))
    tab = request.GET.get('tab') if request.GET.get('tab') in TAB else TAB[0]
    data = tel.hitung(tahun, ultg)
    for u in data['per_ultg']:
        u['hid'] = encode(u['ultg'].pk) if u['ultg'] else ''
    sekarang = timezone.localdate().year
    grafik = {
        'bulan': list(data['bulan']),
        'linier': data['linier'],
        'seri': [{'label': f"LM {lm['nomor']}", 'judul': lm['judul'], 'warna': lm['warna'],
                  'nilai': lm['kumulatif']} for lm in data['lm']],
    }
    return render(request, 'lead_measure/telekomunikasi.html', {
        **data,
        'grafik': grafik,
        'tab': tab,
        'ultg_pilih': ultg,
        'ultg_hid': encode(ultg.pk) if ultg else '',
        'daftar_ultg': [(encode(u.pk), u.nama) for u in ULTG.objects.order_by('nama')],
        'daftar_tahun': list(range(sekarang + 1, TAHUN_MIN - 1, -1)),
        'tahun_berjalan': tahun == sekarang,
        # Target linier s.d. bulan berjalan (100 % untuk tahun yang sudah lewat).
        'target_kini': (data['linier'][timezone.localdate().month - 1] if tahun == sekarang
                        else (100.0 if tahun < sekarang else 0.0)),
        'bisa_ubah': can_edit(request.user),
    })


def _ringkas_perubahan(lama, baru):
    label = {f.name: f.verbose_name for f in MonitoringBaterai._meta.fields}
    teks = []
    for f in MonitoringBateraiForm.Meta.fields:
        a = getattr(lama, f) if lama else None
        b = getattr(baru, f)
        if (a or '') != (b or ''):
            if f == 'status':
                a = lama.get_status_display() if lama else '-'
                b = baru.get_status_display()
            teks.append(f'{label[f]}: {a or "-"} → {b or "-"}')
    return '; '.join(teks)


@login_required
@require_can_edit
def baterai_ubah(request, pk):
    site = get_object_or_404(SiteLocation, pk=pk)
    tahun = _tahun(request.POST.get('tahun') or request.GET.get('tahun'))
    ultg = _ultg(request.POST.get('ultg') or request.GET.get('ultg'))
    kembali = _url_dashboard(tahun, ultg, 'tel2')

    catatan = MonitoringBaterai.objects.filter(lokasi=site).first()
    if catatan is None and tel.kunci_lokasi(site.nama) not in tel.gi_target_baterai():
        messages.error(request, f'{site.nama} tidak punya rectifier 48 V di data Peralatan, '
                                'jadi bukan target LM Monitoring Baterai.')
        return redirect(kembali)

    if request.method == 'POST':
        with transaction.atomic():
            catatan = MonitoringBaterai.objects.select_for_update().filter(lokasi=site).first()
            lama = MonitoringBaterai.objects.get(pk=catatan.pk) if catatan else None
            form = MonitoringBateraiForm(request.POST, instance=catatan)
            if form.is_valid():
                obj = form.save(commit=False)
                obj.lokasi = site
                if lama is None:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                perubahan = _ringkas_perubahan(lama, obj)
                if perubahan:
                    log_action(request, AuditLog.UPDATE if lama else AuditLog.CREATE, 'lead_measure',
                               'MonitoringBaterai', obj.pk, f'{site.nama} — {obj.get_status_display()}',
                               perubahan)
                messages.success(request, f'Monitoring baterai {site.nama} tersimpan.')
                return redirect(kembali)
    else:
        form = MonitoringBateraiForm(instance=catatan)

    return render(request, 'lead_measure/baterai_form.html', {
        'form': form,
        'site': site,
        'catatan': catatan,
        'tahun': tahun,
        'ultg_hid': encode(ultg.pk) if ultg else '',
        'kembali': kembali,
        'jumlah_rectifier': sum(1 for d in tel.perangkat_rectifier() if tel.kunci_lokasi(d.lokasi) == tel.kunci_lokasi(site.nama)),
    })
