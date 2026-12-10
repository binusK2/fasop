"""
kWh Meter — dashboard aset, daftar, CRUD meter, dan input pembacaan stand.

Semua view dijaga require_can_kelola_kwh (superuser, Teknisi, Meter —
aturannya di UserProfile.bisa_kelola_kwh). Role Meter sendiri dikurung ke
/kwh-meter/ oleh devices.middleware.MeterAccessMiddleware.
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from auditlog.utils import log_action as _audit
from devices.models import SiteLocation
from devices.permissions import can_delete, require_can_kelola_kwh, require_can_delete

from .forms import KwhMeterForm, PembacaanKwhForm
from .models import KwhMeter, PembacaanKwh
from .pembacaan import LABEL_STAND, dengan_selisih, kolom_aktif, pembacaan_sebelum

PER_HALAMAN = 25
PER_HALAMAN_BACA = 20

# LANGUAGE_CODE FASOP en-us, jadi filter |date menulis "December"; judul
# berbentuk kalimat memakai nama bulan Indonesia dari sini.
BULAN = ('Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli',
         'Agustus', 'September', 'Oktober', 'November', 'Desember')



def _aktif():
    return KwhMeter.objects.filter(is_deleted=False)


def _awal_bulan():
    return timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _label_bulan(waktu):
    return f'{BULAN[waktu.month - 1]} {waktu.year}'


def _dengan_baca_terakhir(qs):
    """Anotasi waktu pembacaan terakhir per meter — satu subquery, bukan query per baris."""
    terakhir = (PembacaanKwh.objects.filter(meter=OuterRef('pk'))
                .order_by('-waktu_baca', '-pk'))
    return qs.annotate(
        baca_terakhir=Subquery(terakhir.values('waktu_baca')[:1]),
    )


# ════════════════════════════════════════════════════════════════════
# DASHBOARD ASET
# ════════════════════════════════════════════════════════════════════

@login_required
@require_can_kelola_kwh
def dashboard(request):
    qs = _aktif()
    hari_ini = timezone.localdate()
    batas_segera = hari_ini + timedelta(days=KwhMeter.TERA_SEGERA_HARI)
    awal_bulan = _awal_bulan()

    status = dict(qs.values_list('status_operasi').annotate(n=Count('id')))
    total = sum(status.values())

    operasi = qs.filter(status_operasi='operasi')
    sudah_baca = operasi.filter(pembacaan_set__waktu_baca__gte=awal_bulan).distinct().count()
    jml_operasi = status.get('operasi', 0)

    tera_lewat = qs.filter(tera_berikutnya__lt=hari_ini).count()
    tera_segera = qs.filter(tera_berikutnya__gte=hari_ini, tera_berikutnya__lte=batas_segera).count()
    tera_kosong = qs.filter(tera_berikutnya__isnull=True).count()

    label_fungsi = dict(KwhMeter.FUNGSI_CHOICES)
    per_fungsi = [
        {'kode': r['fungsi'], 'label': label_fungsi.get(r['fungsi'], r['fungsi']),
         'total': r['n'], 'warna': KwhMeter.WARNA_FUNGSI.get(r['fungsi'], '#64748b'),
         'pct': round(r['n'] / total * 100) if total else 0}
        for r in qs.values('fungsi').annotate(n=Count('id')).order_by('-n')
    ]
    per_merk = list(qs.values('merk').annotate(n=Count('id')).order_by('-n', 'merk')[:8])

    # Rekap per lokasi: jumlah, gangguan, dan meter operasi yang belum dibaca bulan ini.
    per_lokasi = (
        qs.values('lokasi_id', 'lokasi__nama', 'lokasi__branch__nama')
        .annotate(
            total=Count('id', distinct=True),
            operasi=Count('id', filter=Q(status_operasi='operasi'), distinct=True),
            gangguan=Count('id', filter=Q(status_operasi='gangguan'), distinct=True),
            sudah_baca=Count('id', distinct=True, filter=Q(
                status_operasi='operasi', pembacaan_set__waktu_baca__gte=awal_bulan)),
        )
        .order_by('lokasi__nama')
    )
    per_lokasi = [{**r, 'belum_baca': r['operasi'] - r['sudah_baca']} for r in per_lokasi]

    perhatian = (
        qs.filter(Q(status_operasi='gangguan') | Q(tera_berikutnya__lt=hari_ini))
        .select_related('lokasi').order_by('tera_berikutnya', 'lokasi__nama')[:10]
    )
    baca_terbaru = (
        PembacaanKwh.objects.filter(meter__is_deleted=False)
        .select_related('meter', 'meter__lokasi', 'dibaca_oleh')[:8]
    )

    return render(request, 'kwh_meter/dashboard.html', {
        'total': total,
        'jml_operasi': jml_operasi,
        'jml_gangguan': status.get('gangguan', 0),
        'jml_tidak_operasi': status.get('tidak_operasi', 0),
        'sudah_baca': sudah_baca,
        'belum_baca': jml_operasi - sudah_baca,
        'pct_baca': round(sudah_baca / jml_operasi * 100) if jml_operasi else 0,
        'tera_lewat': tera_lewat,
        'tera_segera': tera_segera,
        'tera_kosong': tera_kosong,
        'tera_segera_hari': KwhMeter.TERA_SEGERA_HARI,
        'jml_lokasi': len(per_lokasi),
        'per_fungsi': per_fungsi,
        'per_merk': per_merk,
        'per_lokasi': per_lokasi,
        'perhatian': perhatian,
        'baca_terbaru': baca_terbaru,
        'bulan_ini': _label_bulan(awal_bulan),
        # Dikirim lewat json_script di template, bukan disusun di <script>.
        'chart_fungsi': {
            'label': [r['label'] for r in per_fungsi],
            'nilai': [r['total'] for r in per_fungsi],
            'warna': [r['warna'] for r in per_fungsi],
        },
        'chart_merk': {
            'label': [r['merk'] or '(kosong)' for r in per_merk],
            'nilai': [r['n'] for r in per_merk],
        },
    })


# ════════════════════════════════════════════════════════════════════
# DAFTAR & CRUD METER
# ════════════════════════════════════════════════════════════════════

@login_required
@require_can_kelola_kwh
def meter_list(request):
    qs = _aktif().select_related('lokasi', 'lokasi__branch')

    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(Q(nama__icontains=q) | Q(nomor_meter__icontains=q)
                       | Q(serial_number__icontains=q) | Q(merk__icontains=q)
                       | Q(tipe__icontains=q) | Q(lokasi__nama__icontains=q))

    lokasi = request.GET.get('lokasi', '').strip()
    if lokasi.isdigit():
        qs = qs.filter(lokasi_id=int(lokasi))

    fungsi = request.GET.get('fungsi', '').strip()
    if fungsi in dict(KwhMeter.FUNGSI_CHOICES):
        qs = qs.filter(fungsi=fungsi)

    status = request.GET.get('status', '').strip()
    if status in dict(KwhMeter.STATUS_CHOICES):
        qs = qs.filter(status_operasi=status)

    hari_ini = timezone.localdate()
    tera = request.GET.get('tera', '').strip()
    if tera == 'lewat':
        qs = qs.filter(tera_berikutnya__lt=hari_ini)
    elif tera == 'segera':
        qs = qs.filter(tera_berikutnya__gte=hari_ini,
                       tera_berikutnya__lte=hari_ini + timedelta(days=KwhMeter.TERA_SEGERA_HARI))
    elif tera == 'kosong':
        qs = qs.filter(tera_berikutnya__isnull=True)

    qs = _dengan_baca_terakhir(qs)
    baca = request.GET.get('baca', '').strip()
    awal_bulan = _awal_bulan()
    if baca == 'belum':
        qs = qs.filter(status_operasi='operasi').filter(
            Q(baca_terakhir__isnull=True) | Q(baca_terakhir__lt=awal_bulan))
    elif baca == 'sudah':
        qs = qs.filter(baca_terakhir__gte=awal_bulan)

    halaman = Paginator(qs.order_by('lokasi__nama', 'nama'), PER_HALAMAN).get_page(request.GET.get('page'))

    salinan = request.GET.copy()
    salinan.pop('page', None)
    return render(request, 'kwh_meter/meter_list.html', {
        'halaman': halaman,
        'jumlah': halaman.paginator.count,
        'lokasi_list': SiteLocation.objects.order_by('nama').only('id', 'nama'),
        'fungsi_choices': KwhMeter.FUNGSI_CHOICES,
        'status_choices': KwhMeter.STATUS_CHOICES,
        'f': {'q': q, 'lokasi': lokasi, 'fungsi': fungsi, 'status': status,
              'tera': tera, 'baca': baca},
        'ada_filter': any([q, lokasi, fungsi, status, tera, baca]),
        'querystring': salinan.urlencode(),
        'awal_bulan': awal_bulan,
        'label_awal_bulan': f'1 {_label_bulan(awal_bulan)}',
    })


def _ringkas_perubahan(form):
    return ', '.join(form.changed_data) if form.changed_data else 'tanpa perubahan field'


@login_required
@require_can_kelola_kwh
def meter_create(request):
    awal = {}
    lokasi = request.GET.get('lokasi', '')
    if lokasi.isdigit():
        awal['lokasi'] = int(lokasi)
    form = KwhMeterForm(request.POST or None, request.FILES or None, initial=awal)
    if request.method == 'POST' and form.is_valid():
        meter = form.save(commit=False)
        meter.created_by = request.user
        meter.save()
        _audit(request, 'create', 'kwh_meter', 'kWh Meter', meter.pk, str(meter),
               f'Fungsi: {meter.get_fungsi_display()} | Merk: {meter.merk}')
        messages.success(request, f'kWh Meter "{meter.nama}" berhasil ditambahkan.')
        return redirect('kwh_meter:meter_detail', hid=meter.pk)
    return render(request, 'kwh_meter/meter_form.html', {'form': form, 'mode': 'create'})


@login_required
@require_can_kelola_kwh
def meter_edit(request, hid):
    meter = get_object_or_404(KwhMeter, pk=hid, is_deleted=False)
    form = KwhMeterForm(request.POST or None, request.FILES or None, instance=meter)
    if request.method == 'POST' and form.is_valid():
        form.save()
        _audit(request, 'update', 'kwh_meter', 'kWh Meter', meter.pk, str(meter),
               f'Diubah: {_ringkas_perubahan(form)}')
        messages.success(request, f'kWh Meter "{meter.nama}" berhasil diperbarui.')
        return redirect('kwh_meter:meter_detail', hid=meter.pk)
    return render(request, 'kwh_meter/meter_form.html', {'form': form, 'mode': 'edit', 'meter': meter})


@login_required
@require_can_kelola_kwh
def meter_detail(request, hid):
    meter = get_object_or_404(KwhMeter.objects.select_related('lokasi', 'lokasi__branch', 'created_by'),
                              pk=hid, is_deleted=False)
    kolom = kolom_aktif(meter)
    halaman = Paginator(meter.pembacaan_set.select_related('dibaca_oleh'),
                        PER_HALAMAN_BACA).get_page(request.GET.get('page'))
    baris = list(halaman.object_list)
    sebelum = pembacaan_sebelum(baris[-1]) if baris else None
    baris = dengan_selisih(meter, baris, kolom, sebelum)
    if halaman.number == 1:
        terakhir = baris[0] if baris else None
    else:
        terakhir = meter.pembacaan_set.first()
        if terakhir:
            dengan_selisih(meter, [terakhir], kolom)

    return render(request, 'kwh_meter/meter_detail.html', {
        'meter': meter,
        'halaman': halaman,
        'baris': baris,
        'kolom': [{'field': f, 'label': LABEL_STAND[f][0], 'satuan': LABEL_STAND[f][1]} for f in kolom],
        'terakhir': terakhir,
        'jml_baca': halaman.paginator.count,
        'form_baca': PembacaanKwhForm(),
        'faktor_satu': meter.faktor_kali == 1,
        'bisa_hapus_baca': can_delete(request.user),
    })


@login_required
@require_can_kelola_kwh
@require_POST
def meter_delete(request, hid):
    """Soft delete — baris tetap ada dan bisa dipulihkan dari site admin."""
    meter = get_object_or_404(KwhMeter, pk=hid, is_deleted=False)
    meter.is_deleted = True
    meter.deleted_by = request.user
    meter.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _audit(request, 'delete', 'kwh_meter', 'kWh Meter', meter.pk, str(meter), 'Soft delete')
    messages.success(request, f'kWh Meter "{meter.nama}" dihapus. Administrator dapat memulihkannya.')
    return redirect('kwh_meter:meter_list')


# ════════════════════════════════════════════════════════════════════
# PEMBACAAN STAND
# ════════════════════════════════════════════════════════════════════

@login_required
@require_can_kelola_kwh
@require_POST
def pembacaan_tambah(request, hid):
    meter = get_object_or_404(KwhMeter, pk=hid, is_deleted=False)
    form = PembacaanKwhForm(request.POST, request.FILES)
    if form.is_valid():
        baca = form.save(commit=False)
        baca.meter = meter
        baca.dibaca_oleh = request.user
        baca.save()
        _audit(request, 'create', 'kwh_meter', 'Pembacaan kWh', baca.pk, str(baca),
               ' | '.join(f'{LABEL_STAND[f][0]}: {getattr(baca, f)}'
                          for f in PembacaanKwh.FIELD_STAND if getattr(baca, f) is not None))
        messages.success(request, 'Pembacaan berhasil disimpan.')
        return redirect('kwh_meter:meter_detail', hid=meter.pk)

    # Form tidak valid: tampilkan di halaman sendiri supaya isian tidak hilang.
    return render(request, 'kwh_meter/pembacaan_form.html', {
        'form': form, 'meter': meter, 'mode': 'create',
    }, status=400)


@login_required
@require_can_kelola_kwh
def pembacaan_edit(request, hid):
    baca = get_object_or_404(PembacaanKwh.objects.select_related('meter', 'meter__lokasi'),
                             pk=hid, meter__is_deleted=False)
    form = PembacaanKwhForm(request.POST or None, request.FILES or None, instance=baca)
    if request.method == 'POST' and form.is_valid():
        form.save()
        _audit(request, 'update', 'kwh_meter', 'Pembacaan kWh', baca.pk, str(baca),
               f'Diubah: {_ringkas_perubahan(form)}')
        messages.success(request, 'Pembacaan berhasil diperbarui.')
        return redirect('kwh_meter:meter_detail', hid=baca.meter_id)
    return render(request, 'kwh_meter/pembacaan_form.html', {
        'form': form, 'meter': baca.meter, 'baca': baca, 'mode': 'edit',
    })


@login_required
@require_can_kelola_kwh
@require_can_delete
@require_POST
def pembacaan_hapus(request, hid):
    """Hapus PERMANEN satu pembacaan — superuser saja (aturan can_delete).
    Salah ketik cukup dikoreksi lewat Edit oleh role Meter/Teknisi."""
    baca = get_object_or_404(PembacaanKwh, pk=hid)
    meter_id, teks = baca.meter_id, str(baca)
    baca.delete()
    _audit(request, 'delete', 'kwh_meter', 'Pembacaan kWh', hid, teks, 'Hapus permanen')
    messages.success(request, 'Pembacaan dihapus.')
    return redirect('kwh_meter:meter_detail', hid=meter_id)
