"""Halaman Lead Measure — angka dihitung ``progress.py``/``umum.py``, view hanya menggambar.

Dashboard (``/lead-measure/``) memuat progress semua bidang; halaman tiap bidang
(``/lead-measure/telekomunikasi/``, ``/lead-measure/prosis/``) hanya memuat datanya.
"""
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices.models import ULTG, SiteLocation
from devices.permissions import (_forbidden, can_edit, can_soft_delete, require_can_edit,
                                 require_can_soft_delete)
from devices.ttd import bisa_ttd, nama_ttd
from fasop.hashids_helper import decode, encode
from notifikasi.views import notif_ke_am

from . import progress
from . import telekomunikasi as tel
from .forms import MonitoringBateraiForm, ScanKitForm
from .models import MonitoringBaterai, ScanKit, TargetLeadMeasure
from .umum import kunci_lokasi

TAHUN_MIN = 2020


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


def _url(nama, tahun, ultg=None, **lain):
    q = {'tahun': tahun}
    if ultg:
        q['ultg'] = encode(ultg.pk)
    q.update({k: v for k, v in lain.items() if v})
    return f"{reverse(nama)}?{urlencode(q)}"


def _konteks_saring(request, tahun, ultg):
    sekarang = timezone.localdate().year
    return {
        'tahun': tahun,
        'ultg_pilih': ultg,
        'ultg_hid': encode(ultg.pk) if ultg else '',
        'daftar_ultg': [(encode(u.pk), u.nama) for u in ULTG.objects.order_by('nama')],
        'daftar_tahun': list(range(sekarang + 1, TAHUN_MIN - 1, -1)),
        'tahun_berjalan': tahun == sekarang,
        # Target linier s.d. bulan berjalan (100 % untuk tahun yang sudah lewat).
        'target_kini': (round(timezone.localdate().month * 100 / 12, 1) if tahun == sekarang
                        else (100.0 if tahun < sekarang else 0.0)),
        'bisa_ubah': can_edit(request.user),
        'bisa_hapus': can_soft_delete(request.user),
        'bisa_ttd_am': bisa_ttd(request.user, 'am'),
    }


@login_required
def dashboard(request):
    tahun = _tahun(request.GET.get('tahun'))
    ultg = _ultg(request.GET.get('ultg'))
    data = progress.hitung(tahun, ultg)
    for b in data['bidang']:
        for u in b['per_ultg']:
            u['hid'] = encode(u['ultg'].pk) if u['ultg'] else ''
        b['grafik'] = {
            'bulan': list(data['bulan']),
            'linier': data['linier'],
            # LM tanpa target (mis. SCAN KIT yang targetnya belum diisi) tidak punya garis.
            'seri': [{'label': f"LM {lm['nomor']} {lm['singkat']}", 'warna': lm['warna'], 'nilai': lm['kumulatif']}
                     for lm in b['lm'] if any(v is not None for v in lm['kumulatif'])],
        }
        b['ada_sebelum'] = any(lm['rekap']['sebelum'] for lm in b['lm'])
        b['grafik_id'] = f"grafik-{b['kode']}"
    return render(request, 'lead_measure/dashboard.html', {
        **data,
        **_konteks_saring(request, tahun, ultg),
    })


def _halaman_data(request, modul):
    tahun = _tahun(request.GET.get('tahun'))
    ultg = _ultg(request.GET.get('ultg'))
    data = progress.hitung_bidang(modul, tahun, ultg)
    kode_lm = [lm['kode'] for lm in data['lm']]
    tab = request.GET.get('tab') if request.GET.get('tab') in kode_lm else kode_lm[0]
    return render(request, 'lead_measure/data.html', {
        **data,
        **_konteks_saring(request, tahun, ultg),
        'tab': tab,
        'lm_aktif': next(lm for lm in data['lm'] if lm['kode'] == tab),
    })


@login_required
def telekomunikasi(request):
    return _halaman_data(request, progress.bidang('tel'))


@login_required
def prosis(request):
    return _halaman_data(request, progress.bidang('pro'))


# ─────────────────────────────────────────────────────────────────────
# Target manual per LM per tahun
# ─────────────────────────────────────────────────────────────────────
def _baca_target(teks):
    """'' → None (ikuti populasi); bilangan bulat ≥ 1 → angka; selain itu ValueError.
    Titik pemisah ribuan ("1.200") diterima karena begitulah angka diketik di sini."""
    teks = (str(teks) if teks is not None else '').strip().replace('.', '')
    if not teks:
        return None
    nilai = int(teks)
    if nilai < 1:
        raise ValueError
    return nilai


def _label_target(nilai):
    return 'populasi' if nilai is None else str(nilai)


@login_required
@require_can_edit
def target_ubah(request):
    tahun = _tahun(request.POST.get('tahun') or request.GET.get('tahun'))
    lama = {t.kode: t for t in TargetLeadMeasure.objects.filter(tahun=tahun)}
    # Populasi & realisasi dihitung tanpa target manual, supaya kolom pembandingnya tidak
    # ikut berubah oleh isian di halaman ini.
    ringkasan = {lm['kode']: lm for b in progress.hitung(tahun)['bidang'] for lm in b['lm']}
    post = request.method == 'POST'
    baris, galat = [], {}
    for modul, lm in progress.semua_lm():
        r = ringkasan[lm['kode']]
        t = lama.get(lm['kode'])
        baris.append({
            'bidang': modul.NAMA, 'lm': lm, 'populasi': r['populasi'], 'realisasi': r['realisasi'],
            'target': (request.POST.get(f"target_{lm['kode']}", '') if post
                       else ('' if not t or t.target is None else t.target)),
            'keterangan': (request.POST.get(f"ket_{lm['kode']}", '') if post else (t.keterangan if t else '')),
        })

    if post:
        nilai = {}
        for b in baris:
            try:
                nilai[b['lm']['kode']] = (_baca_target(b['target']), (b['keterangan'] or '').strip()[:255])
            except ValueError:
                galat[b['lm']['kode']] = 'Isi bilangan bulat minimal 1, atau kosongkan untuk mengikuti populasi.'
        for b in baris:
            b['galat'] = galat.get(b['lm']['kode'])
        if not galat:
            perubahan = []
            with transaction.atomic():
                for b in baris:
                    kode = b['lm']['kode']
                    target, ket = nilai[kode]
                    t = lama.get(kode)
                    sebelum = (t.target, t.keterangan) if t else (None, '')
                    if (target, ket) == sebelum:
                        continue
                    if target is None and not ket:
                        TargetLeadMeasure.objects.filter(kode=kode, tahun=tahun).delete()
                    else:
                        TargetLeadMeasure.objects.update_or_create(
                            kode=kode, tahun=tahun,
                            defaults={'target': target, 'keterangan': ket, 'updated_by': request.user})
                    teks = f"{b['bidang']} LM {b['lm']['nomor']} ({b['lm']['singkat']}): "
                    teks += f"{_label_target(sebelum[0])} → {_label_target(target)}"
                    if ket != sebelum[1]:
                        teks += f" [keterangan: {ket or '-'}]"
                    perubahan.append(teks)
            if perubahan:
                log_action(request, AuditLog.UPDATE, 'lead_measure', 'TargetLeadMeasure', tahun,
                           f'Target Lead Measure {tahun}', '; '.join(perubahan))
                messages.success(request, f'Target Lead Measure {tahun} tersimpan.')
            else:
                messages.info(request, 'Tidak ada target yang berubah.')
            return redirect(_url('lead_dashboard', tahun))

    sekarang = timezone.localdate().year
    return render(request, 'lead_measure/target_form.html', {
        'tahun': tahun,
        'baris': baris,
        'ada_galat': bool(galat),
        'daftar_tahun': list(range(sekarang + 1, TAHUN_MIN - 1, -1)),
        'kembali': _url('lead_dashboard', tahun),
    })


# ─────────────────────────────────────────────────────────────────────
# LM Telekomunikasi 2 — isian manual monitoring baterai
# ─────────────────────────────────────────────────────────────────────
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
    kembali = _url('lead_tel', tahun, ultg, tab='tel2')

    catatan = MonitoringBaterai.objects.filter(lokasi=site).first()
    if catatan is None and kunci_lokasi(site.nama) not in tel.gi_target_baterai():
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
        'jumlah_rectifier': sum(1 for d in tel.perangkat_rectifier()
                                if kunci_lokasi(d.lokasi) == kunci_lokasi(site.nama)),
    })


# ─────────────────────────────────────────────────────────────────────
# LM Prosis 2 — isian kegiatan SCAN KIT
# ─────────────────────────────────────────────────────────────────────
def _kembali_scan(request, tahun=None):
    ultg = _ultg(request.POST.get('ultg') or request.GET.get('ultg'))
    tahun = _tahun(tahun or request.POST.get('tahun') or request.GET.get('tahun'))
    return _url('lead_pro', tahun, ultg, tab='pro2')


def _repr_scan(scan):
    return f'SCAN KIT {scan.lokasi.nama} {scan.tanggal:%d-%m-%Y}'


def _perubahan_scan(lama, baru):
    label = {f.name: f.verbose_name for f in ScanKit._meta.fields}
    teks = []
    for f in ScanKitForm.Meta.fields:
        a = getattr(lama, f) if lama else None
        b = getattr(baru, f)
        if f == 'lokasi':
            a, b = (a.nama if a else None), b.nama
        if (a or '') != (b or ''):
            if f == 'tanggal':
                a, b = (a.strftime('%d-%m-%Y') if a else None), b.strftime('%d-%m-%Y')
            teks.append(f'{label[f]}: {a or "-"} → {b or "-"}')
    return '; '.join(teks)


def _scan_form(request, scan):
    baru = scan is None
    kembali = _kembali_scan(request, None if baru else scan.tanggal.year)
    if request.method == 'POST':
        form = None
        with transaction.atomic():
            if not baru:
                # Dikunci dulu: TTD AM yang masuk bersamaan tidak boleh menyelip di tengah simpan.
                scan = ScanKit.objects.select_for_update().select_related('lokasi').get(pk=scan.pk)
                if scan.sudah_ttd:
                    messages.error(request, 'Isian ini baru saja di-TTD AM dan terkunci.')
                    return redirect(kembali)
            lama = None if baru else ScanKit.objects.select_related('lokasi').get(pk=scan.pk)
            form = ScanKitForm(request.POST, instance=scan)
            if form.is_valid():
                obj = form.save(commit=False)
                if baru:
                    obj.created_by = request.user
                obj.updated_by = request.user
                obj.save()
                perubahan = _perubahan_scan(lama, obj)
                if baru or perubahan:
                    log_action(request, AuditLog.CREATE if baru else AuditLog.UPDATE, 'lead_measure', 'ScanKit',
                               obj.pk, _repr_scan(obj), perubahan)
        if form.is_valid():
            if baru:
                notif_ke_am('lead_ttd_am', f'{_repr_scan(obj)} Menunggu TTD AM',
                            f'{obj.jumlah} unit di-scan oleh {obj.pelaksana}. Mohon diperiksa dan ditandatangani.',
                            url=_url('lead_pro', obj.tanggal.year, tab='pro2'))
            messages.success(request, f'{_repr_scan(obj)} tersimpan.')
            ultg = _ultg(request.POST.get('ultg'))
            return redirect(_url('lead_pro', obj.tanggal.year, ultg, tab='pro2'))
    else:
        form = ScanKitForm(instance=scan, initial={'tanggal': timezone.localdate()} if baru else None)

    ultg = _ultg(request.POST.get('ultg') or request.GET.get('ultg'))
    return render(request, 'lead_measure/scan_form.html', {
        'form': form,
        'scan': scan,
        'kembali': kembali,
        'tahun': _tahun(request.POST.get('tahun') or request.GET.get('tahun')),
        'ultg_hid': encode(ultg.pk) if ultg else '',
    })


@login_required
@require_can_edit
def scan_baru(request):
    return _scan_form(request, None)


@login_required
@require_can_edit
def scan_ubah(request, pk):
    scan = get_object_or_404(ScanKit.objects.select_related('lokasi'), pk=pk, is_deleted=False)
    if scan.sudah_ttd:
        messages.error(request, 'Isian ini sudah di-TTD AM dan terkunci. Batalkan TTD-nya dulu untuk mengubah.')
        return redirect(_kembali_scan(request, scan.tanggal.year))
    return _scan_form(request, scan)


@login_required
@require_can_soft_delete
@require_POST
def scan_hapus(request, pk):
    with transaction.atomic():
        scan = get_object_or_404(ScanKit.objects.select_for_update().select_related('lokasi'),
                                 pk=pk, is_deleted=False)
        if scan.sudah_ttd:
            messages.error(request, 'Isian yang sudah di-TTD AM tidak bisa dihapus. Batalkan TTD-nya dulu.')
        else:
            scan.is_deleted = True
            scan.deleted_by = request.user
            scan.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
            log_action(request, AuditLog.DELETE, 'lead_measure', 'ScanKit', scan.pk, _repr_scan(scan),
                       f'{scan.jumlah} unit · pelaksana {scan.pelaksana}')
            messages.success(request, f'{_repr_scan(scan)} dihapus (bisa dipulihkan dari Admin).')
    return redirect(_kembali_scan(request, scan.tanggal.year))


@login_required
@require_POST
def scan_ttd(request, pk):
    if not bisa_ttd(request.user, 'am'):
        return _forbidden(request, 'Hanya Asisten Manager yang bisa menandatangani isian SCAN KIT.')
    with transaction.atomic():
        scan = get_object_or_404(ScanKit.objects.select_for_update().select_related('lokasi'),
                                 pk=pk, is_deleted=False)
        if scan.sudah_ttd:
            messages.info(request, f'{_repr_scan(scan)} sudah ditandatangani {scan.ttd_am_nama}.')
        else:
            scan.ttd_am = request.user
            scan.ttd_am_nama = nama_ttd(request.user)
            scan.ttd_am_at = timezone.now()
            scan.save(update_fields=['ttd_am', 'ttd_am_nama', 'ttd_am_at', 'updated_at'])
            log_action(request, AuditLog.UPDATE, 'lead_measure', 'ScanKit', scan.pk, _repr_scan(scan),
                       f'TTD AM oleh {scan.ttd_am_nama}')
            messages.success(request, f'{_repr_scan(scan)} ditandatangani.')
    return redirect(_kembali_scan(request, scan.tanggal.year))


@login_required
@require_POST
def scan_batal_ttd(request, pk):
    with transaction.atomic():
        scan = get_object_or_404(ScanKit.objects.select_for_update().select_related('lokasi'),
                                 pk=pk, is_deleted=False)
        if not scan.sudah_ttd:
            messages.info(request, f'{_repr_scan(scan)} belum ditandatangani.')
        elif not (request.user.is_superuser or scan.ttd_am_id == request.user.pk):
            return _forbidden(request, 'TTD hanya bisa dibatalkan oleh penanda tangannya atau superuser.')
        else:
            nama = scan.ttd_am_nama
            scan.ttd_am, scan.ttd_am_nama, scan.ttd_am_at = None, '', None
            scan.save(update_fields=['ttd_am', 'ttd_am_nama', 'ttd_am_at', 'updated_at'])
            log_action(request, AuditLog.UPDATE, 'lead_measure', 'ScanKit', scan.pk, _repr_scan(scan),
                       f'TTD AM {nama} dibatalkan')
            messages.success(request, f'TTD {_repr_scan(scan)} dibatalkan — isian bisa diubah lagi.')
    return redirect(_kembali_scan(request, scan.tanggal.year))
