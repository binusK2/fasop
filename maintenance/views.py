from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse, resolve, Resolver404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.views.decorators.clickjacking import xframe_options_exempt, xframe_options_sameorigin
from devices.permissions import require_can_edit, require_can_delete, require_can_soft_delete, is_viewer_only
from .models import Maintenance, MaintenancePLC, MaintenanceRouter, MaintenanceRadio, MaintenanceRepeater, MaintenanceVoIP, MaintenanceMux, MaintenanceRectifier, MaintenanceTeleproteksi, MaintenanceGenset, MaintenanceRTU, MaintenanceSAS, MaintenanceRTUGeneric, MaintenanceBCU, MaintenanceRoIP, MaintenanceUPS, MaintenanceFrequencyRelay, MaintenanceMasterTrip, MaintenanceDFR, MaintenanceMasterStation, BeritaAcaraRecord, BeritaAcaraEviden
from .models import JENIS_MASTER_STATION
from .forms import PESAN_PELAKSANA_WAJIB, bersihkan_pelaksana
from . import catu_daya
from .forms import MaintenanceForm, MaintenancePLCForm, MaintenanceRouterForm, MaintenanceRadioForm, MaintenanceRepeaterForm, MaintenanceVoIPForm, MaintenanceMuxForm, MaintenanceRectifierForm, MaintenanceTeleproteksiForm, MaintenanceGensetForm, MaintenanceRTUForm, MaintenanceSASForm, MaintenanceRTUGenericForm, MaintenanceBCUForm, MaintenanceRoIPForm, MaintenanceUPSForm, MaintenanceFrequencyRelayForm, MaintenanceMasterTripForm, MaintenanceDFRForm, MaintenanceMasterStationForm
from devices.models import Device, DeviceType
from gangguan.models import Gangguan
from inspection.models import InspectionCatuDaya
from django.core.exceptions import ObjectDoesNotExist
from django.db.models import Q, Count
from django.core.paginator import Paginator
from django.db.models.functions import Trim
from django.http import HttpResponse
from io import BytesIO
import os
import openpyxl
import json
from datetime import date as date_cls
from django.utils import timezone as dj_timezone
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from datetime import date
from auditlog.utils import log_action as _audit
from django.core.files.base import ContentFile
import logging

logger = logging.getLogger(__name__)
from django.utils.encoding import iri_to_uri
from django.utils.http import url_has_allowed_host_and_scheme
from urllib.parse import urlencode, urlparse

# Jumlah baris per halaman untuk daftar panjang (Semua Pemeliharaan, tabel
# detail Laporan Pemeliharaan). Satu aturan, supaya kedua halaman tidak
# diam-diam berbeda.
BARIS_PER_HALAMAN = 50


# ── Tombol "Kembali" di form pemeliharaan ─────────────────────────────
# Form dibuka dari beberapa tempat (detail perangkat, Jadwal Pemeliharaan), dan
# tujuan tombol Kembali ikut asalnya. Asal dikirim sebagai ?dari=<path>.
#
# Sengaja BUKAN 'next': field POST 'next' dulu dipakai tombol "Simpan & Cetak
# PDF" (sudah dihapus); 'dari' juga tidak bentrok dengan ?next= milik login.
LABEL_ASAL_KEMBALI = {
    'jadwal_detail':    'Kembali ke Jadwal',
    'jadwal_list':      'Kembali ke Jadwal',
    'device_view':      'Kembali ke Perangkat',
    'maintenance_list': 'Kembali ke Daftar',
}


def _asal_kembali(request):
    """Path asal yang boleh dipakai tombol Kembali, atau None.

    Nilainya datang dari URL, jadi WAJIB divalidasi: tanpa
    url_has_allowed_host_and_scheme, ?dari=https://situs-lain/ akan mengubah
    tombol Kembali jadi open redirect.
    """
    asal = request.POST.get('dari') or request.GET.get('dari') or ''
    if not asal:
        return None
    if not url_has_allowed_host_and_scheme(
            asal, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return None
    return iri_to_uri(asal)


def _konteks_kembali(request, device=None, maintenance=None):
    """Konteks tombol Kembali — dipakai SEMUA template form per jenis.

    Label diambil dari nama route asal, bukan dari querystring, supaya teks
    tombol tidak bisa disetir dari URL.
    """
    asal = _asal_kembali(request)
    if asal:
        label = 'Kembali'
        try:
            label = LABEL_ASAL_KEMBALI.get(resolve(urlparse(asal).path).url_name, 'Kembali')
        except Resolver404:
            pass
        return {'dari': asal, 'kembali_url': asal, 'kembali_label': label}

    if maintenance is not None:
        return {'dari': '', 'kembali_url': reverse('maintenance_view', args=[maintenance.pk]),
                'kembali_label': 'Kembali ke Detail'}
    if device is not None:
        return {'dari': '', 'kembali_url': reverse('device_view', args=[device.pk]),
                'kembali_label': 'Kembali ke Perangkat'}
    return {'dari': '', 'kembali_url': reverse('maintenance_list'),
            'kembali_label': 'Kembali ke Daftar'}


def _sync_device_photo_from_maintenance(maintenance):
    """
    Salin foto maintenance (Maintenance.photo) ke foto utama perangkat
    (Device.foto). Dipanggil saat checkbox 'Perbarui Foto Peralatan' diceklis.
    """
    if not maintenance.photo or not maintenance.device:
        return
    device = maintenance.device
    try:
        maintenance.photo.open('rb')
        content = maintenance.photo.read()
    finally:
        maintenance.photo.close()
    filename = os.path.basename(maintenance.photo.name)
    device.foto.save(filename, ContentFile(content), save=True)


# ─────────────────────────────────────────────────────────────────────
# MAPPING: nama jenis perangkat → (form class, template)
# Tambahkan jenis baru di sini tanpa ubah view!
# ─────────────────────────────────────────────────────────────────────
DEVICE_FORM_MAP = {
    'PLC':    (MaintenancePLCForm,    'maintenance/plc_form.html'),
    'ROUTER': (MaintenanceRouterForm, 'maintenance/router_form.html'),
    'SWITCH': (MaintenanceRouterForm, 'maintenance/switch_form.html'),
    'RADIO': (MaintenanceRadioForm, 'maintenance/radio_form.html'),
    'REPEATER': (MaintenanceRepeaterForm, 'maintenance/repeater_form.html'),
    'REPEATER & TOWER': (MaintenanceRepeaterForm, 'maintenance/repeater_form.html'),
    'VOIP':        (MaintenanceVoIPForm,  'maintenance/voip_form.html'),
    'MULTIPLEXER':  (MaintenanceMuxForm,        'maintenance/mux_form.html'),
    'RECTIFIER':    (MaintenanceRectifierForm,   'maintenance/rectifier_form.html'),
    'CATU DAYA':    (MaintenanceRectifierForm,   'maintenance/rectifier_form.html'),
    'CATUDAYA':     (MaintenanceRectifierForm,   'maintenance/rectifier_form.html'),
    'RECTIFIER & BATTERY': (MaintenanceRectifierForm, 'maintenance/rectifier_form.html'),
    'TELEPROTEKSI':        (MaintenanceTeleproteksiForm, 'maintenance/teleproteksi_form.html'),
    'GENSET':              (MaintenanceGensetForm,       'maintenance/genset_form.html'),
    'RTU':                 (MaintenanceRTUForm,          'maintenance/rtu_form.html'),
    'IED BCU':             (MaintenanceBCUForm,          'maintenance/bcu_form.html'),
    'BCU':                 (MaintenanceBCUForm,          'maintenance/bcu_form.html'),
    'SAS':                 (MaintenanceSASForm,          'maintenance/sas_form.html'),
    'SERVER SCADA':        (MaintenanceSASForm,          'maintenance/sas_form.html'),
    'GATEWAY SAS':         (MaintenanceSASForm,          'maintenance/sas_form.html'),
    'ROIP':   (MaintenanceRoIPForm, 'maintenance/roip_form.html'),
    'RoIP':   (MaintenanceRoIPForm, 'maintenance/roip_form.html'),
    'UPS':    (MaintenanceUPSForm,  'maintenance/ups_form.html'),
    'UFLS':            (MaintenanceFrequencyRelayForm, 'maintenance/frequency_relay_form.html'),
    'UFR ISLAND':      (MaintenanceFrequencyRelayForm, 'maintenance/frequency_relay_form.html'),
    'OFGS':            (MaintenanceFrequencyRelayForm, 'maintenance/frequency_relay_form.html'),
    'CDSAS':           (MaintenanceFrequencyRelayForm, 'maintenance/frequency_relay_form.html'),
    'FREQUENCY RELAY': (MaintenanceFrequencyRelayForm, 'maintenance/frequency_relay_form.html'),
    'MASTER TRIP':     (MaintenanceMasterTripForm, 'maintenance/master_trip_form.html'),
    'Master Trip':     (MaintenanceMasterTripForm, 'maintenance/master_trip_form.html'),
    'RELE DEFENSE SCHEME': (MaintenanceMasterTripForm, 'maintenance/master_trip_form.html'),
    'DFR':             (MaintenanceDFRForm, 'maintenance/dfr_form.html'),
    'PMU':             (MaintenanceDFRForm, 'maintenance/dfr_form.html'),
    # Keluarga Master Station (termasuk VM SCADA) — daftarnya di
    # models.JENIS_MASTER_STATION, jangan ditulis ulang di sini.
    **{jenis: (MaintenanceMasterStationForm, 'maintenance/master_station_form.html')
       for jenis in JENIS_MASTER_STATION},
}

DEFAULT_TEMPLATE = 'maintenance/maintenance_form.html'


def _build_sas_context(dform):
    """Build extra context rows untuk template sas_form.html."""
    if dform is None or dform.__class__.__name__ not in ('MaintenanceSASForm', 'MaintenanceRTUGenericForm'):
        return {}
    return {
        'spek_items': [
            ('Merk',                 dform['spek_merk']),
            ('Type',                 dform['spek_type']),
            ('CPU',                  dform['spek_cpu']),
            ('RAM',                  dform['spek_ram']),
            ('GPU',                  dform['spek_gpu']),
            ('Storage Memory',       dform['spek_storage']),
            ('Firmware Version',     dform['spek_firmware']),
            ('Configuration Version',dform['spek_config_ver']),
            ('Maintenance IP',       dform['spek_ip']),
        ],
        'peri_ok_alarm_rows': [
            (dform['peri_eth_switch'], 'Ethernet Switch'),
            (dform['peri_gps'],        'GPS'),
            (dform['peri_eth_serial'], 'Ethernet to Serial'),
            (dform['peri_router'],     'Router'),
        ],
        'perf_status_rows': [
            (dform['indikasi_alarm'], 'Indikasi Alarm / Error'),
            (dform['komm_master'],    'Komunikasi ke Master Station'),
            (dform['komm_ied'],       'Komunikasi ke IED'),
            (dform['time_sync'],      'Time Synchronization'),
        ],
    }


def _build_ms_context(dform):
    """Build extra context untuk template master_station_form.html."""
    if dform is None or dform.__class__.__name__ != 'MaintenanceMasterStationForm':
        return {}
    return {
        'spek_items': [
            ('Merk',                  dform['spek_merk']),
            ('Type',                  dform['spek_type']),
            ('Operating System',      dform['spek_os']),
            ('Firmware Version',      dform['spek_firmware']),
            ('Configuration Version', dform['spek_config_ver']),
            ('IP Address',            dform['spek_ip']),
        ],
    }


def _is_ak3_rtu(device):
    """True jika RTU adalah Siemens AK3 — pakai form RTU khusus AK3."""
    t = (device.type or '').upper()
    m = (device.merk or '').upper()
    return 'AK3' in t or 'AK3' in m


def _get_detail_form_config(device):
    """Return (FormClass, template) berdasarkan jenis perangkat."""
    if not device.jenis:
        return None, DEFAULT_TEMPLATE
    key = device.jenis.name.strip().upper()
    # RTU selain AK3 → pakai form generic (tampilan serupa SAS, data di RTUGeneric)
    if key == 'RTU' and not _is_ak3_rtu(device):
        return MaintenanceRTUGenericForm, 'maintenance/sas_form.html'
    form_class, template = DEVICE_FORM_MAP.get(key, (None, DEFAULT_TEMPLATE))
    return form_class, template


# ─────────────────────────────────────────────────────────────────────
# LIST
# ─────────────────────────────────────────────────────────────────────
# Filter "Semua Pemeliharaan" dikunci di session: setelah membuka detail,
# mengedit, atau berpindah menu lalu kembali lewat sidebar, daftar tetap
# tersaring seperti terakhir — tidak kembali ke semua data. Pola yang sama
# dengan filter halaman Approval.
FILTER_DAFTAR_PEMELIHARAAN = ('status', 'lokasi', 'jenis', 'date_from', 'date_to')
SESI_FILTER_DAFTAR = 'maintenance_list_filter'


def _filter_daftar_sah(nilai):
    """Buang nilai filter yang tidak sah.

    Wajib, karena nilainya DISIMPAN: satu `jenis=abc` atau tanggal rusak dari
    tautan lama akan membuat query error di setiap kunjungan berikutnya —
    halaman macet sampai session-nya habis, bukan sekali saja.
    """
    hasil = {}
    for k in FILTER_DAFTAR_PEMELIHARAAN:
        v = nilai.get(k)
        v = v.strip() if isinstance(v, str) else ''
        if not v:
            continue
        if k == 'status' and v not in ('Open', 'Done'):
            continue
        if k == 'jenis' and not v.isdigit():
            continue
        if k in ('date_from', 'date_to'):
            try:
                date_cls.fromisoformat(v)
            except ValueError:
                continue
        hasil[k] = v
    return hasil


def _saring_rentang_tanggal(qs, date_from, date_to):
    """Saring `Maintenance.date` (DateTimeField) dengan rentang tanggal dari
    form — KEDUA ujungnya inklusif.

    `date__lte='2026-03-10'` dibandingkan dengan 10 Maret pukul 00.00, jadi
    pemeliharaan jam 08.00 di tanggal "Sampai" itu dulu tidak pernah ikut.
    Batas atasnya karena itu `< awal hari berikutnya` (waktu lokal), dan
    sengaja bukan `date__date__lte`: lookup `__date` membungkus kolom dalam
    cast sehingga indeksnya tidak terpakai. Tanggal yang tidak terbaca
    diabaikan, bukan dilempar sebagai error 500.
    """
    from datetime import datetime, time, timedelta

    def _awal_hari(teks, geser_hari=0):
        try:
            d = date_cls.fromisoformat(teks)
        except (TypeError, ValueError):
            return None
        return dj_timezone.make_aware(
            datetime.combine(d + timedelta(days=geser_hari), time.min))

    awal  = _awal_hari(date_from) if date_from else None
    akhir = _awal_hari(date_to, 1) if date_to else None
    if awal:
        qs = qs.filter(date__gte=awal)
    if akhir:
        qs = qs.filter(date__lt=akhir)
    return qs


@login_required
def maintenance_list(request):
    if 'reset_filter' in request.GET:
        request.session.pop(SESI_FILTER_DAFTAR, None)
        return redirect('maintenance_list')

    if any(k in request.GET for k in FILTER_DAFTAR_PEMELIHARAAN):
        # Filter dikirim (form Filter, atau tautan seperti "?status=Open" dari
        # dashboard): seluruh isinya MENGGANTI kunci lama — bukan digabung —
        # supaya tautan dashboard menampilkan persis yang dijanjikannya.
        filt = _filter_daftar_sah(request.GET)
        if filt:
            request.session[SESI_FILTER_DAFTAR] = filt
        else:
            request.session.pop(SESI_FILTER_DAFTAR, None)
    else:
        simpanan = request.session.get(SESI_FILTER_DAFTAR)
        filt = _filter_daftar_sah(simpanan) if isinstance(simpanan, dict) else {}

    status    = filt.get('status', '')
    lokasi    = filt.get('lokasi', '')
    jenis_id  = filt.get('jenis', '')
    date_from = filt.get('date_from', '')
    date_to   = filt.get('date_to', '')

    maintenances = Maintenance.objects.select_related(
        'device', 'device__jenis'
    ).order_by('-date')

    if status:    maintenances = maintenances.filter(status=status)
    if lokasi:    maintenances = maintenances.filter(device__lokasi__iexact=lokasi)
    if jenis_id:  maintenances = maintenances.filter(device__jenis_id=jenis_id)
    maintenances = _saring_rentang_tanggal(maintenances, date_from, date_to)

    lokasi_list = (
        Maintenance.objects.select_related('device')
        .exclude(device__lokasi__isnull=True)
        .exclude(device__lokasi__exact='')
        .exclude(device__lokasi__iexact='none')
        .annotate(lokasi_clean=Trim('device__lokasi'))
        .values_list('lokasi_clean', flat=True)
        .distinct().order_by('lokasi_clean')
    )

    # Daftar ini memuat SELURUH form HAR; tanpa dipotong, halamannya makin
    # lama makin berat seiring data pemeliharaan menumpuk.
    paginator = Paginator(maintenances, BARIS_PER_HALAMAN)
    page_obj  = paginator.get_page(request.GET.get('page'))

    # Querystring dari filter yang BERLAKU (bisa dari session, bukan URL) —
    # dipakai tautan halaman dan tombol Export Excel. Kalau diambil dari
    # request.GET, Export dari daftar yang terkunci akan mengekspor semua data.
    querystring = urlencode(filt)

    jenis_list = DeviceType.objects.all()
    selected_jenis_obj = jenis_list.filter(pk=jenis_id).first() if jenis_id else None

    return render(request, 'maintenance/maintenance_list.html', {
        'maintenances':    page_obj.object_list,
        'page_obj':        page_obj,
        'paginator':       paginator,
        'querystring':     querystring,
        'filter_terkunci': bool(filt),
        'lokasi_list':     lokasi_list,
        'selected_lokasi': lokasi,
        'selected_status': status,
        'jenis_list':      jenis_list,
        'selected_jenis':  jenis_id,
        'selected_jenis_obj': selected_jenis_obj,
        'date_from':       date_from,
        'date_to':         date_to,
    })


# ─────────────────────────────────────────────────────────────────────
# API: autocomplete nama teknisi untuk field Pelaksana
# ─────────────────────────────────────────────────────────────────────
@login_required
def pelaksana_search(request):
    """JSON: daftar nama lengkap teknisi untuk autocomplete field Pelaksana."""
    from django.http import JsonResponse
    from django.contrib.auth.models import User

    q = request.GET.get('q', '').strip()
    qs = User.objects.filter(is_active=True, profile__role='technician').select_related('profile')
    if q:
        qs = qs.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q) |
            Q(username__icontains=q) | Q(profile__display_name__icontains=q)
        )
    names = sorted({u.profile.get_display_name() for u in qs})
    return JsonResponse({'results': names[:10]})


# ─────────────────────────────────────────────────────────────────────
# CREATE  (otomatis pilih form berdasarkan jenis perangkat)
# ─────────────────────────────────────────────────────────────────────
@login_required
def maintenance_create(request, device_id):
    device = get_object_or_404(Device, id=device_id)
    detail_form_class, template = _get_detail_form_config(device)

    if request.method == 'POST':
        mform = MaintenanceForm(request.POST, request.FILES)
        dform = detail_form_class(request.POST) if detail_form_class else None

        if mform.is_valid() and (dform is None or dform.is_valid()):
            maintenance = mform.save(commit=False)
            maintenance.device = device
            maintenance.maintenance_type = 'Preventive'  # FIX: disabled widget tidak dikirim browser
            maintenance.status = 'Open'  # selalu Open saat baru dibuat
            # Nama pelaksana (JSON dari tag-input) sudah divalidasi wajib &
            # dirapikan di MaintenanceForm.clean_pelaksana_names.
            maintenance.pelaksana_names = mform.cleaned_data['pelaksana_names']
            maintenance.save()

            if mform.cleaned_data.get('update_device_photo'):
                _sync_device_photo_from_maintenance(maintenance)

            if dform:
                detail = dform.save(commit=False)
                detail.maintenance = maintenance
                detail.save()

            _audit(request, 'create', 'maintenance', 'Maintenance',
                   maintenance.pk,
                   f'{device.nama} — {maintenance.date}',
                   f'{maintenance.maintenance_type} | Status: {maintenance.status}')
            # Kembali ke halaman asal (mis. daftar peralatan Jadwal Pemeliharaan)
            return redirect(_asal_kembali(request) or reverse('maintenance_list'))
    else:
        mform = MaintenanceForm()
        dform = detail_form_class() if detail_form_class else None

    slot_fields = []
    if dform and dform.__class__.__name__ == 'MaintenanceMuxForm':
        for letter in 'ABCDEFGH':
            l = letter.lower()
            slot_fields.append((letter, dform['slot_' + l + '_modul'], dform['slot_' + l + '_isian']))

    sas_ctx = _build_sas_context(dform)
    ms_ctx  = _build_ms_context(dform)

    return render(request, template, {
        'maintenance_form': mform,
        'detail_form':      dform,
        'device':           device,
        'slot_fields':      slot_fields,
        **_konteks_kembali(request, device=device),
        **sas_ctx,
        **ms_ctx,
    })


# ─────────────────────────────────────────────────────────────────────
# UPDATE STATUS
# ─────────────────────────────────────────────────────────────────────
@login_required
def maintenance_update_status(request, pk):
    from django.contrib import messages
    from django.db import transaction

    maintenance = get_object_or_404(Maintenance, pk=pk)
    if request.method == 'POST':
        kembali = redirect(_asal_kembali(request)
                           or reverse('maintenance_view', args=[pk]))
        status_baru = request.POST.get('status')
        if status_baru not in dict(Maintenance.STATUS_CHOICES):
            messages.error(request, 'Status pemeliharaan tidak dikenal.')
            return kembali
        with transaction.atomic():
            # Dikunci supaya TTD yang masuk bersamaan tidak terlewat: tab lama
            # masih menampilkan "Buka Kembali" setelah AM menandatangani.
            maintenance = (Maintenance.objects.select_for_update(of=('self',))
                           .select_related('device').get(pk=pk))
            if maintenance.signed_by_id:
                messages.error(
                    request, 'Pemeliharaan yang sudah ditandatangani tidak bisa diubah.')
                return kembali
            old_status = maintenance.status
            maintenance.status = status_baru
            maintenance.save(update_fields=['status'])
            # Corrective menyimpan statusnya di dua tempat; PDF mencetak
            # status_perbaikan, jadi keduanya harus selalu sepakat (pemetaan
            # yang sama dengan corrective_edit).
            corr = getattr(maintenance, 'corrective_detail', None)
            if corr and (corr.status_perbaikan == 'selesai') != (status_baru == 'Done'):
                corr.status_perbaikan = (
                    'selesai' if status_baru == 'Done' else 'perlu_tindaklanjut')
                corr.save(update_fields=['status_perbaikan'])
        # Notif ke AM kalau baru selesai (Done) dan perlu TTD
        if old_status != 'Done' and maintenance.status == 'Done':
            try:
                from notifikasi.views import notif_ke_am
                notif_ke_am(
                    tipe   = 'maintenance_ttd',
                    judul  = f'Maintenance selesai — {maintenance.device.nama}',
                    pesan  = (
                        f'Maintenance {maintenance.maintenance_type} pada '
                        f'{maintenance.device.nama} ({maintenance.device.lokasi}) '
                        f'tanggal {maintenance.date.strftime("%d %b %Y")} '
                        f'telah selesai dan memerlukan pengesahan.'
                    ),
                    level  = 'info',
                    url    = reverse('maintenance_view', kwargs={'pk': maintenance.pk}),
                    device = maintenance.device,
                )
            except Exception:
                pass
        _audit(request, 'status', 'maintenance', 'Maintenance',
               maintenance.pk,
               f'{maintenance.device.nama} — {maintenance.date}',
               f'Status: {old_status} → {maintenance.status}')
    # Kembali ke halaman & filter asal — kalau selalu ke halaman 1, menandai
    # selesai satu baris dari halaman 3 melempar penggunanya ke awal daftar.
    return redirect(_asal_kembali(request) or reverse('maintenance_list'))


# ─────────────────────────────────────────────────────────────────────
# DETAIL
# ─────────────────────────────────────────────────────────────────────
@login_required
def maintenance_detail(request, pk):
    maintenance = get_object_or_404(Maintenance, pk=pk)
    device      = maintenance.device
    device_type = device.jenis.name.strip().upper() if device.jenis else ''

    plc_detail    = None
    router_detail = None
    radio_detail  = None
    repeater_detail = None
    voip_detail   = None
    mux_detail    = None
    rect_detail   = None
    tp_detail     = None
    genset_detail = None
    rtu_detail    = None
    sas_detail    = None
    roip_detail         = None
    ups_detail          = None
    freq_relay_detail   = None
    bcu_detail          = None

    if device_type == 'PLC':
        try:
            plc_detail = maintenance.maintenanceplc
        except MaintenancePLC.DoesNotExist:
            pass

    elif device_type in ('ROUTER', 'SWITCH'):
        try:
            router_detail = maintenance.maintenancerouter
        except MaintenanceRouter.DoesNotExist:
            pass

    elif device_type == 'RADIO':
        try:
            radio_detail = maintenance.maintenanceradio
        except MaintenanceRadio.DoesNotExist:
            pass

    elif device_type in ('REPEATER', 'REPEATER & TOWER'):
        try:
            repeater_detail = maintenance.maintenancerepeater
        except MaintenanceRepeater.DoesNotExist:
            pass

    elif device_type == 'VOIP':
        try:
            voip_detail = maintenance.maintenancevoip
        except MaintenanceVoIP.DoesNotExist:
            pass

    elif device_type == 'MULTIPLEXER':
        try:
            mux_detail = maintenance.maintenancemux
        except MaintenanceMux.DoesNotExist:
            pass

    elif device_type in ('RECTIFIER', 'CATU DAYA', 'CATUDAYA', 'RECTIFIER & BATTERY'):
        try:
            rect_detail = maintenance.maintenancerectifier
        except MaintenanceRectifier.DoesNotExist:
            pass

    elif device_type == 'TELEPROTEKSI':
        try:
            tp_detail = maintenance.maintenanceteleproteksi
        except MaintenanceTeleproteksi.DoesNotExist:
            pass

    elif device_type == 'GENSET':
        try:
            genset_detail = maintenance.maintenancegenset
        except MaintenanceGenset.DoesNotExist:
            pass

    elif device_type == 'RTU':
        if _is_ak3_rtu(maintenance.device):
            try:
                rtu_detail = maintenance.maintenancertu
            except MaintenanceRTU.DoesNotExist:
                pass
        else:
            try:
                sas_detail = maintenance.maintenancertugeneric
            except MaintenanceRTUGeneric.DoesNotExist:
                pass

    elif device_type in ('IED BCU', 'BCU'):
        try:
            bcu_detail = maintenance.maintenancebcu
        except MaintenanceBCU.DoesNotExist:
            pass

    elif device_type in ('SAS', 'SERVER SCADA', 'GATEWAY SAS'):
        try:
            sas_detail = maintenance.maintenancesas
        except MaintenanceSAS.DoesNotExist:
            pass

    elif device_type in ('ROIP',):
        try:
            roip_detail = maintenance.maintenanceroip
        except MaintenanceRoIP.DoesNotExist:
            pass

    elif device_type == 'UPS':
        try:
            ups_detail = maintenance.maintenanceups
        except MaintenanceUPS.DoesNotExist:
            pass

    elif device_type in ('UFLS', 'UFR ISLAND', 'OFGS', 'CDSAS', 'FREQUENCY RELAY'):
        try:
            freq_relay_detail = maintenance.maintenancefrequencyrelay
        except MaintenanceFrequencyRelay.DoesNotExist:
            pass

    ms_detail = None
    if device_type in JENIS_MASTER_STATION:
        try:
            ms_detail = maintenance.maintenancemasterstation
        except MaintenanceMasterStation.DoesNotExist:
            pass

    master_trip_detail = None
    if device_type in ('MASTER TRIP', 'Master Trip', 'RELE DEFENSE SCHEME'):
        try:
            master_trip_detail = maintenance.maintenancemastertrip
        except MaintenanceMasterTrip.DoesNotExist:
            pass

    dfr_detail = None
    if device_type in ('DFR', 'PMU'):
        try:
            dfr_detail = maintenance.maintenancedfr
        except MaintenanceDFR.DoesNotExist:
            pass

    # Checklist peralatan terpasang untuk template radio
    radio_checklist = []
    if radio_detail:
        radio_checklist = [
            ('ada_radio',        'Radio',         radio_detail.ada_radio),
            ('ada_battery',      'Battery',       radio_detail.ada_battery),
            ('ada_power_supply', 'Power Supply',  radio_detail.ada_power_supply),
        ]

    # Checklist peralatan terpasang untuk template repeater
    repeater_checklist = []
    if repeater_detail:
        repeater_checklist = [
            ('ada_radio_tx',     'Radio TX',      repeater_detail.ada_radio_tx),
            ('ada_radio_rx',     'Radio RX',      repeater_detail.ada_radio_rx),
            ('ada_battery',      'Battery',       repeater_detail.ada_battery),
            ('ada_power_supply', 'Power Supply',  repeater_detail.ada_power_supply),
        ]

    # Checklist fisik untuk template router
    router_checklist = []
    if router_detail and device_type == 'ROUTER':
        router_checklist = [
            ('Kondisi Fisik Unit',       router_detail.kondisi_fisik),
            ('Indikator LED Link/Port',  router_detail.led_link),
            ('Kondisi Kabel & Konektor', router_detail.kondisi_kabel),
        ]

    # Checklist fisik untuk template switch
    switch_checklist = []
    if router_detail and device_type == 'SWITCH':
        switch_checklist = [
            ('Kondisi Fisik Unit',       router_detail.kondisi_fisik),
            ('Indikator LED Link/Port',  router_detail.led_link),
            ('Kondisi Kabel & Konektor', router_detail.kondisi_kabel),
            ('Status Switching / VLAN',  router_detail.status_routing),
        ]



    # Context untuk Rectifier detail
    rect_list = []
    bat_list  = []
    if rect_detail:
        d = rect_detail
        # rect_list: (rn, merk, tipe, kondisi, kapasitas, v_rect, v_bat, teg_pos, teg_neg, v_drop, a_rect, a_bat, a_load)
        for n in [1, 2]:
            rect_list.append((
                n,
                getattr(d, f'rect{n}_merk', ''),
                getattr(d, f'rect{n}_tipe', ''),
                getattr(d, f'rect{n}_kondisi', ''),
                getattr(d, f'rect{n}_kapasitas', ''),
                getattr(d, f'rect{n}_v_rectifier', None),
                getattr(d, f'rect{n}_v_battery', None),
                getattr(d, f'rect{n}_teg_pos_ground', None),
                getattr(d, f'rect{n}_teg_neg_ground', None),
                getattr(d, f'rect{n}_v_dropper', None),
                getattr(d, f'rect{n}_a_rectifier', None),
                getattr(d, f'rect{n}_a_battery', None),
                getattr(d, f'rect{n}_a_load', None),
            ))
        # bat_list: (bn, merk, tipe, kondisi, kapasitas, jumlah, kabel, mur, sel_rak, air, v_total, v_load, cells)
        for n in [1, 2]:
            bat_list.append((
                n,
                getattr(d, f'bat{n}_merk', ''),
                getattr(d, f'bat{n}_tipe', ''),
                getattr(d, f'bat{n}_kondisi', ''),
                getattr(d, f'bat{n}_kapasitas', ''),
                getattr(d, f'bat{n}_jumlah', None),
                getattr(d, f'bat{n}_kondisi_kabel', ''),
                getattr(d, f'bat{n}_kondisi_mur_baut', ''),
                getattr(d, f'bat{n}_kondisi_sel_rak', ''),
                getattr(d, f'bat{n}_air_battery', None),
                getattr(d, f'bat{n}_v_total', None),
                getattr(d, f'bat{n}_v_load', None),
                getattr(d, f'bat{n}_cells', []),
            ))

    # Context tambahan untuk MUX detail
    mux_slots = []
    mux_psu_list = []
    hs_list = []
    if mux_detail:
        for letter in 'ABCDEFGH':
            l = letter.lower()
            mux_slots.append((
                letter,
                getattr(mux_detail, f'slot_{l}_modul', ''),
                getattr(mux_detail, f'slot_{l}_isian', ''),
            ))
        mux_psu_list = [
            ('PSU 1', mux_detail.psu1_status, mux_detail.psu1_temp1, mux_detail.psu1_temp2, mux_detail.psu1_temp3),
            ('PSU 2', mux_detail.psu2_status, mux_detail.psu2_temp1, mux_detail.psu2_temp2, mux_detail.psu2_temp3),
            ('FAN',   mux_detail.fan_status,  None, None, None),
        ]
        hs_list = [('1', 'hs1'), ('2', 'hs2')]

    # Checklist untuk Mux (PSU & FAN status)
    mux_checklist = []
    if mux_detail:
        mux_checklist = [
            ('PSU 1', mux_detail.psu1_status),
            ('PSU 2', mux_detail.psu2_status),
            ('FAN',   mux_detail.fan_status),
        ]

    # Checklist untuk VoIP
    voip_checklist = []
    if voip_detail:
        voip_checklist = [
            ('Kondisi Fisik Perangkat', voip_detail.kondisi_fisik),
            ('NTP Server',             voip_detail.ntp_server),
            ('Web Config',             voip_detail.webconfig),
            ('Status Power Supply',    voip_detail.ps_status),
            ('Pengujian Perangkat',    voip_detail.pengujian_perangkat),
        ]

    try:
        from health_index.calculator import calculate_hi
        health_index = calculate_hi(device, save_snapshot=False)
    except Exception:
        health_index = None

    is_rtu_generic = device_type == 'RTU' and not _is_ak3_rtu(maintenance.device)

    return render(request, 'maintenance/maintenance_detail.html', {
        'maintenance':      maintenance,
        'health_index':     health_index,
        'device_type':      device_type,
        'is_rtu_generic':   is_rtu_generic,
        'plc_detail':       plc_detail,
        'router_detail':    router_detail,
        'radio_detail':     radio_detail,
        'repeater_detail':    repeater_detail,
        'repeater_checklist': repeater_checklist,
        'voip_detail':      voip_detail,
        'voip_checklist':   voip_checklist,
        'mux_detail':       mux_detail,
        'mux_checklist':    mux_checklist,
        'mux_slots':        mux_slots,
        'mux_psu_list':     mux_psu_list,
        'hs_list':          hs_list,
        'rect_detail':      rect_detail,
        'rect_list':        rect_list,
        'bat_list':         bat_list,
        'rect_v_list':      [('Rectifier', rect_detail.rect1_v_rectifier if rect_detail else None, 'V'), ('Battery', rect_detail.rect1_v_battery if rect_detail else None, 'V'), ('V Load', rect_detail.rect1_v_load if rect_detail else None, 'V'), ('Teg(+) GND', rect_detail.rect1_teg_pos_ground if rect_detail else None, 'V'), ('Teg(-) GND', rect_detail.rect1_teg_neg_ground if rect_detail else None, 'V'), ('Dropper', rect_detail.rect1_v_dropper if rect_detail else None, 'V')] if rect_detail else [],
        'rect_a_list':      [('Rectifier', rect_detail.rect1_a_rectifier if rect_detail else None), ('Battery', rect_detail.rect1_a_battery if rect_detail else None), ('Load', rect_detail.rect1_a_load if rect_detail else None)] if rect_detail else [],
        'bat_kondisi_list': [('Kabel Battery', rect_detail.bat1_kondisi_kabel if rect_detail else ''), ('Mur & Baut', rect_detail.bat1_kondisi_mur_baut if rect_detail else ''), ('Sel & Rak', rect_detail.bat1_kondisi_sel_rak if rect_detail else '')] if rect_detail else [],
        'radio_checklist':  radio_checklist,
        'router_checklist': router_checklist,
        'switch_checklist': switch_checklist,
        'tp_detail':        tp_detail,
        'tp_akses_list':    [
            ('Akses TP',        tp_detail.akses_tp        if tp_detail else ''),
            ('Remote Akses TP', tp_detail.remote_akses_tp if tp_detail else ''),
        ] if tp_detail else [],
        'tp_skema_list': ([
            {'n': n,
             'command':      getattr(tp_detail, f'skema_{n}_command', ''),
             'send_teg':     getattr(tp_detail, f'skema_{n}_send_teg', ''),
             'send_pol':     getattr(tp_detail, f'skema_{n}_send_pol', ''),
             'receive_teg':  getattr(tp_detail, f'skema_{n}_receive_teg', ''),
             'receive_pol':  getattr(tp_detail, f'skema_{n}_receive_pol', ''),
             # lama — tetap dikirim untuk backward-compat detail lama
             'send_minus':   getattr(tp_detail, f'skema_{n}_send_minus', None),
             'send_plus':    getattr(tp_detail, f'skema_{n}_send_plus',  None),
             'receive_minus':getattr(tp_detail, f'skema_{n}_receive_minus', None),
             'receive_plus': getattr(tp_detail, f'skema_{n}_receive_plus',  None),
            }
            for n in range(1, (tp_detail.jumlah_skema or 4) + 1)
            if n <= 4
        ]) if tp_detail else [],
        'tp_uji_list': ([
            item
            for n in range(1, (tp_detail.jumlah_skema or 4) + 1) if n <= 4
            for item in [
                (f'Send Command {n}',    getattr(tp_detail, f'skema_{n}_send_result', '')),
                (f'Receive Command {n}', getattr(tp_detail, f'skema_{n}_receive_result', '')),
            ]
        ]) if tp_detail else [],
        'genset_detail': genset_detail,
        'rtu_detail':    rtu_detail,
        'sas_detail':    sas_detail,
        'bcu_detail':    bcu_detail,
        # (label, val, ok_val, nok_val) — badge performa BCU
        'bcu_perf_rows': [
            ('Kondisi CPU',                 bcu_detail.kondisi_cpu,       'Normal',    'Tidak Normal'),
            ('Indikasi Alarm / Error',      bcu_detail.indikasi_alarm,    'Tidak Ada', 'Ada'),
            ('Komunikasi ke Master Station',bcu_detail.komunikasi_master, 'Normal',    'Tidak Normal'),
            ('Tampilan LCD',                bcu_detail.tampilan_lcd,      'Terang',    'Kabur'),
            ('Komunikasi ke Server',        bcu_detail.komunikasi_server, 'Normal',    'Tidak Normal'),
            ('Time Synchronization',        bcu_detail.time_sync,         'Normal',    'Tidak Normal'),
        ] if bcu_detail else [],
        'ms_detail':     ms_detail,
        # (label, val, ok_val, nok_val)
        'sas_kondisi_rows': [
            ('Kondisi RTU' if is_rtu_generic else 'Kondisi Server/Gateway', sas_detail.kondisi_server,  'BERSIH', 'TIDAK BERSIH'),
            ('Kondisi Panel',          sas_detail.kondisi_panel,   'BERSIH', 'TIDAK BERSIH'),
            ('Exhaust Fan',            sas_detail.exhaust_fan,     'ADA, BERFUNGSI', 'ADA, TIDAK BERFUNGSI'),
            ('Indikasi Alarm/Error',   sas_detail.indikasi_alarm,  'TIDAK ADA', 'ADA'),
            ('Komm. Master Station',   sas_detail.komm_master,     'OK', 'ALARM'),
            ('Komm. IED',              sas_detail.komm_ied,        'OK', 'ALARM'),
            ('Time Synchronization',   sas_detail.time_sync,       'OK', 'NOK'),
        ] if sas_detail else [],
        'sas_peri_rows': [
            ('Ethernet Switch', sas_detail.peri_eth_switch),
            ('GPS',             sas_detail.peri_gps),
            ('Eth to Serial',   sas_detail.peri_eth_serial),
            ('Router',          sas_detail.peri_router),
        ] if sas_detail else [],
        'sas_perf_rows': [
            ('CPU Terpakai',     sas_detail.perf_cpu),
            ('RAM Terpakai',     sas_detail.perf_ram),
            ('Storage Terpakai', sas_detail.perf_storage),
        ] if sas_detail else [],
        'batere_list': [
            ('Air Accu',       genset_detail.air_accu        if genset_detail else None, 'mm'),
            ('Teg. Batere',    genset_detail.tegangan_batere if genset_detail else None, 'VDC'),
            ('Arus Pengisian', genset_detail.arus_pengisian  if genset_detail else None, 'A'),
        ] if genset_detail else [],
        'charger_list': [
            ('Teg. Charger', genset_detail.tegangan_charger   if genset_detail else None, 'VDC'),
            ('Arus Beban',   genset_detail.arus_beban_charger if genset_detail else None, 'A'),
        ] if genset_detail else [],
        'mdf_list': [
            ('Oil Pressure',      genset_detail.oil_pressure       if genset_detail else None, 'Kpa'),
            ('Engine Temp',       genset_detail.engine_temperature  if genset_detail else None, '°C'),
            ('Batere Condition',  genset_detail.batere_condition    if genset_detail else None, 'VDC'),
            ('RPM',               genset_detail.rpm                 if genset_detail else None, 'rpm'),
        ] if genset_detail else [],
        'roip_detail': roip_detail,
        'ups_detail':  ups_detail,
        'ups_ac_list': [
            ('V Input R-N',   ups_detail.v_input_r  if ups_detail else None, 'V'),
            ('V Input S-N',   ups_detail.v_input_s  if ups_detail else None, 'V'),
            ('V Input T-N',   ups_detail.v_input_t  if ups_detail else None, 'V'),
            ('Frek. Input',   ups_detail.f_input    if ups_detail else None, 'Hz'),
            ('V Output R-N',  ups_detail.v_output_r if ups_detail else None, 'V'),
            ('V Output S-N',  ups_detail.v_output_s if ups_detail else None, 'V'),
            ('V Output T-N',  ups_detail.v_output_t if ups_detail else None, 'V'),
            ('Frek. Output',  ups_detail.f_output   if ups_detail else None, 'Hz'),
            ('Arus Beban',    ups_detail.a_load      if ups_detail else None, 'A'),
            ('% Beban',       ups_detail.percent_load if ups_detail else None, '%'),
        ] if ups_detail else [],
        'ups_cells': [
            {
                'num': str(c.get('cell', '')).zfill(2),
                'vf':  c.get('v_float'),
                'vd0': c.get('vd_0'),
                'vd1': c.get('vd_1'),
                'vd2': c.get('vd_2'),
                'vd3': c.get('vd_3'),
            }
            for c in (ups_detail.bat_cells or [])
            if isinstance(c.get('cell'), int)
        ] if ups_detail else [],
        'freq_relay_detail': freq_relay_detail,
        'fr_vi_list': [
            ('Healthy',           freq_relay_detail.healthy  if freq_relay_detail else ''),
            ('Frek Out of Range', freq_relay_detail.frek_oor if freq_relay_detail else ''),
            ('Alarm',             freq_relay_detail.alarm    if freq_relay_detail else ''),
        ] if freq_relay_detail else [],
        'fr_meas_list': [
            ('V An',      freq_relay_detail.v_an       if freq_relay_detail else '', freq_relay_detail.target_v_an       if freq_relay_detail else ''),
            ('V Bn',      freq_relay_detail.v_bn       if freq_relay_detail else '', freq_relay_detail.target_v_bn       if freq_relay_detail else ''),
            ('V Cn',      freq_relay_detail.v_cn       if freq_relay_detail else '', freq_relay_detail.target_v_cn       if freq_relay_detail else ''),
            ('V AB',      freq_relay_detail.v_ab       if freq_relay_detail else '', freq_relay_detail.target_v_ab       if freq_relay_detail else ''),
            ('V BC',      freq_relay_detail.v_bc       if freq_relay_detail else '', freq_relay_detail.target_v_bc       if freq_relay_detail else ''),
            ('V AC',      freq_relay_detail.v_ac       if freq_relay_detail else '', freq_relay_detail.target_v_ac       if freq_relay_detail else ''),
            ('Frekuensi', freq_relay_detail.frekuensi  if freq_relay_detail else '', freq_relay_detail.target_frekuensi if freq_relay_detail else ''),
        ] if freq_relay_detail else [],
        'fr_settings': ([
            {
                'n':       n,
                'tahap':   f'F{n}',
                'frek_hz': getattr(freq_relay_detail, f'f{n}_hz', None),
                'waktu_s': getattr(freq_relay_detail, f'f{n}_s', None),
                'rl':      getattr(freq_relay_detail, f'f{n}_rl', ''),
                'pos_vdc': getattr(freq_relay_detail, f'f{n}_pos_vdc', ''),
                'pos_pin': getattr(freq_relay_detail, f'f{n}_pos_pin', ''),
                'neg_vdc': getattr(freq_relay_detail, f'f{n}_neg_vdc', ''),
                'neg_pin': getattr(freq_relay_detail, f'f{n}_neg_pin', ''),
            }
            for n in range(1, 8)
        ]) if freq_relay_detail else [],
        'fr_aux': ([
            {
                'n':   n,
                'rl':  getattr(freq_relay_detail, f'aux{n}_rl', ''),
                'tf':  getattr(freq_relay_detail, f'aux{n}_tf', ''),
                'led': getattr(freq_relay_detail, f'aux{n}_led', ''),
            }
            for n in range(1, 8)
        ]) if freq_relay_detail else [],
        # DFR
        'dfr_detail': dfr_detail,
        'dfr_panel_checks': [
            ('Isi Kartu Kontrol', dfr_detail.kartu_kontrol if dfr_detail else '', 'Terisi'),
            ('Outdoor Panel',     dfr_detail.outdoor_panel  if dfr_detail else '', 'Bersih'),
            ('Indoor Panel',      dfr_detail.indoor_panel   if dfr_detail else '', 'Bersih'),
            ('Tergrounding',      dfr_detail.tergrounding   if dfr_detail else '', 'Ya'),
        ] if dfr_detail else [],
        'dfr_gps_checks': [
            ('Koneksi GPS',   dfr_detail.kondisi_gps if dfr_detail else '', 'Terhubung'),
            ('LCD & Keypad',  dfr_detail.kondisi_lcd if dfr_detail else '', 'Normal'),
            ('Waktu DFR',     dfr_detail.waktu_dfr   if dfr_detail else '', 'Sesuai'),
        ] if dfr_detail else [],
        'dfr_dfr_checks': [
            ('DFR Aktif',       dfr_detail.dfr_aktif      if dfr_detail else '', 'Ya'),
            ('Fisik & Alarm',   dfr_detail.fisik_alarm    if dfr_detail else '', 'Baik'),
            ('Fungsi Rekaman',  dfr_detail.fungsi_rekaman if dfr_detail else '', 'Normal'),
        ] if dfr_detail else [],
        'dfr_v_checks': [
            ('Software/Config',   dfr_detail.software_config  if dfr_detail else '', 'Terdownload'),
            ('Rekaman Gangguan',  dfr_detail.rekaman_gangguan if dfr_detail else '', 'Terdownload'),
        ] if dfr_detail else [],
        # Master Trip
        'master_trip_detail': master_trip_detail,
        'mt_pos_rows': ([
            {'n': n, 'rl': getattr(master_trip_detail, f'p{n}_rl', ''),
             'vdc': getattr(master_trip_detail, f'p{n}_vdc', ''),
             'pin': getattr(master_trip_detail, f'p{n}_pin', ''),
             'tahap_vdc': getattr(master_trip_detail, f'p{n}_tahap_vdc', ''),
             'tahap_pin': getattr(master_trip_detail, f'p{n}_tahap_pin', '')}
            for n in range(1, 7)
        ]) if master_trip_detail else [],
        'mt_neg_rows': ([
            {'n': n, 'rl': getattr(master_trip_detail, f'n{n}_rl', ''),
             'vdc': getattr(master_trip_detail, f'n{n}_vdc', ''),
             'pin': getattr(master_trip_detail, f'n{n}_pin', ''),
             'tahap_vdc': getattr(master_trip_detail, f'n{n}_tahap_vdc', ''),
             'tahap_pin': getattr(master_trip_detail, f'n{n}_tahap_pin', '')}
            for n in range(1, 7)
        ]) if master_trip_detail else [],
        'mt_aux_rows': ([
            {'n': n, 'rl': getattr(master_trip_detail, f'aux{n}_rl', ''),
             'tf': getattr(master_trip_detail, f'aux{n}_tf', ''),
             'led': getattr(master_trip_detail, f'aux{n}_led', '')}
            for n in range(1, 7)
        ]) if master_trip_detail else [],
        'mt_dev_rows': ([
            {'n': n, 'nama': getattr(master_trip_detail, f'dev{n}_nama', ''),
             'gi': getattr(master_trip_detail, f'dev{n}_gi', ''),
             'ready': getattr(master_trip_detail, f'dev{n}_ready', ''),
             'comm': getattr(master_trip_detail, f'dev{n}_comm', '')}
            for n in range(1, 7)
        ]) if master_trip_detail else [],
    })


def _detail_instance(maintenance, detail_form_class):
    """Baris detail yang sudah tersimpan untuk form ini, None kalau belum ada.

    Ditelusuri dari relasi OneToOne di model — bukan daftar if/elif per nama
    form. Daftar manualnya sempat ketinggalan MaintenanceFrequencyRelayForm
    (UFLS/UFR Island/OFGS/CDSAS), dan akibatnya fatal: form edit terbuka kosong
    seolah datanya hilang, lalu `dform.save()` membuat baris detail KEDUA untuk
    pemeliharaan yang sama sehingga menabrak unique constraint OneToOne —
    Internal Server Error. Dengan penelusuran relasi, jenis perangkat baru
    otomatis ikut tanpa perlu menambah cabang di sini.
    """
    model = getattr(getattr(detail_form_class, '_meta', None), 'model', None)
    if model is None:
        return None
    for field in maintenance._meta.get_fields():
        if field.one_to_one and field.auto_created and field.related_model is model:
            try:
                return getattr(maintenance, field.get_accessor_name())
            except ObjectDoesNotExist:
                return None
    return None


# ─────────────────────────────────────────────────────────────────────
# EDIT  (hanya status Open)
# ─────────────────────────────────────────────────────────────────────
@login_required
def maintenance_edit(request, pk):
    from django.contrib import messages

    maintenance = get_object_or_404(Maintenance, pk=pk)
    # Corrective punya form & flow sendiri — jangan campur dengan preventive
    if maintenance.maintenance_type == 'Corrective':
        return redirect('corrective_edit', pk=pk)

    # Pemeliharaan yang sudah selesai/ditandatangani terkunci. Aturan ini dulu
    # hanya ada di template detail (tombol Edit disembunyikan), jadi tautan lain
    # ke halaman ini — mis. dari daftar peralatan Jadwal Pemeliharaan — diam-diam
    # melewatinya. Ditegakkan di view supaya berlaku untuk SEMUA jalan masuk,
    # termasuk POST-nya, bukan cuma tombol yang kebetulan disembunyikan.
    if maintenance.signed_by:
        messages.error(request, 'Pemeliharaan yang sudah ditandatangani tidak bisa diubah.')
        return redirect('maintenance_view', pk=pk)
    if maintenance.status == 'Done':
        messages.error(
            request,
            'Pemeliharaan yang sudah selesai tidak bisa diubah. '
            'Tekan "Buka Kembali" dulu bila memang perlu diperbaiki.')
        return redirect('maintenance_view', pk=pk)

    device      = maintenance.device
    detail_form_class, template = _get_detail_form_config(device)

    # Ambil detail object yang sudah ada (jika ada)
    detail_instance = _detail_instance(maintenance, detail_form_class)

    # Gunakan template edit yang sama dengan create
    edit_template = template  # reuse template yang sama

    if request.method == 'POST':
        mform = MaintenanceForm(request.POST, request.FILES, instance=maintenance)
        dform = detail_form_class(request.POST, instance=detail_instance) if detail_form_class else None

        if mform.is_valid() and (dform is None or dform.is_valid()):
            m = mform.save(commit=False)
            m.maintenance_type = 'Preventive'  # FIX: pastikan tidak hilang
            m.pelaksana_names = mform.cleaned_data['pelaksana_names']  # wajib, lihat form
            m.save()
            if mform.cleaned_data.get('update_device_photo'):
                _sync_device_photo_from_maintenance(m)
            if dform:
                detail = dform.save(commit=False)
                detail.maintenance = maintenance
                detail.save()
            _audit(request, 'update', 'maintenance', 'Maintenance',
                   maintenance.pk,
                   f'{device.nama} — {maintenance.date}',
                   f'{maintenance.maintenance_type}')
            return redirect(_asal_kembali(request) or reverse('maintenance_view', args=[pk]))
    else:
        mform = MaintenanceForm(instance=maintenance)
        dform = detail_form_class(instance=detail_instance) if detail_form_class else None

    slot_fields_edit = []
    if dform and dform.__class__.__name__ == 'MaintenanceMuxForm':
        for letter in 'ABCDEFGH':
            l = letter.lower()
            slot_fields_edit.append((letter, dform['slot_' + l + '_modul'], dform['slot_' + l + '_isian']))

    sas_ctx = _build_sas_context(dform)
    ms_ctx  = _build_ms_context(dform)

    return render(request, edit_template, {
        'maintenance_form': mform,
        'detail_form':      dform,
        'device':           device,
        'is_edit':          True,
        'maintenance':      maintenance,
        'slot_fields':      slot_fields_edit,
        'pelaksana_names_json': json.dumps(maintenance.pelaksana_names or []),
        **_konteks_kembali(request, device=device, maintenance=maintenance),
        **sas_ctx,
        **ms_ctx,
    })

# ─────────────────────────────────────────────────────────────────────
# DELETE
# ─────────────────────────────────────────────────────────────────────
@login_required
@require_can_soft_delete
def maintenance_delete(request, pk):
    maintenance = get_object_or_404(Maintenance, pk=pk)
    _audit(request, 'delete', 'maintenance', 'Maintenance',
           maintenance.pk,
           f'{maintenance.device.nama} — {maintenance.date}',
           f'{maintenance.maintenance_type}')
    maintenance.is_deleted = True
    maintenance.deleted_by = request.user
    maintenance.save()
    return redirect('maintenance_list')


# ─────────────────────────────────────────────────────────────────────
# LAPORAN BULANAN
# ─────────────────────────────────────────────────────────────────────
def _menit_corrective():
    """Ekspresi durasi perbaikan dalam menit (jam & menit yang kosong = 0)."""
    from django.db.models import F, Value
    from django.db.models.functions import Coalesce
    return (Coalesce(F('durasi_jam'), Value(0)) * 60
            + Coalesce(F('durasi_menit'), Value(0)))


def _format_menit(menit):
    """125 → '2 jam 5 menit'; 0/None → '—'."""
    if not menit:
        return '—'
    jam, sisa = divmod(int(menit), 60)
    if jam and sisa:
        return f'{jam} jam {sisa} menit'
    return f'{jam} jam' if jam else f'{sisa} menit'


def _ringkasan_corrective(maintenances):
    """Angka pemeliharaan corrective untuk satu periode laporan.

    `maintenances` = queryset periode yang sama dengan tabel detail, jadi
    angka di bagian corrective tidak bisa berbeda dari baris yang terlihat.
    Semua dihitung di database (2 query), bukan dengan melooping baris.

    Durasi rata-rata hanya dari perbaikan yang durasinya DIISI — perbaikan
    tanpa durasi dihitung nol akan menarik rata-ratanya turun palsu.
    """
    from django.db.models import Sum
    from .models import MaintenanceCorrective

    detail = MaintenanceCorrective.objects.filter(
        maintenance__in=maintenances.filter(maintenance_type='Corrective').values('pk')
    ).annotate(menit=_menit_corrective())

    angka = detail.aggregate(
        jumlah_detail=Count('id'),
        selesai=Count('id', filter=Q(status_perbaikan='selesai')),
        tindak_lanjut=Count('id', filter=Q(status_perbaikan='perlu_tindaklanjut')),
        terkait_gangguan=Count('id', filter=Q(gangguan__isnull=False)),
        komponen_diganti=Count('id', filter=Q(komponen_diganti=True)),
        total_menit=Sum('menit'),
        berdurasi=Count('id', filter=Q(menit__gt=0)),
    )
    total_menit = angka['total_menit'] or 0
    angka['total_menit'] = total_menit
    angka['rata_menit'] = round(total_menit / angka['berdurasi']) if angka['berdurasi'] else None
    angka['total_durasi'] = _format_menit(total_menit)
    angka['rata_durasi'] = _format_menit(angka['rata_menit'])

    label = dict(MaintenanceCorrective.JENIS_KERUSAKAN)
    per_kerusakan = [
        {
            'kode': row['jenis_kerusakan'],
            'label': label.get(row['jenis_kerusakan']) or 'Belum diisi',
            'jumlah': row['jumlah'],
            'menit': row['menit_total'] or 0,
            'durasi': _format_menit(row['menit_total']),
        }
        for row in detail.order_by().values('jenis_kerusakan')
        .annotate(jumlah=Count('id'), menit_total=Sum('menit'))
    ]
    # Terbanyak dulu; "Belum diisi" selalu paling bawah — ia bukan jenis
    # kerusakan, hanya penanda isian yang terlewat.
    per_kerusakan.sort(key=lambda r: (not r['kode'], -r['jumlah'], r['label']))
    angka['per_kerusakan'] = per_kerusakan
    return angka


@login_required
def maintenance_report(request):
    today          = date.today()
    mode           = request.GET.get('mode', 'monthly')  # 'monthly' atau 'ytd'
    selected_month = int(request.GET.get('month') or today.month)
    selected_year  = int(request.GET.get('year')  or today.year)

    month_names = [
        'Januari','Februari','Maret','April','Mei','Juni',
        'Juli','Agustus','September','Oktober','November','Desember'
    ]

    # Agregat dipakai berkali-kali; hitung sekali lewat satu query saja.
    agg_done = Count('id', filter=Q(status='Done'))
    agg_open = Count('id', filter=Q(status='Open'))
    agg_prev = Count('id', filter=Q(maintenance_type='Preventive'))
    agg_corr = Count('id', filter=Q(maintenance_type='Corrective'))

    # corrective_detail (+ tiket gangguannya) ikut diambil: tabel detail
    # menampilkan jenis kerusakan & tindakan tiap baris corrective — tanpa
    # select_related itu satu query per baris.
    terkait = ('device', 'device__jenis', 'signed_by',
               'corrective_detail', 'corrective_detail__gangguan')

    if mode == 'ytd':
        # Bulan berjalan: Januari s/d bulan sekarang di tahun selected_year
        current_month = today.month if selected_year == today.year else 12
        maintenances = (
            Maintenance.objects
            .filter(date__year=selected_year, date__month__lte=current_month)
            .select_related(*terkait)
            .order_by('date')
        )
        period_label = f"Januari — {month_names[current_month-1]} {selected_year}"
        # Ringkasan per bulan untuk YTD — satu query GROUP BY, bukan 3 query per bulan.
        # .order_by() WAJIB: tanpa itu ordering queryset ('date') ikut masuk
        # GROUP BY, jadi tiap datetime jadi kelompok sendiri dan semua bulan
        # terbaca 1 — grafik tren jadi garis datar yang salah.
        per_bulan = {
            row['date__month']: row
            for row in maintenances.order_by().values('date__month').annotate(
                total=Count('id'), done=agg_done, open=agg_open,
                preventive=agg_prev, corrective=agg_corr,
            )
        }
        monthly_summary = [
            {
                'month_name': month_names[m-1],
                'total':      per_bulan.get(m, {}).get('total', 0),
                'done':       per_bulan.get(m, {}).get('done', 0),
                'open':       per_bulan.get(m, {}).get('open', 0),
                'preventive': per_bulan.get(m, {}).get('preventive', 0),
                'corrective': per_bulan.get(m, {}).get('corrective', 0),
            }
            for m in range(1, current_month + 1)
        ]
    else:
        maintenances = (
            Maintenance.objects
            .filter(date__year=selected_year, date__month=selected_month)
            .select_related(*terkait)
            .order_by('date')
        )
        period_label   = f"{month_names[selected_month-1]} {selected_year}"
        monthly_summary = []

    ringkasan = maintenances.aggregate(
        total=Count('id'),
        done=agg_done,
        open=agg_open,
        preventive=agg_prev,
        corrective=agg_corr,
    )

    # Satu query GROUP BY, bukan 2 query tambahan per jenis perangkat.
    # order_by() dulu supaya ordering warisan tidak ikut jadi kunci GROUP BY.
    by_type = list(
        maintenances.order_by().values('device__jenis__name')
        .annotate(total=Count('id'), done=agg_done, open=agg_open,
                  preventive=agg_prev, corrective=agg_corr)
        .order_by('device__jenis__name')
    )

    # Rincian corrective hanya dihitung kalau memang ada — periode tanpa
    # corrective tidak perlu dua query tambahan.
    corrective = _ringkasan_corrective(maintenances) if ringkasan['corrective'] else None

    month_choices = [{'value': i+1, 'label': n} for i, n in enumerate(month_names)]
    first_year = (
        Maintenance.objects.order_by('date').first().date.year
        if Maintenance.objects.exists() else today.year
    )
    year_choices = list(range(first_year, today.year + 1))

    # Tabel detail dipotong per halaman — sebelumnya seluruh baris satu periode
    # (bisa ribuan, dan mode YTD menarik satu tahun penuh) dirender sekaligus.
    paginator = Paginator(maintenances, BARIS_PER_HALAMAN)
    page_obj  = paginator.get_page(request.GET.get('page'))

    # Querystring filter tanpa 'page', supaya tautan halaman tidak kehilangan periode
    params = request.GET.copy()
    params.pop('page', None)
    querystring = params.urlencode()

    return render(request, 'maintenance/maintenance_report.html', {
        'maintenances':    page_obj.object_list,
        'page_obj':        page_obj,
        'paginator':       paginator,
        'querystring':     querystring,
        'summary':         ringkasan,
        'by_type':         by_type,
        'corrective':      corrective,
        'selected_month':  selected_month,
        'selected_year':   selected_year,
        'month_choices':   month_choices,
        'year_choices':    year_choices,
        'period_label':    period_label,
        'mode':            mode,
        'monthly_summary': monthly_summary,
    })


# ─────────────────────────────────────────────────────────────────────
# EXPORT EXCEL
# ─────────────────────────────────────────────────────────────────────
@login_required
def export_maintenance_excel(request):
    status    = request.GET.get('status') or ''
    lokasi    = request.GET.get('lokasi') or ''
    jenis_id  = request.GET.get('jenis') or ''
    date_from = request.GET.get('date_from') or ''
    date_to   = request.GET.get('date_to') or ''
    year      = int(request.GET.get('year') or date.today().year)
    month     = request.GET.get('month') or ''
    mode      = request.GET.get('mode', 'monthly')

    month_names = [
        'Januari','Februari','Maret','April','Mei','Juni',
        'Juli','Agustus','September','Oktober','November','Desember'
    ]

    qs = Maintenance.objects.select_related(
        'device','device__jenis','signed_by'
    ).prefetch_related('technicians').order_by('date')

    if mode == 'ytd':
        current_month = date.today().month if year == date.today().year else 12
        qs = qs.filter(date__year=year, date__month__lte=current_month)
        filename = f"pemeliharaan_YTD_{year}_Jan-{month_names[current_month-1]}.xlsx"
        title    = f"LAPORAN PEMELIHARAAN {year} (Januari — {month_names[current_month-1]})"
    else:
        if status:    qs = qs.filter(status=status)
        if lokasi:    qs = qs.filter(device__lokasi__iexact=lokasi)
        if jenis_id:  qs = qs.filter(device__jenis_id=jenis_id)
        # Aturan rentang yang sama dengan daftar — Export tidak boleh memuat
        # baris berbeda dari layar yang sedang dilihat.
        qs = _saring_rentang_tanggal(qs, date_from, date_to)
        if year and month:
            qs = qs.filter(date__year=int(year), date__month=int(month))
            filename = f"pemeliharaan_{year}_{month_names[int(month)-1]}.xlsx"
            title    = f"DATA PEMELIHARAAN {month_names[int(month)-1]} {year}"
        else:
            filename = "pemeliharaan_fasop.xlsx"
            title    = "DATA PEMELIHARAAN PERALATAN FASOP UP2B"

    # ── Style helpers ────────────────────────────────────────────────
    hdr_fill  = PatternFill("solid", fgColor="0F172A")
    hdr_font  = Font(bold=True, color="FFFFFF", size=10)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c_align   = Alignment(horizontal="center", vertical="center")
    l_align   = Alignment(vertical="center", wrap_text=True)
    thin      = Border(left=Side(style='thin'), right=Side(style='thin'),
                       top=Side(style='thin'),  bottom=Side(style='thin'))
    done_fill = PatternFill("solid", fgColor="D1FAE5")
    open_fill = PatternFill("solid", fgColor="FEF3C7")
    alt_fill  = PatternFill("solid", fgColor="F8FAFC")
    norm_fill = PatternFill("solid", fgColor="DCFCE7")
    abnorm_fill = PatternFill("solid", fgColor="FEE2E2")

    def write_header(ws, title_text, headers, col_widths, color="0F172A"):
        ncols = len(headers)
        last  = get_column_letter(ncols)
        ws.merge_cells(f"A1:{last}1")
        ws["A1"].value     = title_text
        ws["A1"].font      = Font(bold=True, size=12)
        ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
        ws["A1"].fill      = PatternFill("solid", fgColor="EFF6FF")
        ws.row_dimensions[1].height = 28
        ws.merge_cells(f"A2:{last}2")
        ws["A2"].value     = f"Dicetak: {date.today().strftime('%d %B %Y')}"
        ws["A2"].alignment = Alignment(horizontal="center")
        ws["A2"].font      = Font(size=10, italic=True, color="64748B")
        ws.row_dimensions[3].height = 6
        hf = PatternFill("solid", fgColor=color)
        for ci, (h, w) in enumerate(zip(headers, col_widths), 1):
            cell = ws.cell(row=4, column=ci, value=h)
            cell.font      = hdr_font
            cell.fill      = hf
            cell.alignment = hdr_align
            cell.border    = thin
            ws.column_dimensions[get_column_letter(ci)].width = w
        ws.row_dimensions[4].height = 22
        ws.freeze_panes = "A5"

    def write_rows_maintenance(ws, rows_qs, start_row=5):
        """Sheet mode maintenance biasa."""
        for ri, m in enumerate(rows_qs, 1):
            wr = ri + start_row - 1
            techs = ", ".join(
                t.get_full_name() or t.username for t in m.technicians.all()
            ) or (", ".join(m.pelaksana_names) if m.pelaksana_names else "-")
            row_data = [
                ri,
                m.date.strftime("%d/%m/%Y"),
                m.date.strftime("%B"),
                str(m.device),
                m.device.lokasi or "-",
                m.maintenance_type,
                techs,
                m.description or "-",
                m.status,
            ]
            for ci, val in enumerate(row_data, 1):
                cell = ws.cell(row=wr, column=ci, value=val)
                cell.border    = thin
                cell.alignment = c_align if ci in [1,2,3,6,9] else l_align
                if ci == 9:
                    cell.fill = done_fill if val == "Done" else open_fill
                    cell.font = Font(bold=True, color="065F46" if val == "Done" else "92400E")
                elif ri % 2 == 0:
                    cell.fill = alt_fill
            ws.row_dimensions[wr].height = 18

    def write_rows_assessment(ws, devices_qs, maint_map, start_row=5):
        """Sheet per jenis — format asesmen."""
        for ri, dev in enumerate(devices_qs, 1):
            wr = ri + start_row - 1
            # Ambil maintenance terakhir di periode YTD
            last_maint = maint_map.get(dev.pk)
            tgl_assesmen = last_maint.date.strftime("%d/%m/%Y") if last_maint else "—"
            # Hasil asesmen dari status_operasi device
            status_op = (dev.status_operasi or "").lower()
            # Standby ON/OFF alatnya masih baik; hanya Tidak Operasi yang berarti rusak.
            if status_op != "tidak_operasi":
                hasil   = "Normal"
                h_fill  = norm_fill
                h_color = "166534"
            else:
                hasil   = "Tidak Normal"
                h_fill  = abnorm_fill
                h_color = "991B1B"
            row_data = [
                ri,
                "UP2B MAKASSAR",
                dev.lokasi or "—",
                dev.merk or "—",
                dev.type or "—",
                hasil,
                tgl_assesmen,
                dev.keterangan or "—",
            ]
            for ci, val in enumerate(row_data, 1):
                cell = ws.cell(row=wr, column=ci, value=val)
                cell.border    = thin
                cell.alignment = c_align if ci in [1,2,7] else l_align
                if ci == 6:
                    cell.fill = h_fill
                    cell.font = Font(bold=True, color=h_color)
                elif ri % 2 == 0:
                    cell.fill = alt_fill
            ws.row_dimensions[wr].height = 18

    def write_sheet_corrective(wb, rows_qs):
        """Sheet rincian corrective — jenis kerusakan, tindakan, durasi, tiket.

        Baris corrective tetap ada di sheet data utama; sheet ini menambah
        isian khas corrective yang tidak punya kolom di sana. Tidak dibuat
        kalau periode/filternya tidak memuat corrective sama sekali.
        """
        corr_qs = (rows_qs.filter(maintenance_type='Corrective')
                   .select_related('corrective_detail', 'corrective_detail__gangguan'))
        if not corr_qs.exists():
            return
        ws_c = wb.create_sheet("Corrective")
        ws_c.sheet_properties.tabColor = "EA580C"
        headers = ["No", "Tanggal", "Perangkat", "Lokasi", "Jenis Kerusakan",
                   "Deskripsi Masalah", "Tindakan", "Komponen Diganti", "Durasi",
                   "Status Perbaikan", "Tiket Gangguan", "Pelaksana", "Status"]
        widths  = [5, 12, 25, 20, 20, 35, 35, 22, 14, 18, 20, 22, 10]
        write_header(ws_c, f"CORRECTIVE — {title}", headers, widths, "9A3412")
        for ri, m in enumerate(corr_qs, 1):
            wr = ri + 4
            try:
                c = m.corrective_detail
            except ObjectDoesNotExist:
                c = None
            techs = ", ".join(
                t.get_full_name() or t.username for t in m.technicians.all()
            ) or (", ".join(m.pelaksana_names) if m.pelaksana_names else "-")
            if c:
                komponen = (c.nama_komponen or "Ya") if c.komponen_diganti else "-"
                menit = (c.durasi_jam or 0) * 60 + (c.durasi_menit or 0)
                row_data = [
                    ri, dj_timezone.localtime(m.date).strftime("%d/%m/%Y"), str(m.device),
                    m.device.lokasi or "-", c.get_jenis_kerusakan_display() or "-",
                    c.deskripsi_masalah or "-", c.tindakan or "-", komponen,
                    _format_menit(menit), c.get_status_perbaikan_display(),
                    c.gangguan.nomor_gangguan if c.gangguan else "-", techs, m.status,
                ]
            else:
                row_data = [ri, dj_timezone.localtime(m.date).strftime("%d/%m/%Y"), str(m.device),
                            m.device.lokasi or "-", "-", m.description or "-", "-", "-",
                            "—", "-", "-", techs, m.status]
            for ci, val in enumerate(row_data, 1):
                cell = ws_c.cell(row=wr, column=ci, value=val)
                cell.border    = thin
                cell.alignment = c_align if ci in [1, 2, 9, 13] else l_align
                if ci == 13:
                    cell.fill = done_fill if val == "Done" else open_fill
                    cell.font = Font(bold=True, color="065F46" if val == "Done" else "92400E")
                elif ri % 2 == 0:
                    cell.fill = alt_fill

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    if mode == "ytd":
        # ── Sheet Ringkasan YTD ──────────────────────────────────────
        ws_sum = wb.create_sheet("Ringkasan")
        ws_sum.sheet_properties.tabColor = "0F172A"
        ws_sum.merge_cells("A1:G1")
        ws_sum["A1"].value     = title
        ws_sum["A1"].font      = Font(bold=True, size=12)
        ws_sum["A1"].alignment = Alignment(horizontal="center", vertical="center")
        ws_sum["A1"].fill      = PatternFill("solid", fgColor="EFF6FF")
        ws_sum.row_dimensions[1].height = 28

        sum_headers = ["Bulan", "Total", "Preventive", "Corrective", "Done", "Open"]
        sum_widths  = [18, 10, 14, 14, 10, 10]
        for ci, (h, w) in enumerate(zip(sum_headers, sum_widths), 1):
            cell = ws_sum.cell(row=3, column=ci, value=h)
            cell.font = hdr_font; cell.fill = hdr_fill
            cell.alignment = hdr_align; cell.border = thin
            ws_sum.column_dimensions[get_column_letter(ci)].width = w
        ws_sum.row_dimensions[3].height = 20

        for ri, m_name in enumerate(month_names[:current_month], 1):
            m_qs = qs.filter(date__month=ri)
            row_data = [
                m_name, m_qs.count(),
                m_qs.filter(maintenance_type="Preventive").count(),
                m_qs.filter(maintenance_type="Corrective").count(),
                m_qs.filter(status="Done").count(),
                m_qs.filter(status="Open").count(),
            ]
            for ci, val in enumerate(row_data, 1):
                cell = ws_sum.cell(row=ri+3, column=ci, value=val)
                cell.border    = thin
                cell.alignment = c_align if ci > 1 else Alignment(vertical="center")
                if ri % 2 == 0: cell.fill = alt_fill
            ws_sum.row_dimensions[ri+3].height = 18

        # Total row
        tr = current_month + 4
        total_row = ["TOTAL", qs.count(),
                     qs.filter(maintenance_type="Preventive").count(),
                     qs.filter(maintenance_type="Corrective").count(),
                     qs.filter(status="Done").count(),
                     qs.filter(status="Open").count()]
        for ci, val in enumerate(total_row, 1):
            cell = ws_sum.cell(row=tr, column=ci, value=val)
            cell.font   = Font(bold=True)
            cell.fill   = PatternFill("solid", fgColor="DBEAFE")
            cell.border = thin
            cell.alignment = c_align if ci > 1 else Alignment(vertical="center")

        # ── Buat maint_map: device_pk → maintenance terakhir di YTD ─
        from django.db.models import Max
        # Ambil pk maintenance terbaru per device dalam periode YTD
        latest_ids = (
            qs.values("device_id")
              .annotate(latest=Max("date"))
        )
        maint_map = {}
        for row in latest_ids:
            m = qs.filter(device_id=row["device_id"], date=row["latest"]).first()
            if m:
                maint_map[row["device_id"]] = m

        # ── Sheet per jenis perangkat ────────────────────────────────
        JENIS_COLORS = {
            "Router": "2563EB", "Switch": "7C3AED", "PLC": "0891B2",
            "Radio": "D97706", "VoIP": "9333EA", "Multiplexer": "0D9488",
            "Catu Daya": "EA580C", "Rectifier": "DC2626",
            "Teleproteksi": "4F46E5", "Genset": "16A34A",
        }
        from devices.models import DeviceType
        asmt_headers = ["No", "UP2B", "Lokasi", "Merk", "Type",
                        "Hasil Asesmen (Status Aset)", "Tanggal Asesmen", "Keterangan"]
        asmt_widths  = [5, 18, 22, 20, 20, 28, 18, 30]

        all_jenis = DeviceType.objects.order_by("name")
        for jenis in all_jenis:
            devs = Device.objects.filter(
                jenis=jenis, is_deleted=False
            ).order_by("lokasi", "nama")
            if not devs.exists():
                continue
            sheet_name = jenis.name[:31]
            color = JENIS_COLORS.get(jenis.name, "334155")
            ws_j  = wb.create_sheet(sheet_name)
            ws_j.sheet_properties.tabColor = color
            write_header(ws_j, f"{jenis.name.upper()} — {title}", asmt_headers, asmt_widths, color)
            write_rows_assessment(ws_j, devs, maint_map)

        # ── Sheet semua data maintenance ─────────────────────────────
        ws_all = wb.create_sheet("Semua Data Maintenance")
        ws_all.sheet_properties.tabColor = "64748B"
        maint_headers = ["No","Tanggal","Bulan","Perangkat","Lokasi","Jenis Maint.","Pelaksana","Deskripsi","Status"]
        maint_widths  = [5, 12, 12, 25, 20, 14, 20, 35, 10]
        write_header(ws_all, title, maint_headers, maint_widths)
        write_rows_maintenance(ws_all, qs)
        write_sheet_corrective(wb, qs)

    else:
        ws = wb.create_sheet("Data Pemeliharaan")
        headers    = ["No","Tanggal","Bulan","Perangkat","Lokasi","Jenis Maint.","Pelaksana","Deskripsi","Status"]
        col_widths = [5, 12, 12, 25, 20, 14, 20, 35, 10]
        write_header(ws, title, headers, col_widths)
        write_rows_maintenance(ws, qs)
        write_sheet_corrective(wb, qs)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response

# ─────────────────────────────────────────────────────────────────────
# BERITA ACARA ASESMEN PERALATAN
# ─────────────────────────────────────────────────────────────────────

BULAN_ID = ['Januari','Februari','Maret','April','Mei','Juni',
            'Juli','Agustus','September','Oktober','November','Desember']

BA_GRUP_MAP = {
    'TELEKOMUNIKASI': [
        'Router','Switch','Radio','VoIP','Multiplexer','PLC','Teleproteksi','RoIP',
        'Server Telkom','PABX','Catu Daya',
    ],
    'SCADA': [
        'RTU','SAS','Server SCADA','UPS','IED BCU','Clock Server',
        'Serial Server','Router SAS','Switch SAS','Inverter','GENSET',
    ],
    'PROSIS': [
        'RELE DEFENSE SCHEME','Master Trip','UFLS','DFR','Server Prosis',
    ],
}

def _ba_hitung(jenis_list, year, bulan, core_label=None):
    """Hitung rekap satu grup peralatan untuk Berita Acara.
    core_label: jika diisi, Workstation PC dengan spesifikasi.core=core_label
    akan ikut dihitung dalam grup ini.
    """
    devs = Device.objects.filter(is_deleted=False, jenis__name__in=jenis_list)
    if core_label:
        ws_qs = Device.objects.filter(
            is_deleted=False,
            jenis__name__iexact='Workstation PC',
            spesifikasi__core=core_label,
        )
        devs = (devs | ws_qs).distinct()
    total   = devs.count()
    # Tidak normal = rusak (Tidak Operasi). Standby ON/OFF alatnya masih baik.
    tdk_nrm = devs.filter(status_operasi='tidak_operasi').count()
    normal  = total - tdk_nrm
    sudah_ids = set(Maintenance.objects.filter(
        device__in=devs,
        date__year=year,
        date__month__lte=bulan,
    ).values_list('device_id', flat=True))
    sudah = len(sudah_ids)
    belum = total - sudah
    return {'total': total, 'normal': normal, 'tidak_normal': tdk_nrm,
            'sudah': sudah, 'belum': belum}


def _ba_params(request):
    """Baca parameter filter dari GET: year, bulan, telkom[], scada[], prosis[]."""
    today = date.today()
    year  = int(request.GET.get('year',  today.year))
    bulan = int(request.GET.get('bulan', today.month))
    submitted = 'year' in request.GET or 'telkom' in request.GET
    if submitted:
        sel_telkom = request.GET.getlist('telkom') or []
        sel_scada  = request.GET.getlist('scada')  or []
        sel_prosis = request.GET.getlist('prosis') or []
    else:
        sel_telkom = BA_GRUP_MAP['TELEKOMUNIKASI']
        sel_scada  = BA_GRUP_MAP['SCADA']
        sel_prosis = BA_GRUP_MAP['PROSIS']
    return year, bulan, sel_telkom, sel_scada, sel_prosis


# Map nama grup → nilai spesifikasi.core Workstation PC yang ikut dihitung
_BA_CORE_LABEL = {
    'TELEKOMUNIKASI': 'Telekomunikasi',
    'SCADA':          'SCADA',
    'PROSIS':         'PROSIS',
}


def _ba_rekap(year, bulan, sel_telkom, sel_scada, sel_prosis):
    """Bangun list rekap [{grup, total, normal, tidak_normal, sudah, belum}]."""
    rekap = []
    for grup_nama, jenis_list in [
        ('TELEKOMUNIKASI', sel_telkom),
        ('SCADA',          sel_scada),
        ('PROSIS',         sel_prosis),
    ]:
        if jenis_list:
            core_label = _BA_CORE_LABEL.get(grup_nama)
            data = _ba_hitung(jenis_list, year, bulan, core_label=core_label)
            rekap.append({'grup': grup_nama, **data})
    return rekap


@login_required
def berita_acara_config(request):
    """Halaman konfigurasi Berita Acara — pilih peralatan, periode, pratinjau rekap."""
    today = date.today()
    year, bulan, sel_telkom, sel_scada, sel_prosis = _ba_params(request)
    rekap = _ba_rekap(year, bulan, sel_telkom, sel_scada, sel_prosis)

    first_year = (Maintenance.objects.order_by('date').first().date.year
                  if Maintenance.objects.exists() else today.year)
    year_choices  = list(range(first_year, today.year + 1))
    bulan_choices = list(enumerate(BULAN_ID, start=1))   # [(1,'Januari'), ...]

    groups = [
        {'key': 'telkom', 'nama': 'TELEKOMUNIKASI', 'icon': 'broadcast',        'border': '#bfdbfe', 'bg': '#eff6ff', 'color': '#1d4ed8',
         'jenis_list': BA_GRUP_MAP['TELEKOMUNIKASI'], 'selected': sel_telkom},
        {'key': 'scada',  'nama': 'SCADA',          'icon': 'cpu',              'border': '#bbf7d0', 'bg': '#f0fdf4', 'color': '#065f46',
         'jenis_list': BA_GRUP_MAP['SCADA'],          'selected': sel_scada},
        {'key': 'prosis', 'nama': 'PROSIS',         'icon': 'lightning-charge', 'border': '#fde68a', 'bg': '#fffbeb', 'color': '#92400e',
         'jenis_list': BA_GRUP_MAP['PROSIS'],         'selected': sel_prosis},
    ]

    return render(request, 'maintenance/berita_acara_config.html', {
        'rekap':         rekap,
        'groups':        groups,
        'selected_year': year,
        'selected_bulan': bulan,
        'year_choices':  year_choices,
        'bulan_choices': bulan_choices,
        'bulan_str':     BULAN_ID[bulan - 1],
        'tahun_str':     str(year),
    })


@login_required
def berita_acara_excel(request):
    """Generate Berita Acara Asesmen — landscape A4, siap print 1 halaman."""
    import os
    from django.conf import settings
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.utils import get_column_letter

    year, bulan, sel_telkom, sel_scada, sel_prosis = _ba_params(request)
    bulan_str = BULAN_ID[bulan - 1]
    tahun_str = str(year)
    rekap = _ba_rekap(year, bulan, sel_telkom, sel_scada, sel_prosis)

    # ── Workbook ─────────────────────────────────────────────────────
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Berita Acara'

    ws.page_setup.paperSize   = ws.PAPERSIZE_A4
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToPage   = True
    ws.page_setup.fitToWidth  = 1
    ws.page_setup.fitToHeight = 1
    ws.page_margins.left   = 0.4
    ws.page_margins.right  = 0.4
    ws.page_margins.top    = 0.4
    ws.page_margins.bottom = 0.4
    ws.page_margins.header = 0
    ws.page_margins.footer = 0
    ws.sheet_view.showGridLines = False

    # A=margin, B=label, C=GRUP, D=TOTAL, E=SUDAH, F=TIDAK NORMAL, G=BELUM, H=margin
    col_cfg = [
        ('A', 1.5),
        ('B', 6),
        ('C', 38),
        ('D', 14),
        ('E', 18),
        ('F', 16),
        ('G', 18),
        ('H', 1.5),
    ]
    for col_letter, width in col_cfg:
        ws.column_dimensions[col_letter].width = width

    for r in range(1, 45):
        ws.row_dimensions[r].height = 14

    thin   = Side(style='thin')
    TNR    = 'Times New Roman'

    def brd(l=None, r=None, t=None, b=None, all_thin=False):
        s = thin if all_thin else None
        return Border(
            left=l or s or Side(style=None),
            right=r or s or Side(style=None),
            top=t or s or Side(style=None),
            bottom=b or s or Side(style=None),
        )
    box = brd(all_thin=True)

    def C(row, col, val='', bold=False, sz=10, color='000000',
          ha='left', va='center', wrap=False, bg=None, border=None, italic=False):
        c = ws.cell(row=row, column=col, value=val)
        c.font      = Font(name=TNR, bold=bold, size=sz, color=color, italic=italic)
        c.alignment = Alignment(horizontal=ha, vertical=va, wrap_text=wrap)
        if bg:     c.fill   = PatternFill('solid', fgColor=bg)
        if border: c.border = border
        return c

    def MG(r1, c1, r2, c2):
        ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)

    cB, cC, cD, cE, cF, cG = 2, 3, 4, 5, 6, 7

    # ── Logo PLN ─────────────────────────────────────────────────────
    logo_path = os.path.join(settings.BASE_DIR, 'static', 'img', 'pln_logo_conv.png')
    if os.path.exists(logo_path):
        img        = XLImage(logo_path)
        img.width  = 55
        img.height = 55
        img.anchor = 'D1'
        ws.add_image(img)
        ws.row_dimensions[1].height = 42

    # ── Judul ─────────────────────────────────────────────────────────
    r = 2
    ws.row_dimensions[r].height = 10

    r = 3
    ws.row_dimensions[r].height = 22
    MG(r, cB, r, cG)
    C(r, cB, 'BERITA ACARA', bold=True, sz=14, ha='center', va='center')

    r = 4
    ws.row_dimensions[r].height = 18
    MG(r, cB, r, cG)
    C(r, cB, 'Penyampaian Data Hasil Asesmen Peralatan Fasilitas Operasi',
      bold=True, sz=12, ha='center', va='center')

    r = 5
    ws.row_dimensions[r].height = 16
    MG(r, cB, r, cG)
    C(r, cB, f'Bulan Januari s.d. {bulan_str} {tahun_str}',
      sz=11, ha='center', va='center')

    r = 6
    ws.row_dimensions[r].height = 8

    # ── Teks pembuka ──────────────────────────────────────────────────
    r = 7
    ws.row_dimensions[r].height = 28
    MG(r, cB, r, cG)
    C(r, cB,
      'Berikut disampaikan tabel rekap hasil asesmen peralatan Fasilitas Operasi '
      'UP2B Sistem Makassar sebagai berikut :',
      sz=10, va='center', wrap=True)

    r = 8
    ws.row_dimensions[r].height = 4

    # ── Tabel header ──────────────────────────────────────────────────
    HBG = 'BFBFBF'
    r = 9
    ws.row_dimensions[r].height   = 14
    ws.row_dimensions[r+1].height = 20

    for col in [cC, cD, cE, cF, cG]:
        MG(r, col, r+1, col)
    labels = {
        cC: 'GRUP',
        cD: 'TOTAL\nPERALATAN',
        cE: 'SUDAH\nMAINTENANCE',
        cF: 'TIDAK\nNORMAL',
        cG: 'BELUM\nMAINTENANCE',
    }
    for col, lbl in labels.items():
        C(r, col, lbl, bold=True, sz=10, ha='center', va='center',
          bg=HBG, border=box, wrap=True)
        ws.cell(r+1, col).border = box

    # ── Data rekap ────────────────────────────────────────────────────
    r = 11
    for i, row in enumerate(rekap):
        ws.row_dimensions[r+i].height = 18
        alt = 'F2F2F2' if i % 2 == 1 else None
        C(r+i, cC, row['grup'],        sz=10, ha='center', va='center', bg=alt, border=box)
        C(r+i, cD, row['total'],       sz=10, ha='center', va='center', bg=alt, border=box)
        cs = C(r+i, cE, row['sudah'], sz=10, ha='center', va='center', bg=alt, border=box)
        if row['sudah'] > 0:
            cs.font = Font(name=TNR, bold=True, size=10, color='375623')
        cn = C(r+i, cF, row['tidak_normal'], sz=10, ha='center', va='center', bg=alt, border=box)
        if row['tidak_normal'] > 0:
            cn.font = Font(name=TNR, bold=True, size=10, color='C00000')
        cb = C(r+i, cG, row['belum'], sz=10, ha='center', va='center', bg=alt, border=box)
        if row['belum'] > 0:
            cb.font = Font(name=TNR, bold=True, size=10, color='C55A11')

    r = r + len(rekap) + 1

    # ── Teks penutup ──────────────────────────────────────────────────
    ws.row_dimensions[r].height = 26
    MG(r, cB, r, cG)
    C(r, cB,
      'Berdasarkan rekap data di atas, dilampirkan detail informasi aset untuk hasil ABNORMAL.',
      sz=10, va='center', wrap=True)

    r += 2
    # ── Tanggal ───────────────────────────────────────────────────────
    ws.row_dimensions[r].height = 16
    MG(r, cE, r, cG)
    C(r, cE, f'Makassar,     {bulan_str} {tahun_str}', sz=10, ha='center')

    r += 2
    # ── Tanda Tangan ─────────────────────────────────────────────────
    ws.row_dimensions[r].height = 16
    MG(r, cB, r, cC)
    C(r, cB, 'Disahkan Oleh :', sz=10, ha='center',
      border=brd(l=thin, r=thin, t=thin))
    MG(r, cE, r, cG)
    C(r, cE, 'Disusun Oleh :', sz=10, ha='center',
      border=brd(l=thin, r=thin, t=thin))

    r += 1
    ws.row_dimensions[r].height = 16
    MG(r, cB, r, cC)
    C(r, cB, 'MUP2B SISTEM MAKASSAR', bold=True, sz=10, ha='center',
      border=brd(l=thin, r=thin))
    MG(r, cE, r, cG)
    C(r, cE, 'ASMAN FASOP UP2B SISTEM MAKASSAR', bold=True, sz=10, ha='center',
      border=brd(l=thin, r=thin))

    for ttd_r in range(r+1, r+5):
        ws.row_dimensions[ttd_r].height = 18
        MG(ttd_r, cB, ttd_r, cC)
        ws.cell(ttd_r, cB).border = brd(l=thin, r=thin)
        MG(ttd_r, cE, ttd_r, cG)
        ws.cell(ttd_r, cE).border = brd(l=thin, r=thin)

    name_r = r + 5
    ws.row_dimensions[name_r].height = 16
    MG(name_r, cB, name_r, cC)
    C(name_r, cB, '(                                             )',
      sz=10, ha='center', border=brd(l=thin, r=thin, b=thin))
    MG(name_r, cE, name_r, cG)
    C(name_r, cE, '(                                             )',
      sz=10, ha='center', border=brd(l=thin, r=thin, b=thin))

    ws.print_area = f'A1:{get_column_letter(8)}{name_r + 1}'

    resp = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    fname = f'Berita_Acara_Asesmen_{bulan_str}_{tahun_str}.xlsx'
    resp['Content-Disposition'] = f'attachment; filename="{fname}"'
    wb.save(resp)
    return resp


@login_required
def berita_acara_pdf(request):
    """Generate Berita Acara Asesmen dalam format PDF via WeasyPrint."""
    import os
    from django.conf import settings
    from django.template.loader import render_to_string

    year, bulan, sel_telkom, sel_scada, sel_prosis = _ba_params(request)
    bulan_str = BULAN_ID[bulan - 1]
    tahun_str = str(year)
    rekap = _ba_rekap(year, bulan, sel_telkom, sel_scada, sel_prosis)

    logo_b64 = ''
    logo_path = os.path.join(settings.BASE_DIR, 'static', 'img', 'pln_logo_conv.png')
    if os.path.exists(logo_path):
        import base64
        with open(logo_path, 'rb') as f:
            logo_b64 = base64.b64encode(f.read()).decode()

    ctx = {
        'rekap':     rekap,
        'bulan_str': bulan_str,
        'tahun_str': tahun_str,
        'logo_b64':  logo_b64,
    }

    try:
        import weasyprint
        html_string = render_to_string('maintenance/pdf/berita_acara.html', ctx)
        html = weasyprint.HTML(string=html_string)
        pdf_bytes = html.write_pdf()
        resp = HttpResponse(pdf_bytes, content_type='application/pdf')
        fname = f'Berita_Acara_Asesmen_{bulan_str}_{tahun_str}.pdf'
        resp['Content-Disposition'] = f'attachment; filename="{fname}"'
        return resp
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)


# ─────────────────────────────────────────────────────────────────────
# BLANK FORM PDF — formulir kosong tanpa data, langsung dari device
# ─────────────────────────────────────────────────────────────────────
@login_required
@xframe_options_exempt
def blank_maintenance_pdf(request, device_id):
    """Render PDF formulir kosong untuk perangkat tertentu — tidak perlu simpan data."""
    from io import BytesIO
    try:
        from .pdf_weasy import build_pdf_weasy as build_pdf
    except (ImportError, OSError):
        return HttpResponse('WeasyPrint tidak tersedia.', status=500)

    device = get_object_or_404(Device, pk=device_id)
    device_kind = device.jenis.name.strip().upper() if device.jenis else 'GENERIC'

    data = {
        'device_kind':      device_kind,
        'maintenance_type': 'Preventive',
        'print_date':       dj_timezone.localtime(dj_timezone.now()).strftime('%d %B %Y  %H:%M'),
        'print_by':         request.user.get_full_name() or request.user.username,
        'signatures':       {},
        'info': {
            'device_name':      device.nama,
            'device_type':      str(device.jenis) if device.jenis else '-',
            'lokasi':           device.lokasi or '-',
            'ip_address':       device.ip_address or '-',
            'serial_number':    device.serial_number or '-',
            'merk':             device.merk or '-',
            'type':             device.type or '-',
            'date':             '______________________',
            'maintenance_type': 'Preventive',
            'technician':       '',
            'status':           '-',
            'description':      '',
            'catatan_am':       '',
            'signed_by':        '',
        },
        # semua field detail kosong — template akan tampilkan "-" atau kosong
        'fisik': {}, 'pengukuran': {}, 'port': {}, 'sfp_ports': [],
        'catatan_tambahan': '',
        'plc': {}, 'radio': {}, 'repeater': {}, 'voip': {}, 'mux': {}, 'rectifier': {},
        'tp': {}, 'genset': {}, 'rtu': {}, 'sas': {}, 'bcu': {}, 'roip': {}, 'ups': {},
        'freq_relay': {}, 'corrective': {}, 'master_trip': {}, 'dfr': {},
    }

    buffer = BytesIO()
    try:
        build_pdf(data, buffer)
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)
    buffer.seek(0)

    filename = f"FORMULIR_{device.nama}_{device_kind}.pdf".replace(' ', '_')
    response = HttpResponse(buffer, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="{filename}"'
    return response


# ─────────────────────────────────────────────────────────────────────
# EXPORT PDF LAPORAN PEMELIHARAAN
# ─────────────────────────────────────────────────────────────────────
@login_required
@xframe_options_exempt
def export_maintenance_pdf(request, pk):
    # Coba WeasyPrint dulu, fallback ke ReportLab jika tidak tersedia
    try:
        from .pdf_weasy import build_pdf_weasy as build_pdf
    except (ImportError, OSError):
        from .pdf_export import build_pdf

    maintenance = get_object_or_404(Maintenance, pk=pk)

    # Pemeliharaan hasil validasi form offline: dokumennya ADALAH berkas yang
    # diunggah teknisi. Membuat PDF dari detail kosong hanya menghasilkan
    # lembar tanpa isi — semua tombol PDF/Preview di daftar mana pun
    # karenanya menyajikan berkas aslinya.
    try:
        form_offline = maintenance.form_offline
    except ObjectDoesNotExist:
        form_offline = None
    if form_offline and form_offline.berkas:
        return _sajikan_berkas_form_offline(form_offline)

    device      = maintenance.device
    device_kind = device.jenis.name.strip().upper() if device.jenis else 'GENERIC'

    # ── Ambil detail sesuai jenis ──────────────────────────────────
    router_detail = plc_detail = radio_detail = repeater_detail = None
    voip_detail = mux_detail = rect_detail = tp_detail = genset_detail = rtu_detail = sas_detail = roip_detail = ups_detail = freq_relay_detail = bcu_detail = None
    master_trip_detail = dfr_detail = None

    def _try(fn):
        try: return fn()
        except Exception: return None

    if device_kind in ('ROUTER', 'SWITCH'):
        router_detail = _try(lambda: maintenance.maintenancerouter)
    elif device_kind == 'PLC':
        plc_detail = _try(lambda: maintenance.maintenanceplc)
    elif device_kind == 'RADIO':
        radio_detail = _try(lambda: maintenance.maintenanceradio)
    elif device_kind in ('REPEATER', 'REPEATER & TOWER'):
        repeater_detail = _try(lambda: maintenance.maintenancerepeater)
    elif device_kind == 'VOIP':
        voip_detail = _try(lambda: maintenance.maintenancevoip)
    elif device_kind == 'MULTIPLEXER':
        mux_detail = _try(lambda: maintenance.maintenancemux)
    elif device_kind in ('RECTIFIER', 'CATU DAYA', 'CATUDAYA', 'RECTIFIER & BATTERY'):
        rect_detail = _try(lambda: maintenance.maintenancerectifier)
    elif device_kind == 'TELEPROTEKSI':
        tp_detail = _try(lambda: maintenance.maintenanceteleproteksi)
    elif device_kind == 'GENSET':
        genset_detail = _try(lambda: maintenance.maintenancegenset)
    elif device_kind == 'RTU':
        if _is_ak3_rtu(device):
            rtu_detail = _try(lambda: maintenance.maintenancertu)
        else:
            sas_detail = _try(lambda: maintenance.maintenancertugeneric)
            device_kind = 'RTU_GENERIC'
    elif device_kind in ('IED BCU', 'BCU'):
        bcu_detail = _try(lambda: maintenance.maintenancebcu)
    elif device_kind in ('SAS', 'SERVER SCADA', 'GATEWAY SAS'):
        sas_detail = _try(lambda: maintenance.maintenancesas)
    elif device_kind in ('ROIP',):
        roip_detail = _try(lambda: maintenance.maintenanceroip)
    elif device_kind == 'UPS':
        ups_detail = _try(lambda: maintenance.maintenanceups)
    elif device_kind in ('UFLS', 'UFR ISLAND', 'OFGS', 'CDSAS', 'FREQUENCY RELAY'):
        freq_relay_detail = _try(lambda: maintenance.maintenancefrequencyrelay)
    elif device_kind in ('MASTER TRIP', 'RELE DEFENSE SCHEME', 'DEFENSE SCHEME'):
        master_trip_detail = _try(lambda: maintenance.maintenancemastertrip)
    elif device_kind in ('DFR', 'PMU'):
        dfr_detail = _try(lambda: maintenance.maintenancedfr)

    ms_detail = None
    if device_kind in JENIS_MASTER_STATION:
        ms_detail = _try(lambda: maintenance.maintenancemasterstation)

    # Corrective detail
    corrective_detail = None
    if maintenance.maintenance_type == 'Corrective':
        corrective_detail = _try(lambda: maintenance.corrective_detail)

    # SFP JSON
    sfp_ports = []
    if router_detail and router_detail.sfp_port_data:
        try: sfp_ports = json.loads(router_detail.sfp_port_data)
        except Exception: pass

    # ── Susun dict data ────────────────────────────────────────────
    def _g(obj, attr, default=None):
        val = getattr(obj, attr, default)
        return val if val not in (None, '') else default

    def _disp(obj, attr):
        """Label pilihan (get_<attr>_display) — bukan nilai mentahnya."""
        if obj is None:
            return ''
        getter = getattr(obj, f'get_{attr}_display', None)
        val = getter() if callable(getter) else getattr(obj, attr, '')
        return val or ''

    # Signature dari asisten manager
    sigs = {}
    if maintenance.signed_by:
        try:
            sig_path = maintenance.signed_by.profile.signature.path
            if sig_path:
                sigs['asisten_manager'] = sig_path
        except Exception:
            pass
    # Signature pelaksana (technician pertama yang punya signature)
    for tech in maintenance.technicians.all():
        try:
            sp = tech.profile.signature.path
            if sp:
                sigs['operator'] = sp
                break
        except Exception:
            pass

    # Nama pelaksana: prioritaskan pelaksana_names (input manual), fallback ke User M2M
    if maintenance.pelaksana_names:
        techs_str = ', '.join(n for n in maintenance.pelaksana_names if n)
    else:
        techs_str = ', '.join(
            t.get_full_name() or t.username for t in maintenance.technicians.all()
        ) or '-'

    data = {
        'print_date':  dj_timezone.localtime(dj_timezone.now()).strftime('%d %B %Y  %H:%M'),
        'print_by':    request.user.get_full_name() or request.user.username,
        'device_kind': device_kind,
        'signatures':  sigs,

        'info': {
            'device_name':      device.nama,
            'device_type':      str(device.jenis) if device.jenis else '-',
            'lokasi':           _g(device, 'lokasi', '-'),
            'ip_address':       _g(device, 'ip_address', '-'),
            'serial_number':    _g(device, 'serial_number', '-'),
            'merk':            _g(device, 'merk', '-'),
            'type':             _g(device, 'type', '-'),
            'date':             dj_timezone.localtime(maintenance.date).strftime('%d %B %Y  %H:%M'),
            'maintenance_type': maintenance.maintenance_type,
            'technician':       techs_str,
            'status':           maintenance.status,
            'description':      maintenance.description or '',
            'catatan_am':       maintenance.catatan_am or '',
            'signed_by':        maintenance.signed_by.profile.get_display_name() if maintenance.signed_by and hasattr(maintenance.signed_by, 'profile') else (maintenance.signed_by.get_full_name() or maintenance.signed_by.username if maintenance.signed_by else ''),
        },

        'fisik': {
            'kondisi_fisik': _g(router_detail, 'kondisi_fisik', ''),
            'led_link':      _g(router_detail, 'led_link', ''),
            'kondisi_kabel': _g(router_detail, 'kondisi_kabel', ''),
        } if router_detail else {},
        'pengukuran': {
            'tegangan_input': _g(router_detail, 'tegangan_input'),
            'suhu_perangkat': _g(router_detail, 'suhu_perangkat'),
            'cpu_load':       _g(router_detail, 'cpu_load'),
            'memory_usage':   _g(router_detail, 'memory_usage'),

        } if router_detail else {},
        'port': {
            'jumlah_port_aktif': _g(router_detail, 'jumlah_port_aktif'),
            'jumlah_port_total': _g(router_detail, 'jumlah_port_total'),
            'status_routing':    _g(router_detail, 'status_routing', ''),
            'detail_port':       _g(router_detail, 'detail_port', ''),
        } if router_detail else {},
        'sfp_ports':        sfp_ports,
        'catatan_tambahan': (_g(router_detail, 'catatan_tambahan', '') if router_detail else ''),

        'plc': {
            'akses_plc':         _g(plc_detail, 'akses_plc', ''),
            'remote_akses_plc':  _g(plc_detail, 'remote_akses_plc', ''),
            'time_sync':         _g(plc_detail, 'time_sync', ''),
            'wave_trap':         _g(plc_detail, 'wave_trap', ''),
            'imu':               _g(plc_detail, 'imu', ''),
            'kabel_coaxial':     _g(plc_detail, 'kabel_coaxial', ''),
            'transmission_line': _g(plc_detail, 'transmission_line'),
            'rx_pilot_level':    _g(plc_detail, 'rx_pilot_level'),
            'freq_tx':           _g(plc_detail, 'freq_tx'),
            'bandwidth_tx':      _g(plc_detail, 'bandwidth_tx'),
            'freq_rx':           _g(plc_detail, 'freq_rx'),
            'bandwidth_rx':      _g(plc_detail, 'bandwidth_rx'),
            'modul_terpasang':   _g(plc_detail, 'modul_terpasang', []),
        } if plc_detail else {},

        'radio': {
            'suhu_ruangan':     _g(radio_detail, 'suhu_ruangan'),
            'kebersihan':       _g(radio_detail, 'kebersihan', ''),
            'lampu_penerangan': _g(radio_detail, 'lampu_penerangan', ''),
            'ada_radio':        _g(radio_detail, 'ada_radio', ''),
            'ada_battery':      _g(radio_detail, 'ada_battery', ''),
            'merk_battery':     _g(radio_detail, 'merk_battery', ''),
            'ada_power_supply': _g(radio_detail, 'ada_power_supply', ''),
            'merk_power_supply':_g(radio_detail, 'merk_power_supply', ''),
            'jenis_antena':     _g(radio_detail, 'jenis_antena', ''),
            'swr':              _g(radio_detail, 'swr', ''),
            'power_tx':         _g(radio_detail, 'power_tx'),
            'tegangan_battery': _g(radio_detail, 'tegangan_battery'),
            'tegangan_psu':     _g(radio_detail, 'tegangan_psu'),
            'frekuensi_tx':     _g(radio_detail, 'frekuensi_tx'),
            'frekuensi_rx':     _g(radio_detail, 'frekuensi_rx'),
            'catatan':          _g(radio_detail, 'catatan', ''),
        } if radio_detail else {},

        'repeater': {
            'suhu_ruangan':     _g(repeater_detail, 'suhu_ruangan'),
            'kebersihan':       _g(repeater_detail, 'kebersihan', ''),
            'lampu_penerangan': _g(repeater_detail, 'lampu_penerangan', ''),
            'ada_radio_tx':     _g(repeater_detail, 'ada_radio_tx', ''),
            'ada_radio_rx':     _g(repeater_detail, 'ada_radio_rx', ''),
            'ada_battery':      _g(repeater_detail, 'ada_battery', ''),
            'merk_battery':     _g(repeater_detail, 'merk_battery', ''),
            'ada_power_supply': _g(repeater_detail, 'ada_power_supply', ''),
            'merk_power_supply':_g(repeater_detail, 'merk_power_supply', ''),
            'jenis_antena':     _g(repeater_detail, 'jenis_antena', ''),
            'merk_radio_tx':    _g(repeater_detail, 'merk_radio_tx', ''),
            'tipe_radio_tx':    _g(repeater_detail, 'tipe_radio_tx', ''),
            'swr_tx':           _g(repeater_detail, 'swr_tx', ''),
            'power_tx':         _g(repeater_detail, 'power_tx'),
            'frekuensi_tx':     _g(repeater_detail, 'frekuensi_tx'),
            'merk_radio_rx':    _g(repeater_detail, 'merk_radio_rx', ''),
            'tipe_radio_rx':    _g(repeater_detail, 'tipe_radio_rx', ''),
            'swr_rx':           _g(repeater_detail, 'swr_rx', ''),
            'frekuensi_rx':     _g(repeater_detail, 'frekuensi_rx'),
            'tegangan_battery': _g(repeater_detail, 'tegangan_battery'),
            'tegangan_psu':     _g(repeater_detail, 'tegangan_psu'),
            'catatan':          _g(repeater_detail, 'catatan', ''),
        } if repeater_detail else {},

        'voip': {
            'ip_address':        _g(voip_detail, 'ip_address', ''),
            'extension_number':  _g(voip_detail, 'extension_number', ''),
            'sip_server_1':      _g(voip_detail, 'sip_server_1', ''),
            'sip_server_2':      _g(voip_detail, 'sip_server_2', ''),
            'suhu_ruangan':      _g(voip_detail, 'suhu_ruangan'),
            'kondisi_fisik':     _g(voip_detail, 'kondisi_fisik', ''),
            'ntp_server':        _g(voip_detail, 'ntp_server', ''),
            'webconfig':         _g(voip_detail, 'webconfig', ''),
            'ps_merk':           _g(voip_detail, 'ps_merk', ''),
            'ps_tegangan_input': _g(voip_detail, 'ps_tegangan_input'),
            'ps_status':             _g(voip_detail, 'ps_status', ''),
            'pengujian_perangkat':   _g(voip_detail, 'pengujian_perangkat', ''),
            'catatan':               _g(voip_detail, 'catatan', ''),
        } if voip_detail else {},

        'mux': {
            'brand':         _g(mux_detail, 'brand', ''),
            'firmware':      _g(mux_detail, 'firmware', ''),
            'sync_source_1': _g(mux_detail, 'sync_source_1', ''),
            'sync_source_2': _g(mux_detail, 'sync_source_2', ''),
            'suhu_ruangan':  _g(mux_detail, 'suhu_ruangan'),
            'kebersihan':    _g(mux_detail, 'kebersihan', ''),
            'hs1_merk':      _g(mux_detail, 'hs1_merk', ''),
            'hs1_tx_bias':   _g(mux_detail, 'hs1_tx_bias'),
            'hs1_jarak':     _g(mux_detail, 'hs1_jarak'),
            'hs1_tx':        _g(mux_detail, 'hs1_tx'),
            'hs1_lambda':    _g(mux_detail, 'hs1_lambda'),
            'hs1_suhu':      _g(mux_detail, 'hs1_suhu'),
            'hs1_rx':        _g(mux_detail, 'hs1_rx'),
            'hs1_bandwidth': _g(mux_detail, 'hs1_bandwidth', ''),
            'hs2_merk':      _g(mux_detail, 'hs2_merk', ''),
            'hs2_tx_bias':   _g(mux_detail, 'hs2_tx_bias'),
            'hs2_jarak':     _g(mux_detail, 'hs2_jarak'),
            'hs2_tx':        _g(mux_detail, 'hs2_tx'),
            'hs2_lambda':    _g(mux_detail, 'hs2_lambda'),
            'hs2_suhu':      _g(mux_detail, 'hs2_suhu'),
            'hs2_rx':        _g(mux_detail, 'hs2_rx'),
            'hs2_bandwidth': _g(mux_detail, 'hs2_bandwidth', ''),
            'psu1_status':   _g(mux_detail, 'psu1_status', ''),
            'psu1_temp1':    _g(mux_detail, 'psu1_temp1'),
            'psu1_temp2':    _g(mux_detail, 'psu1_temp2'),
            'psu1_temp3':    _g(mux_detail, 'psu1_temp3'),
            'psu2_status':   _g(mux_detail, 'psu2_status', ''),
            'psu2_temp1':    _g(mux_detail, 'psu2_temp1'),
            'psu2_temp2':    _g(mux_detail, 'psu2_temp2'),
            'psu2_temp3':    _g(mux_detail, 'psu2_temp3'),
            'fan_status':    _g(mux_detail, 'fan_status', ''),
            'catatan':       _g(mux_detail, 'catatan', ''),
            **{f'slot_{l.lower()}_modul': _g(mux_detail, f'slot_{l.lower()}_modul', '')
               for l in 'ABCDEFGH'},
            **{f'slot_{l.lower()}_isian': _g(mux_detail, f'slot_{l.lower()}_isian', '')
               for l in 'ABCDEFGH'},
        } if mux_detail else {},

        'rectifier': {
            'suhu_ruangan':        _g(rect_detail, 'suhu_ruangan'),
            'exhaust_fan':         _g(rect_detail, 'exhaust_fan', ''),
            'kebersihan':          _g(rect_detail, 'kebersihan', ''),
            'lampu_penerangan':    _g(rect_detail, 'lampu_penerangan', ''),
            'rect1_merk':          _g(rect_detail, 'rect1_merk', ''),
            'rect1_tipe':          _g(rect_detail, 'rect1_tipe', ''),
            'rect1_kondisi':       _g(rect_detail, 'rect1_kondisi', ''),
            'rect1_kapasitas':     _g(rect_detail, 'rect1_kapasitas', ''),
            'rect1_v_rectifier':   _g(rect_detail, 'rect1_v_rectifier'),
            'rect1_v_battery':     _g(rect_detail, 'rect1_v_battery'),
            'rect1_teg_pos_ground':_g(rect_detail, 'rect1_teg_pos_ground'),
            'rect1_teg_neg_ground':_g(rect_detail, 'rect1_teg_neg_ground'),
            'rect1_v_dropper':     _g(rect_detail, 'rect1_v_dropper'),
            'rect1_v_load':        _g(rect_detail, 'rect1_v_load'),
            'rect1_a_rectifier':   _g(rect_detail, 'rect1_a_rectifier'),
            'rect1_a_battery':     _g(rect_detail, 'rect1_a_battery'),
            'rect1_a_load':        _g(rect_detail, 'rect1_a_load'),
            'bat1_merk':           _g(rect_detail, 'bat1_merk', ''),
            'bat1_tipe':           _g(rect_detail, 'bat1_tipe', ''),
            'bat1_kondisi':        _g(rect_detail, 'bat1_kondisi', ''),
            'bat1_kapasitas':      _g(rect_detail, 'bat1_kapasitas', ''),
            'bat1_jumlah':         _g(rect_detail, 'bat1_jumlah'),
            'bat1_kondisi_kabel':  _g(rect_detail, 'bat1_kondisi_kabel', ''),
            'bat1_kondisi_mur_baut':_g(rect_detail,'bat1_kondisi_mur_baut',''),
            'bat1_kondisi_sel_rak': _g(rect_detail,'bat1_kondisi_sel_rak', ''),
            'bat1_air_battery':    _g(rect_detail, 'bat1_air_battery'),
            'bat1_v_total':        _g(rect_detail, 'bat1_v_total'),
            'bat1_v_load':         _g(rect_detail, 'bat1_v_load'),
            'bat1_cells':          _g(rect_detail, 'bat1_cells', []),
            'catatan':             _g(rect_detail, 'catatan', ''),
        } if rect_detail else {},

        'tp': {
            'suhu_ruangan':       _g(tp_detail, 'suhu_ruangan'),
            'kebersihan_perangkat': _g(tp_detail, 'kebersihan_perangkat', ''),
            'kebersihan_panel':   _g(tp_detail, 'kebersihan_panel', ''),
            'lampu':              _g(tp_detail, 'lampu', ''),
            'link':               _g(tp_detail, 'link', ''),
            'tipe_tp':            _g(tp_detail, 'tipe_tp', ''),
            'versi_program':      _g(tp_detail, 'versi_program', ''),
            'address_tp':         _g(tp_detail, 'address_tp', ''),
            'port_comm':          _g(tp_detail, 'port_comm', ''),
            'akses_tp':           _g(tp_detail, 'akses_tp', ''),
            'remote_akses_tp':    _g(tp_detail, 'remote_akses_tp', ''),
            'jumlah_skema':       _g(tp_detail, 'jumlah_skema'),
            'skema_1_command':       _g(tp_detail, 'skema_1_command', ''),
            'skema_1_send_teg':      _g(tp_detail, 'skema_1_send_teg', ''),
            'skema_1_send_pol':      _g(tp_detail, 'skema_1_send_pol', ''),
            'skema_1_receive_teg':   _g(tp_detail, 'skema_1_receive_teg', ''),
            'skema_1_receive_pol':   _g(tp_detail, 'skema_1_receive_pol', ''),
            'skema_1_send_minus':    _g(tp_detail, 'skema_1_send_minus'),
            'skema_1_send_plus':     _g(tp_detail, 'skema_1_send_plus'),
            'skema_1_receive_minus': _g(tp_detail, 'skema_1_receive_minus'),
            'skema_1_receive_plus':  _g(tp_detail, 'skema_1_receive_plus'),
            'skema_2_command':       _g(tp_detail, 'skema_2_command', ''),
            'skema_2_send_teg':      _g(tp_detail, 'skema_2_send_teg', ''),
            'skema_2_send_pol':      _g(tp_detail, 'skema_2_send_pol', ''),
            'skema_2_receive_teg':   _g(tp_detail, 'skema_2_receive_teg', ''),
            'skema_2_receive_pol':   _g(tp_detail, 'skema_2_receive_pol', ''),
            'skema_2_send_minus':    _g(tp_detail, 'skema_2_send_minus'),
            'skema_2_send_plus':     _g(tp_detail, 'skema_2_send_plus'),
            'skema_2_receive_minus': _g(tp_detail, 'skema_2_receive_minus'),
            'skema_2_receive_plus':  _g(tp_detail, 'skema_2_receive_plus'),
            'skema_3_command':       _g(tp_detail, 'skema_3_command', ''),
            'skema_3_send_teg':      _g(tp_detail, 'skema_3_send_teg', ''),
            'skema_3_send_pol':      _g(tp_detail, 'skema_3_send_pol', ''),
            'skema_3_receive_teg':   _g(tp_detail, 'skema_3_receive_teg', ''),
            'skema_3_receive_pol':   _g(tp_detail, 'skema_3_receive_pol', ''),
            'skema_3_send_minus':    _g(tp_detail, 'skema_3_send_minus'),
            'skema_3_send_plus':     _g(tp_detail, 'skema_3_send_plus'),
            'skema_3_receive_minus': _g(tp_detail, 'skema_3_receive_minus'),
            'skema_3_receive_plus':  _g(tp_detail, 'skema_3_receive_plus'),
            'skema_4_command':       _g(tp_detail, 'skema_4_command', ''),
            'skema_4_send_teg':      _g(tp_detail, 'skema_4_send_teg', ''),
            'skema_4_send_pol':      _g(tp_detail, 'skema_4_send_pol', ''),
            'skema_4_receive_teg':   _g(tp_detail, 'skema_4_receive_teg', ''),
            'skema_4_receive_pol':   _g(tp_detail, 'skema_4_receive_pol', ''),
            'skema_4_send_minus':    _g(tp_detail, 'skema_4_send_minus'),
            'skema_4_send_plus':     _g(tp_detail, 'skema_4_send_plus'),
            'skema_4_receive_minus': _g(tp_detail, 'skema_4_receive_minus'),
            'skema_4_receive_plus':  _g(tp_detail, 'skema_4_receive_plus'),
            'skema_1_send_result':    _g(tp_detail, 'skema_1_send_result', ''),
            'skema_1_receive_result': _g(tp_detail, 'skema_1_receive_result', ''),
            'skema_2_send_result':    _g(tp_detail, 'skema_2_send_result', ''),
            'skema_2_receive_result': _g(tp_detail, 'skema_2_receive_result', ''),
            'skema_3_send_result':    _g(tp_detail, 'skema_3_send_result', ''),
            'skema_3_receive_result': _g(tp_detail, 'skema_3_receive_result', ''),
            'skema_4_send_result':    _g(tp_detail, 'skema_4_send_result', ''),
            'skema_4_receive_result': _g(tp_detail, 'skema_4_receive_result', ''),
            'time_sync':          _g(tp_detail, 'time_sync', ''),
            'loop_test':          _g(tp_detail, 'loop_test'),
            'catatan':            _g(tp_detail, 'catatan', ''),
        } if tp_detail else {},

        'genset': {
            'air_accu':           _g(genset_detail, 'air_accu'),
            'tegangan_batere':    _g(genset_detail, 'tegangan_batere'),
            'arus_pengisian':     _g(genset_detail, 'arus_pengisian'),
            'tegangan_charger':   _g(genset_detail, 'tegangan_charger'),
            'arus_beban_charger': _g(genset_detail, 'arus_beban_charger'),
            'radiator':           _g(genset_detail, 'radiator'),
            'kapasitas_tangki':   _g(genset_detail, 'kapasitas_tangki'),
            'tangki_bbm_sebelum': _g(genset_detail, 'tangki_bbm_sebelum'),
            'tangki_bbm_sesudah': _g(genset_detail, 'tangki_bbm_sesudah'),
            'bbm_terpakai':       genset_detail.bbm_terpakai if genset_detail else None,
            'persen_bbm_sesudah': genset_detail.persen_bbm_sesudah if genset_detail else None,
            'mcb':                _g(genset_detail, 'mcb', ''),
            'pelumas':            _g(genset_detail, 'pelumas', ''),
            'waktu_transisi':     _g(genset_detail, 'waktu_transisi'),
            'pln_f_r':  _g(genset_detail,'pln_f_r'),  'pln_f_s':  _g(genset_detail,'pln_f_s'),  'pln_f_t':  _g(genset_detail,'pln_f_t'),
            'pln_v_rn': _g(genset_detail,'pln_v_rn'), 'pln_v_sn': _g(genset_detail,'pln_v_sn'), 'pln_v_tn': _g(genset_detail,'pln_v_tn'),
            'pln_v_rs': _g(genset_detail,'pln_v_rs'), 'pln_v_st': _g(genset_detail,'pln_v_st'), 'pln_v_tr': _g(genset_detail,'pln_v_tr'),
            'pln_i_r':  _g(genset_detail,'pln_i_r'),  'pln_i_s':  _g(genset_detail,'pln_i_s'),  'pln_i_t':  _g(genset_detail,'pln_i_t'),
            'gen_f_r':  _g(genset_detail,'gen_f_r'),  'gen_f_s':  _g(genset_detail,'gen_f_s'),  'gen_f_t':  _g(genset_detail,'gen_f_t'),
            'gen_v_rn': _g(genset_detail,'gen_v_rn'), 'gen_v_sn': _g(genset_detail,'gen_v_sn'), 'gen_v_tn': _g(genset_detail,'gen_v_tn'),
            'gen_v_rs': _g(genset_detail,'gen_v_rs'), 'gen_v_st': _g(genset_detail,'gen_v_st'), 'gen_v_tr': _g(genset_detail,'gen_v_tr'),
            'gen_i_r':  _g(genset_detail,'gen_i_r'),  'gen_i_s':  _g(genset_detail,'gen_i_s'),  'gen_i_t':  _g(genset_detail,'gen_i_t'),
            'oil_pressure':       _g(genset_detail, 'oil_pressure'),
            'engine_temperature': _g(genset_detail, 'engine_temperature'),
            'batere_condition':   _g(genset_detail, 'batere_condition'),
            'rpm':                _g(genset_detail, 'rpm'),
            'counter_sebelum':    _g(genset_detail, 'counter_sebelum'),
            'counter_sesudah':    _g(genset_detail, 'counter_sesudah'),
            'selisih_counter':    genset_detail.selisih_counter if genset_detail else None,
            'waktu_start':        str(genset_detail.waktu_start) if genset_detail and genset_detail.waktu_start else '-',
            'waktu_stop':         str(genset_detail.waktu_stop)  if genset_detail and genset_detail.waktu_stop  else '-',
            'durasi_menit':       genset_detail.durasi_menit if genset_detail else None,
            'catatan':            _g(genset_detail, 'catatan', ''),
        } if genset_detail else {},

        'rtu': {
            'cp2016_jumlah': _g(rtu_detail, 'cp2016_jumlah'),
            'cp2016_data':   _g(rtu_detail, 'cp2016_data', {}),
            'cp2019_jumlah': _g(rtu_detail, 'cp2019_jumlah'),
            'cp2019_data':   _g(rtu_detail, 'cp2019_data', {}),
            'di2112_jumlah': _g(rtu_detail, 'di2112_jumlah'),
            'di2112_data':   _g(rtu_detail, 'di2112_data', {}),
            'do2210_jumlah': _g(rtu_detail, 'do2210_jumlah'),
            'do2210_data':   _g(rtu_detail, 'do2210_data', {}),
            'ai2300_data':   _g(rtu_detail, 'ai2300_data', {}),
            'ied_data':      _g(rtu_detail, 'ied_data', {}),
            'ps48_teg_beban':   _g(rtu_detail, 'ps48_teg_beban'),
            'ps48_arus_beban':  _g(rtu_detail, 'ps48_arus_beban'),
            'ps48_teg_supply':  _g(rtu_detail, 'ps48_teg_supply'),
            'ps48_arus_supply': _g(rtu_detail, 'ps48_arus_supply'),
            'ps110_teg_beban':  _g(rtu_detail, 'ps110_teg_beban'),
            'ps110_arus_beban': _g(rtu_detail, 'ps110_arus_beban'),
            'ps110_teg_supply': _g(rtu_detail, 'ps110_teg_supply'),
            'ps110_arus_supply':_g(rtu_detail, 'ps110_arus_supply'),
        } if rtu_detail else {},

        'sas': {
            'spek_merk':       _g(sas_detail, 'spek_merk', ''),
            'spek_type':       _g(sas_detail, 'spek_type', ''),
            'spek_cpu':        _g(sas_detail, 'spek_cpu', ''),
            'spek_ram':        _g(sas_detail, 'spek_ram', ''),
            'spek_gpu':        _g(sas_detail, 'spek_gpu', ''),
            'spek_storage':    _g(sas_detail, 'spek_storage', ''),
            'spek_firmware':   _g(sas_detail, 'spek_firmware', ''),
            'spek_config_ver': _g(sas_detail, 'spek_config_ver', ''),
            'spek_ip':         _g(sas_detail, 'spek_ip', ''),
            'modul_io':        _g(sas_detail, 'modul_io', ''),
            'kondisi_server':  _g(sas_detail, 'kondisi_server', ''),
            'kondisi_panel':   _g(sas_detail, 'kondisi_panel', ''),
            'temp_ruangan':    _g(sas_detail, 'temp_ruangan'),
            'temp_peralatan':  _g(sas_detail, 'temp_peralatan'),
            'exhaust_fan':     _g(sas_detail, 'exhaust_fan', ''),
            'peri_eth_switch': _g(sas_detail, 'peri_eth_switch', ''),
            'peri_gps':        _g(sas_detail, 'peri_gps', ''),
            'peri_eth_serial': _g(sas_detail, 'peri_eth_serial', ''),
            'peri_router':     _g(sas_detail, 'peri_router', ''),
            'jumlah_bay':      _g(sas_detail, 'jumlah_bay'),
            'peri_keterangan': _g(sas_detail, 'peri_keterangan', ''),
            'perf_cpu':        _g(sas_detail, 'perf_cpu', ''),
            'perf_ram':        _g(sas_detail, 'perf_ram', ''),
            'perf_storage':    _g(sas_detail, 'perf_storage', ''),
            'indikasi_alarm':  _g(sas_detail, 'indikasi_alarm', ''),
            'komm_master':     _g(sas_detail, 'komm_master', ''),
            'komm_ied':        _g(sas_detail, 'komm_ied', ''),
            'time_sync':       _g(sas_detail, 'time_sync', ''),
            'inv_kondisi':     _g(sas_detail, 'inv_kondisi', ''),
            'inv_teg_input':   _g(sas_detail, 'inv_teg_input'),
            'inv_arus_input':  _g(sas_detail, 'inv_arus_input'),
            'inv_teg_output':  _g(sas_detail, 'inv_teg_output'),
            'inv_arus_output': _g(sas_detail, 'inv_arus_output'),
            'ps_teg_input':    _g(sas_detail, 'ps_teg_input'),
            'ps_arus_input':   _g(sas_detail, 'ps_arus_input'),
            'ps_teg_output':   _g(sas_detail, 'ps_teg_output'),
            'ps_arus_output':  _g(sas_detail, 'ps_arus_output'),
        } if sas_detail else {},

        'bcu': {
            'spek_cpu':          _g(bcu_detail, 'spek_cpu', ''),
            'spek_firmware':     _g(bcu_detail, 'spek_firmware', ''),
            'spek_config_ver':   _g(bcu_detail, 'spek_config_ver', ''),
            'spek_ip':           _g(bcu_detail, 'spek_ip', ''),
            'suhu_ruangan':      _g(bcu_detail, 'suhu_ruangan'),
            'suhu_panel':        _g(bcu_detail, 'suhu_panel'),
            'kondisi_cpu':       _g(bcu_detail, 'kondisi_cpu', ''),
            'indikasi_alarm':    _g(bcu_detail, 'indikasi_alarm', ''),
            'komunikasi_master': _g(bcu_detail, 'komunikasi_master', ''),
            'tampilan_lcd':      _g(bcu_detail, 'tampilan_lcd', ''),
            'komunikasi_server': _g(bcu_detail, 'komunikasi_server', ''),
            'time_sync':         _g(bcu_detail, 'time_sync', ''),
            'keterangan':        _g(bcu_detail, 'keterangan', ''),
            'ps_jenis':          _g(bcu_detail, 'ps_jenis', ''),
            'ps_teg_input':      _g(bcu_detail, 'ps_teg_input'),
        } if bcu_detail else {},

        'ms': {
            'spek_merk':         _g(ms_detail, 'spek_merk', ''),
            'spek_type':         _g(ms_detail, 'spek_type', ''),
            'spek_os':           _g(ms_detail, 'spek_os', ''),
            'spek_firmware':     _g(ms_detail, 'spek_firmware', ''),
            'spek_config_ver':   _g(ms_detail, 'spek_config_ver', ''),
            'spek_ip':           _g(ms_detail, 'spek_ip', ''),
            'kondisi_server':    _g(ms_detail, 'kondisi_server', ''),
            'kondisi_panel':     _g(ms_detail, 'kondisi_panel', ''),
            'temp_ruangan':      _g(ms_detail, 'temp_ruangan'),
            'temp_peralatan':    _g(ms_detail, 'temp_peralatan'),
            'kondisi_sebelum':   _g(ms_detail, 'kondisi_sebelum', ''),
            'kondisi_sesudah':   _g(ms_detail, 'kondisi_sesudah', ''),
            'power_supply':      _g(ms_detail, 'power_supply', ''),
            'power_supply_jml':  _g(ms_detail, 'power_supply_jml'),
            'fan_processor':     _g(ms_detail, 'fan_processor', ''),
            'fan_processor_jml': _g(ms_detail, 'fan_processor_jml'),
            'cpu_merk':          _g(ms_detail, 'cpu_merk', ''),
            'ram_merk':          _g(ms_detail, 'ram_merk', ''),
            'ram_kapasitas':     _g(ms_detail, 'ram_kapasitas', ''),
            'storage_merk':      _g(ms_detail, 'storage_merk', ''),
            'storage_kapasitas': _g(ms_detail, 'storage_kapasitas', ''),
            'vga_merk':          _g(ms_detail, 'vga_merk', ''),
            'vga_kondisi':       _g(ms_detail, 'vga_kondisi', ''),
            'indikasi_alarm':    _g(ms_detail, 'indikasi_alarm', ''),
            'time_sync':         _g(ms_detail, 'time_sync', ''),
            'copper_jumlah':     _g(ms_detail, 'copper_jumlah'),
            'copper_kondisi':    _g(ms_detail, 'copper_kondisi', ''),
            'fo_jumlah':         _g(ms_detail, 'fo_jumlah'),
            'fo_kondisi':        _g(ms_detail, 'fo_kondisi', ''),
            'komm_1':            _g(ms_detail, 'komm_1', ''),
            'komm_2':            _g(ms_detail, 'komm_2', ''),
        } if ms_detail else {},

        'roip': {
            'kondisi_fisik':    _g(roip_detail, 'kondisi_fisik', ''),
            'ntp_server':       _g(roip_detail, 'ntp_server', ''),
            'power_supply':     _g(roip_detail, 'power_supply', ''),
            'memory_usage':     _g(roip_detail, 'memory_usage'),
            'tx_volume_offset':        _g(roip_detail, 'tx_volume_offset'),
            'rx_volume_offset':        _g(roip_detail, 'rx_volume_offset'),
            'bridge_conn_source':      _g(roip_detail, 'bridge_conn_source', ''),
            'bridge_conn_destination': _g(roip_detail, 'bridge_conn_destination', ''),
            'dest_port_number':        _g(roip_detail, 'dest_port_number', ''),
            'source_port_number':      _g(roip_detail, 'source_port_number', ''),
            'ptt_attack_time':         _g(roip_detail, 'ptt_attack_time'),
            'ptt_release_time':  _g(roip_detail, 'ptt_release_time'),
            'ptt_voice_delay':   _g(roip_detail, 'ptt_voice_delay'),
            'ptt_vox_threshold': _g(roip_detail, 'ptt_vox_threshold'),
            'rx_attack_time':   _g(roip_detail, 'rx_attack_time'),
            'rx_release_time':  _g(roip_detail, 'rx_release_time'),
            'rx_voice_delay':   _g(roip_detail, 'rx_voice_delay'),
            'rx_vox_threshold': _g(roip_detail, 'rx_vox_threshold'),
            'test_radio_master': _g(roip_detail, 'test_radio_master', ''),
            'test_ping_master':  _g(roip_detail, 'test_ping_master'),
            'catatan':           _g(roip_detail, 'catatan', ''),
        } if roip_detail else {},

        'freq_relay': {
            'healthy':   _g(freq_relay_detail, 'healthy', ''),
            'frek_oor':  _g(freq_relay_detail, 'frek_oor', ''),
            'alarm':     _g(freq_relay_detail, 'alarm', ''),
            'fungsi':    _g(freq_relay_detail, 'fungsi', ''),
            'target_proteksi': _g(freq_relay_detail, 'target_proteksi', ''),
            'rasio_vt':        _g(freq_relay_detail, 'rasio_vt', ''),
            'rasio_vt_sek':    _g(freq_relay_detail, 'rasio_vt_sek', ''),
            'vblock':          _g(freq_relay_detail, 'vblock', ''),
            'v_an': _g(freq_relay_detail, 'v_an', ''), 'v_bn': _g(freq_relay_detail, 'v_bn', ''),
            'v_cn': _g(freq_relay_detail, 'v_cn', ''), 'v_ab': _g(freq_relay_detail, 'v_ab', ''),
            'v_bc': _g(freq_relay_detail, 'v_bc', ''), 'v_ac': _g(freq_relay_detail, 'v_ac', ''),
            'frekuensi': _g(freq_relay_detail, 'frekuensi', ''),
            'target_v_an': _g(freq_relay_detail, 'target_v_an', ''),
            'target_v_bn': _g(freq_relay_detail, 'target_v_bn', ''),
            'target_v_cn': _g(freq_relay_detail, 'target_v_cn', ''),
            'target_v_ab': _g(freq_relay_detail, 'target_v_ab', ''),
            'target_v_bc': _g(freq_relay_detail, 'target_v_bc', ''),
            'target_v_ac': _g(freq_relay_detail, 'target_v_ac', ''),
            'target_frekuensi': _g(freq_relay_detail, 'target_frekuensi', ''),
            **{f'f{n}_hz':      _g(freq_relay_detail, f'f{n}_hz') for n in range(1, 8)},
            **{f'f{n}_s':       _g(freq_relay_detail, f'f{n}_s') for n in range(1, 8)},
            **{f'f{n}_rl':      _g(freq_relay_detail, f'f{n}_rl', '') for n in range(1, 8)},
            **{f'f{n}_pos_vdc': _g(freq_relay_detail, f'f{n}_pos_vdc', '') for n in range(1, 8)},
            **{f'f{n}_pos_pin': _g(freq_relay_detail, f'f{n}_pos_pin', '') for n in range(1, 8)},
            **{f'f{n}_neg_vdc': _g(freq_relay_detail, f'f{n}_neg_vdc', '') for n in range(1, 8)},
            **{f'f{n}_neg_pin': _g(freq_relay_detail, f'f{n}_neg_pin', '') for n in range(1, 8)},
            **{f'aux{n}_rl':  _g(freq_relay_detail, f'aux{n}_rl', '') for n in range(1, 8)},
            **{f'aux{n}_tf':  _g(freq_relay_detail, f'aux{n}_tf', '') for n in range(1, 8)},
            **{f'aux{n}_led': _g(freq_relay_detail, f'aux{n}_led', '') for n in range(1, 8)},
            'supply_dc': _g(freq_relay_detail, 'supply_dc', ''),
            'selektor':  _g(freq_relay_detail, 'selektor', ''),
            'catatan':   _g(freq_relay_detail, 'catatan', ''),
        } if freq_relay_detail else {},

        'ups': {
            'ups_merk':          _g(ups_detail, 'ups_merk', ''),
            'ups_model':         _g(ups_detail, 'ups_model', ''),
            'ups_kapasitas':     _g(ups_detail, 'ups_kapasitas', ''),
            'ups_kondisi':       _g(ups_detail, 'ups_kondisi', ''),
            'v_input_r':         _g(ups_detail, 'v_input_r'),
            'v_input_s':         _g(ups_detail, 'v_input_s'),
            'v_input_t':         _g(ups_detail, 'v_input_t'),
            'f_input':           _g(ups_detail, 'f_input'),
            'v_output_r':        _g(ups_detail, 'v_output_r'),
            'v_output_s':        _g(ups_detail, 'v_output_s'),
            'v_output_t':        _g(ups_detail, 'v_output_t'),
            'f_output':          _g(ups_detail, 'f_output'),
            'a_load':            _g(ups_detail, 'a_load'),
            'percent_load':      _g(ups_detail, 'percent_load'),
            'bat_merk':          _g(ups_detail, 'bat_merk', ''),
            'bat_tipe':          _g(ups_detail, 'bat_tipe', ''),
            'bat_kapasitas':     _g(ups_detail, 'bat_kapasitas', ''),
            'bat_jumlah_cell':   _g(ups_detail, 'bat_jumlah_cell'),
            'bat_kondisi':       _g(ups_detail, 'bat_kondisi', ''),
            'bat_kondisi_kabel': _g(ups_detail, 'bat_kondisi_kabel', ''),
            'bat_v_total':       _g(ups_detail, 'bat_v_total'),
            'bat_cells':         _g(ups_detail, 'bat_cells', []),
            'catatan':           _g(ups_detail, 'catatan', ''),
        } if ups_detail else {},

        # Master Trip / Rele Defense Scheme — nilai pilihan dikirim sebagai
        # LABEL (get_..._display) karena template PDF mencocokkannya dengan
        # 'Normal'/'Abnormal', sama seperti template UFLS.
        'master_trip': {
            'healthy':  _disp(master_trip_detail, 'healthy'),
            'trip_led': _disp(master_trip_detail, 'trip_led'),
            'alarm':    _disp(master_trip_detail, 'alarm'),
            'merek':    _g(master_trip_detail, 'merek', ''),
            'no_seri':  _g(master_trip_detail, 'no_seri', ''),
            'target':   _g(master_trip_detail, 'target', ''),
            'fungsi':   _g(master_trip_detail, 'fungsi', ''),
            'rasio_ct': _g(master_trip_detail, 'rasio_ct', ''),
            'i_a': _g(master_trip_detail, 'i_a', ''),
            'i_b': _g(master_trip_detail, 'i_b', ''),
            'i_c': _g(master_trip_detail, 'i_c', ''),
            'v_a': _g(master_trip_detail, 'v_a', ''),
            'v_b': _g(master_trip_detail, 'v_b', ''),
            'v_c': _g(master_trip_detail, 'v_c', ''),
            'frekuensi': _g(master_trip_detail, 'frekuensi', ''),
            'setting_i':   _g(master_trip_detail, 'setting_i', ''),
            'waktu_i':     _g(master_trip_detail, 'waktu_i', ''),
            'setting_ii':  _g(master_trip_detail, 'setting_ii', ''),
            'waktu_ii':    _g(master_trip_detail, 'waktu_ii', ''),
            'under_power': _g(master_trip_detail, 'under_power', ''),
            'waktu_under': _g(master_trip_detail, 'waktu_under', ''),
            'over_power':  _g(master_trip_detail, 'over_power', ''),
            'waktu_over':  _g(master_trip_detail, 'waktu_over', ''),
            **{f'{pfx}{n}_{suf}': _g(master_trip_detail, f'{pfx}{n}_{suf}', '')
               for pfx in ('p', 'n') for n in range(1, 7)
               for suf in ('rl', 'vdc', 'pin', 'tahap_vdc', 'tahap_pin')},
            **{f'aux{n}_{suf}': _g(master_trip_detail, f'aux{n}_{suf}', '')
               for n in range(1, 7) for suf in ('rl', 'tf', 'led')},
            **{f'dev{n}_nama': _g(master_trip_detail, f'dev{n}_nama', '') for n in range(1, 7)},
            **{f'dev{n}_gi':   _g(master_trip_detail, f'dev{n}_gi', '') for n in range(1, 7)},
            **{f'dev{n}_ready': _disp(master_trip_detail, f'dev{n}_ready') for n in range(1, 7)},
            **{f'dev{n}_comm':  _disp(master_trip_detail, f'dev{n}_comm') for n in range(1, 7)},
            'supply_dc': _g(master_trip_detail, 'supply_dc', ''),
            'selektor':  _g(master_trip_detail, 'selektor', ''),
            'catatan':   _g(master_trip_detail, 'catatan', ''),
        } if master_trip_detail else {},

        # DFR / PMU — sama seperti master_trip, nilai pilihan dikirim sebagai
        # label karena template menampilkannya apa adanya.
        'dfr': {
            **{f: _g(dfr_detail, f, '') for f in (
                'bay_feeder_1', 'bay_feeder_2', 'rasio_ct_1', 'rasio_ct_2',
                'rasio_pt_1', 'rasio_pt_2', 'suhu_ruangan', 'kelembaban',
                'type_dfr', 'merk_dfr', 'sn_dfr',
                'front_port_ip', 'rear_port_ip',
                'ping_server_1', 'ping_server_2', 'ping_dfr_1', 'ping_dfr_2',
                'v_input_power', 'v_backup', 'kapasitas_memory', 'pmu_id',
                'catatan_khusus',
            )},
            **{f: _disp(dfr_detail, f) for f in (
                'kartu_kontrol', 'outdoor_panel', 'indoor_panel', 'tergrounding',
                'kondisi_gps', 'kondisi_lcd', 'waktu_dfr',
                'dfr_aktif', 'fisik_alarm', 'fungsi_rekaman', 'visual_5r',
                'fo_tx', 'fo_rx', 'conv_tx', 'conv_rx', 'lan_tx', 'lan_rx',
                'ping_server_status', 'ping_dfr_status',
                'software_config', 'rekaman_gangguan',
            )},
            **{f'bay{b}_{src}_{bes}_{fase}': _g(dfr_detail, f'bay{b}_{src}_{bes}_{fase}', '')
               for b in (1, 2) for src in ('dfr', 'ied')
               for bes in ('v', 'i') for fase in ('r', 's', 't', 'n')},
            **{f'bay{b}_{src}_hz': _g(dfr_detail, f'bay{b}_{src}_hz', '')
               for b in (1, 2) for src in ('dfr', 'ied')},
        } if dfr_detail else {},
    }

    # ── Corrective detail dict ─────────────────────────────────────
    data['maintenance_type'] = maintenance.maintenance_type
    if corrective_detail:
        data['corrective'] = {
            'jenis_kerusakan':         corrective_detail.get_jenis_kerusakan_display() if corrective_detail.jenis_kerusakan else '-',
            'deskripsi_masalah':       _g(corrective_detail, 'deskripsi_masalah', '-'),
            'tindakan':                _g(corrective_detail, 'tindakan', '-'),
            'komponen_diganti':        corrective_detail.komponen_diganti,
            'nama_komponen':           _g(corrective_detail, 'nama_komponen', ''),
            'komponen_terkait':        str(corrective_detail.komponen_terkait) if corrective_detail.komponen_terkait else '',
            'kondisi_sebelum':         _g(corrective_detail, 'kondisi_sebelum', ''),
            'kondisi_sesudah':         _g(corrective_detail, 'kondisi_sesudah', ''),
            'durasi_display':          corrective_detail.durasi_display,
            'status_perbaikan':        corrective_detail.get_status_perbaikan_display(),
            'gangguan_nomor':          corrective_detail.gangguan.nomor_gangguan if corrective_detail.gangguan else '',
            'gangguan_summary':        corrective_detail.gangguan.executive_summary if corrective_detail.gangguan else '',
            'foto_sebelum_path':       corrective_detail.foto_sebelum.path if corrective_detail.foto_sebelum else '',
            'foto_sesudah_path':       corrective_detail.foto_sesudah.path if corrective_detail.foto_sesudah else '',
        }

    # ── Generate & stream ──────────────────────────────────────────
    buffer = BytesIO()
    try:
        build_pdf(data, buffer)
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)
    buffer.seek(0)

    clean_date = dj_timezone.localtime(maintenance.date).strftime('%d-%m-%Y_%H.%M')
    filename = f"LAPORAN_PEMELIHARAAN_{device.nama}_{clean_date}.pdf".replace(' ', '_')
    response = HttpResponse(buffer, content_type='application/pdf')
    is_preview = request.GET.get('preview') == '1'
    disposition = 'inline' if is_preview else 'attachment'
    response['Content-Disposition'] = f'{disposition}; filename="{filename}"'
    return response


# ─────────────────────────────────────────────────────────────────────
# TANDA TANGAN (Asisten Manager)
# ─────────────────────────────────────────────────────────────────────
@login_required
def maintenance_sign(request, pk):
    """Asisten Manager menandatangani laporan pemeliharaan."""
    from django.utils import timezone
    maintenance = get_object_or_404(Maintenance, pk=pk)

    # Hanya asisten manager boleh sign
    try:
        is_am = request.user.profile.is_asisten_manager
    except Exception:
        is_am = False

    if not is_am:
        from django.contrib import messages
        messages.error(request, 'Hanya Asisten Manager yang dapat menandatangani laporan.')
        return redirect('maintenance_view', pk=pk)

    if request.method == 'POST':
        from django.contrib import messages
        # Syarat yang sama dengan maintenance_bulk_sign, diperiksa langsung di
        # UPDATE-nya: laporan Open belum final, dan TTD yang sudah ada tidak
        # boleh tertimpa AM lain yang membuka halaman yang sama.
        ditandatangani = (
            Maintenance.objects
            .filter(pk=pk, status='Done', signed_by__isnull=True)
            .update(signed_by=request.user, signed_at=timezone.now(),
                    catatan_am=request.POST.get('catatan_am', '').strip())
        )
        if not ditandatangani:
            messages.error(
                request,
                'Laporan tidak bisa ditandatangani: sudah ditandatangani, atau '
                'pemeliharaannya belum ditandai selesai.')
            return redirect('maintenance_view', pk=pk)
        messages.success(request, 'Laporan berhasil ditandatangani.')
        _audit(request, 'sign', 'maintenance', 'Maintenance',
               maintenance.pk,
               f'{maintenance.device.nama} — {maintenance.date}',
               f'TTD AM: {request.user.get_full_name() or request.user.username}')

    return redirect('maintenance_view', pk=pk)


@login_required
@require_POST
def maintenance_bulk_sign(request):
    """Asisten Manager menandatangani sekaligus pemeliharaan yang dicentang di
    halaman Approval.

    Aturannya sama dengan `maintenance_sign` (hanya role AM), ditambah syarat
    yang ditentukan ulang DI SERVER saat disimpan: status Done dan belum TTD.
    Daftar di layar bisa basi — AM lain mungkin sudah menandatanganinya, atau
    pemeliharaannya dibuka kembali — jadi id dari browser hanya dipakai untuk
    memilih, bukan sebagai bukti bahwa barisnya masih boleh ditandatangani.
    Yang tidak lagi memenuhi syarat dilewati dan jumlahnya dilaporkan.

    Catatan AM tidak diisi di sini; bisa ditambahkan per laporan dari halaman
    detail setelah TTD.
    """
    from django.contrib import messages
    from django.db import transaction
    from fasop.hashids_helper import decode

    kembali = reverse('maintenance_approval') + '?tab=pending'

    try:
        is_am = request.user.profile.is_asisten_manager
    except Exception:
        is_am = False
    if not is_am:
        messages.error(request, 'Hanya Asisten Manager yang dapat menandatangani laporan.')
        return redirect(kembali)

    pks = {pk for pk in (decode(h) for h in request.POST.getlist('ids')) if pk}
    if not pks:
        messages.error(request, 'Pilih minimal satu pemeliharaan yang akan ditandatangani.')
        return redirect(kembali)

    sekarang = dj_timezone.now()
    nama_am  = request.user.get_full_name() or request.user.username
    with transaction.atomic():
        # Dikunci dulu supaya dua AM yang menekan bersamaan tidak saling
        # menimpa TTD — yang kedua melihat barisnya sudah ditandatangani.
        targets = list(
            Maintenance.objects.select_for_update(of=('self',))
            .filter(pk__in=pks, status='Done', signed_by__isnull=True)
            .select_related('device')
        )
        for m in targets:
            m.signed_by = request.user
            m.signed_at = sekarang
            m.save(update_fields=['signed_by', 'signed_at'])

    # Di luar transaksi: log_action menelan error-nya sendiri, tapi di
    # PostgreSQL query yang gagal di dalam atomic() tetap membatalkan seluruh
    # transaksi — TTD-nya ikut hilang hanya karena pencatatan audit gagal.
    for m in targets:
        _audit(request, 'sign', 'maintenance', 'Maintenance',
               m.pk,
               f'{m.device.nama} — {m.date}',
               f'TTD AM (massal): {nama_am}')

    if targets:
        messages.success(request, f'{len(targets)} laporan pemeliharaan berhasil ditandatangani.')
    dilewati = len(pks) - len(targets)
    if dilewati:
        messages.warning(
            request,
            f'{dilewati} laporan dilewati karena sudah ditandatangani atau '
            f'statusnya bukan Done lagi.')
    return redirect(kembali)


@login_required
def maintenance_catatan_am_edit(request, pk):
    """Asisten Manager mengedit / menambah catatan setelah TTD."""
    maintenance = get_object_or_404(Maintenance, pk=pk)

    try:
        is_am = request.user.profile.is_asisten_manager
    except Exception:
        is_am = False

    if not is_am:
        from django.contrib import messages
        messages.error(request, 'Hanya Asisten Manager yang dapat mengubah catatan.')
        return redirect('maintenance_view', pk=pk)

    if request.method == 'POST':
        maintenance.catatan_am = request.POST.get('catatan_am', '').strip()
        maintenance.save(update_fields=['catatan_am'])
        from django.contrib import messages
        messages.success(request, 'Catatan berhasil diperbarui.')
        _audit(request, 'update', 'maintenance', 'Catatan AM',
               maintenance.pk,
               f'{maintenance.device.nama} — {maintenance.date}',
               'Edit catatan AM setelah TTD')

    return redirect('maintenance_view', pk=pk)


# ─────────────────────────────────────────────────────────────────────
# PROFILE — upload tanda tangan
# ─────────────────────────────────────────────────────────────────────
@login_required
def profile_view(request):
    from devices.models import UserProfile, UserLoginLog
    from django.contrib import messages
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    if request.method == 'POST':
        if 'signature' in request.FILES:
            profile.signature = request.FILES['signature']
            profile.save()
            messages.success(request, 'Tanda tangan berhasil disimpan.')
        elif 'save_display_name' in request.POST:
            nama_lengkap = request.POST.get('display_name', '').strip()
            profile.display_name = nama_lengkap
            profile.save(update_fields=['display_name'])
            # Sync ke User.first_name / last_name agar get_full_name() ikut terupdate
            parts = nama_lengkap.split(' ', 1)
            request.user.first_name = parts[0]
            request.user.last_name  = parts[1] if len(parts) > 1 else ''
            request.user.save(update_fields=['first_name', 'last_name'])
            messages.success(request, f'Nama lengkap berhasil disimpan sebagai "{nama_lengkap}".')
        return redirect('profile_view')

    ctx = {'profile': profile}

    # ── Data eksklusif superuser ──────────────────────────────────
    if request.user.is_superuser:
        from collections import Counter
        from django.contrib.auth.models import User as AuthUser
        from django.contrib.sessions.models import Session
        from django.utils import timezone

        # Pengguna yang sedang aktif — hitung jumlah session valid per user,
        # karena role operator/opsis/up2d boleh login di beberapa perangkat
        # sekaligus (tidak single-session), jadi tidak cukup ditandai on/off.
        now = timezone.now()
        valid_sessions = Session.objects.filter(expire_date__gt=now)
        session_counts = Counter()
        for s in valid_sessions:
            data = s.get_decoded()
            uid  = data.get('_auth_user_id')
            if uid:
                session_counts[int(uid)] += 1

        active_profiles = (
            UserProfile.objects
            .filter(user_id__in=session_counts.keys())
            .select_related('user')
            .order_by('user__username')
        )
        for ap in active_profiles:
            ap.session_count = session_counts.get(ap.user_id, 1)

        # Log login/logout terbaru (100 record)
        login_logs = (
            UserLoginLog.objects
            .select_related('user')
            .order_by('-timestamp')[:100]
        )

        ctx['active_profiles'] = active_profiles
        ctx['login_logs']      = login_logs

    return render(request, 'maintenance/profile.html', ctx)


# ─────────────────────────────────────────────────────────────
# APPROVAL VIEW
# ─────────────────────────────────────────────────────────────

@login_required
def maintenance_approval(request):
    from django.contrib import messages as dj_messages
    from devices.permissions import can_lihat_semua
    try:
        is_am = request.user.profile.is_asisten_manager
    except Exception:
        is_am = False

    # Management boleh MELIHAT daftar approval; tombol TTD (bisa_ttd_massal,
    # dan Sign di halaman detail) tetap khusus AM.
    if not (is_am or can_lihat_semua(request.user)):
        dj_messages.error(request, 'Anda tidak memiliki akses ke halaman Approval.')
        return redirect('maintenance_list')

    # Hanya dua tab; nilai lain jatuh ke "pending" — template menggambar tab
    # "Sudah Disetujui" untuk apa pun selain 'pending', jadi tab karangan akan
    # tampil tanpa paginasi.
    tab = 'approved' if request.GET.get('tab') == 'approved' else 'pending'

    # ── Filter terkunci per peralatan (jenis) & lokasi ─────────
    # Reset semua filter
    if 'reset_filter' in request.GET:
        request.session.pop('approval_jenis_id', None)
        request.session.pop('approval_lokasi', None)
        params = request.GET.copy()
        params.pop('reset_filter', None)
        qs = params.urlencode()
        return redirect(f"{request.path}?{qs}" if qs else request.path)

    # Simpan filter jenis ke session
    if 'jenis_id' in request.GET:
        val = request.GET.get('jenis_id', '').strip()
        if val:
            request.session['approval_jenis_id'] = val
        else:
            request.session.pop('approval_jenis_id', None)

    # Simpan filter lokasi ke session
    if 'lokasi' in request.GET:
        val = request.GET.get('lokasi', '').strip()
        if val:
            request.session['approval_lokasi'] = val
        else:
            request.session.pop('approval_lokasi', None)

    selected_jenis_id = request.session.get('approval_jenis_id', '')
    selected_lokasi   = request.session.get('approval_lokasi', '')

    jenis_list = DeviceType.objects.all().order_by('name')

    lokasi_list = (
        Device.objects
        .filter(is_deleted=False)
        .exclude(lokasi__isnull=True)
        .exclude(lokasi='')
        .annotate(lokasi_clean=Trim('lokasi'))
        .values_list('lokasi_clean', flat=True)
        .distinct().order_by('lokasi_clean')
    )

    pending_qs = (
        Maintenance.objects
        .filter(status='Done', signed_by__isnull=True)
        .select_related('device', 'device__jenis')
        .order_by('-date')
    )

    approved_qs = (
        Maintenance.objects
        .filter(signed_by__isnull=False)
        .select_related('device', 'device__jenis', 'signed_by')
        .order_by('-signed_at')
    )

    # Jenis yang tersimpan diperiksa DULU: nilai bukan angka di session akan
    # membuat filter jenis_id melempar ValueError di setiap kunjungan, bukan
    # sekali saja (alasan yang sama dengan kunci filter Semua Pemeliharaan).
    selected_jenis_obj = None
    if selected_jenis_id:
        if str(selected_jenis_id).isdigit():
            selected_jenis_obj = DeviceType.objects.filter(pk=selected_jenis_id).first()
        if not selected_jenis_obj:
            request.session.pop('approval_jenis_id', None)
            selected_jenis_id = ''

    if selected_jenis_id:
        pending_qs  = pending_qs.filter(device__jenis_id=selected_jenis_id)
        approved_qs = approved_qs.filter(device__jenis_id=selected_jenis_id)

    if selected_lokasi:
        pending_qs  = pending_qs.filter(device__lokasi__iexact=selected_lokasi)
        approved_qs = approved_qs.filter(device__lokasi__iexact=selected_lokasi)

    # Format tabel mengikuti Semua Pemeliharaan, termasuk paginasinya — KECUALI
    # tab "Menunggu Approval": di sana "pilih semua" TTD massal harus benar-
    # benar mencakup semua laporan yang menunggu, bukan hanya 50 di halaman
    # yang sedang dibuka. Daftar tunggu memang dikosongkan rutin oleh AM;
    # yang terus bertambah adalah riwayat "Sudah Disetujui".
    jumlah_pending  = pending_qs.count()
    jumlah_approved = approved_qs.count()
    page_obj = None
    if tab == 'approved':
        paginator = Paginator(approved_qs, BARIS_PER_HALAMAN)
        page_obj  = paginator.get_page(request.GET.get('page'))
        approved_qs = page_obj.object_list

    # Gambar TTD diambil dari profil penandatangan saat PDF dibuat; tanpa itu
    # PDF hanya memuat nama. Ditampilkan sebagai peringatan, tidak memblokir —
    # sama seperti TTD satu per satu.
    try:
        punya_gambar_ttd = bool(request.user.profile.signature)
    except Exception:
        punya_gambar_ttd = False

    return render(request, 'maintenance/approval.html', {
        'bisa_ttd_massal':    is_am,
        'punya_gambar_ttd':   punya_gambar_ttd,
        'pending_list':       pending_qs,
        'approved_list':      approved_qs,
        'jumlah_pending':     jumlah_pending,
        'jumlah_approved':    jumlah_approved,
        'page_obj':           page_obj,
        # Filter jenis/lokasi tinggal di session, jadi tautan halaman cukup
        # membawa tab-nya (_paginasi.html menambahkan &page=).
        'querystring':        urlencode({'tab': tab}),
        'tab':                tab,
        'jenis_list':         jenis_list,
        'lokasi_list':        lokasi_list,
        'selected_jenis_id':  selected_jenis_id,
        'selected_jenis_obj': selected_jenis_obj,
        'selected_lokasi':    selected_lokasi,
    })


# ─────────────────────────────────────────────────────────────
# COVERAGE VIEW
# ─────────────────────────────────────────────────────────────

@login_required
def maintenance_coverage(request):
    from django.utils import timezone as tz

    year = request.GET.get('tahun', '')
    try:
        year = int(year)
    except (ValueError, TypeError):
        year = tz.now().year

    selected_lokasi = request.GET.get('lokasi', '')

    from jadwal.models import JADWAL_EXCLUDED_JENIS
    from devices.status_operasi import masuk_har
    devices_qs = (
        masuk_har(Device.objects)
        .filter(is_deleted=False, lokasi__isnull=False, host__isnull=True)
        .exclude(lokasi='')
        .exclude(lokasi__iexact='none')
        .exclude(jenis__name__in=JADWAL_EXCLUDED_JENIS)
        .select_related('jenis')
        .order_by('lokasi', 'nama')
    )

    # IDs of devices that have maintenance this year
    maintained_ids = set(
        Maintenance.objects
        .filter(device__in=devices_qs, date__year=year)
        .values_list('device_id', flat=True)
        .distinct()
    )

    # Last maintenance date per device
    from django.db.models import Max
    last_maint_qs = (
        Maintenance.objects
        .filter(device__in=devices_qs, date__year=year)
        .values('device_id')
        .annotate(last_date=Max('date'))
    )
    last_maint_map = {row['device_id']: row['last_date'] for row in last_maint_qs}

    # Last maintenance ID per device (for detail link)
    last_id_map = {}
    for m in (Maintenance.objects
              .filter(device__in=devices_qs, date__year=year)
              .order_by('device_id', '-date')
              .values('device_id', 'id')):
        if m['device_id'] not in last_id_map:
            last_id_map[m['device_id']] = m['id']

    if selected_lokasi:
        # Drill-down: detail per lokasi
        lokasi_devices = devices_qs.filter(lokasi__iexact=selected_lokasi)
        device_rows = []
        for d in lokasi_devices:
            device_rows.append({
                'device':           d,
                'has_maintenance':  d.id in maintained_ids,
                'last_date':        last_maint_map.get(d.id),
                'last_maint_id':    last_id_map.get(d.id),
            })
        return render(request, 'maintenance/coverage.html', {
            'device_rows':      device_rows,
            'selected_lokasi':  selected_lokasi,
            'year':             year,
            'detail_view':      True,
        })

    # Summary per lokasi
    lokasi_map = {}
    for d in devices_qs:
        lok = d.lokasi.strip()
        if lok not in lokasi_map:
            lokasi_map[lok] = {'lokasi': lok, 'total': 0, 'sudah': 0, 'devices': []}
        lokasi_map[lok]['total'] += 1
        has_maint = d.id in maintained_ids
        if has_maint:
            lokasi_map[lok]['sudah'] += 1
        lokasi_map[lok]['devices'].append({
            'device':        d,
            'has_maintenance': has_maint,
            'last_date':     last_maint_map.get(d.id),
        })

    lokasi_list = []
    for v in sorted(lokasi_map.values(), key=lambda x: x['lokasi']):
        v['belum'] = v['total'] - v['sudah']
        v['persen'] = int(v['sudah'] / v['total'] * 100) if v['total'] else 0
        lokasi_list.append(v)

    return render(request, 'maintenance/coverage.html', {
        'lokasi_list':     lokasi_list,
        'year':            year,
        'detail_view':     False,
        'selected_lokasi': '',
    })


# ─────────────────────────────────────────────────────────────
# CORRECTIVE MAINTENANCE VIEWS
# ─────────────────────────────────────────────────────────────

@login_required
@require_can_edit
def corrective_add(request, device_id=None, gangguan_id=None):
    """
    Form corrective maintenance ringkas.
    Bisa diakses dari:
      - Menu maintenance umum (GET /maintenance/corrective/add/)
      - Device detail (GET /maintenance/corrective/device/<id>/)
      - Gangguan detail (GET /maintenance/corrective/gangguan/<id>/)
    """
    from maintenance.models import MaintenanceCorrective
    from devices.models import Device
    from gangguan.models import Gangguan

    # Pre-fill device & gangguan jika dari context tertentu
    device_init   = Device.objects.filter(pk=device_id, is_deleted=False).first() if device_id else None
    gangguan_init = Gangguan.objects.filter(pk=gangguan_id).first() if gangguan_id else None
    # Kalau dari gangguan, device dari gangguan.peralatan
    if gangguan_init and not device_init and gangguan_init.peralatan:
        device_init = gangguan_init.peralatan

    pelaksana_error = ''
    if request.method == 'POST':
        # ── Ambil data form ──
        device_pk         = request.POST.get('device_id')
        tanggal           = request.POST.get('tanggal', '')
        # Pelaksana dari tag-input JS (JSON array) — wajib diisi
        pelaksana_list    = bersihkan_pelaksana(
            request.POST.get('pelaksana_names_input') or request.POST.get('pelaksana_names', ''))
        if not pelaksana_list:
            pelaksana_error = PESAN_PELAKSANA_WAJIB
        jenis_kerusakan   = request.POST.get('jenis_kerusakan', '')
        deskripsi_masalah = request.POST.get('deskripsi_masalah', '').strip()
        tindakan          = request.POST.get('tindakan', '').strip()
        komponen_diganti  = request.POST.get('komponen_diganti') == 'on'
        nama_komponen     = request.POST.get('nama_komponen', '').strip()
        komponen_terkait_pk = request.POST.get('komponen_terkait', '') or None
        kondisi_sebelum   = request.POST.get('kondisi_sebelum', '').strip()
        kondisi_sesudah   = request.POST.get('kondisi_sesudah', '').strip()
        durasi_jam        = request.POST.get('durasi_jam', '') or None
        durasi_menit      = request.POST.get('durasi_menit', '') or None
        status_perbaikan  = request.POST.get('status_perbaikan', 'selesai')
        gangguan_pk       = request.POST.get('gangguan_id', '') or None
        update_gangguan   = request.POST.get('update_gangguan', '')
        status_gangguan   = request.POST.get('status_gangguan', '')
        foto_sebelum      = request.FILES.get('foto_sebelum')
        foto_sesudah      = request.FILES.get('foto_sesudah')

        device = Device.objects.filter(pk=device_pk, is_deleted=False).first()
        if not device:
            device = device_init

        # Resolve komponen_terkait dari DeviceComponent
        from devices.models_komponen import DeviceComponent
        komponen_terkait_obj = None
        if komponen_terkait_pk:
            komponen_terkait_obj = DeviceComponent.objects.filter(pk=komponen_terkait_pk).first()

        if device and tanggal and deskripsi_masalah and tindakan and pelaksana_list:
            from datetime import datetime
            # Buat Maintenance record
            m_status = 'Done' if status_perbaikan == 'selesai' else 'Open'
            maint = Maintenance.objects.create(
                device           = device,
                maintenance_type = 'Corrective',
                date             = tanggal,
                description      = deskripsi_masalah,
                status           = m_status,
                pelaksana_names  = pelaksana_list,
            )

            # Buat detail corrective
            gangguan_obj = Gangguan.objects.filter(pk=gangguan_pk).first() if gangguan_pk else gangguan_init
            corr = MaintenanceCorrective(
                maintenance       = maint,
                gangguan          = gangguan_obj,
                jenis_kerusakan   = jenis_kerusakan,
                deskripsi_masalah = deskripsi_masalah,
                tindakan          = tindakan,
                komponen_diganti  = komponen_diganti,
                nama_komponen     = nama_komponen,
                komponen_terkait  = komponen_terkait_obj,
                kondisi_sebelum   = kondisi_sebelum,
                kondisi_sesudah   = kondisi_sesudah,
                durasi_jam        = int(durasi_jam) if durasi_jam else None,
                durasi_menit      = int(durasi_menit) if durasi_menit else None,
                status_perbaikan  = status_perbaikan,
            )
            if foto_sebelum: corr.foto_sebelum = foto_sebelum
            if foto_sesudah: corr.foto_sesudah = foto_sesudah
            corr.save()

            # Auto DeviceEvent kalau ada komponen diganti
            if komponen_diganti and nama_komponen:
                from devices.models import DeviceEvent
                from datetime import date as _date
                DeviceEvent.objects.create(
                    device         = device,
                    tipe           = 'penggantian',
                    tanggal        = tanggal[:10] if tanggal else _date.today(),
                    komponen       = nama_komponen,
                    nilai_lama     = kondisi_sebelum,
                    nilai_baru     = kondisi_sesudah,
                    catatan        = f'Dari corrective maintenance — {deskripsi_masalah[:100]}',
                    dilakukan_oleh = request.user,
                    gangguan       = gangguan_obj,
                )

                # Auto-update status DeviceComponent jika komponen_terkait dipilih
                if komponen_terkait_obj:
                    from django.utils import timezone as _tz
                    komponen_terkait_obj.status = 'diganti'
                    komponen_terkait_obj.tanggal_ganti = _tz.localdate()
                    komponen_terkait_obj.save(update_fields=['status', 'tanggal_ganti', 'updated_at'])

            # Update status gangguan jika diminta
            if gangguan_obj and update_gangguan and status_gangguan:
                gangguan_obj.status = status_gangguan
                if status_gangguan in ('resolved', 'closed') and not gangguan_obj.tanggal_resolved:
                    from django.utils import timezone
                    gangguan_obj.tanggal_resolved = timezone.now()
                gangguan_obj.save()

            # Notif ke AM — corrective selesai
            if status_perbaikan == 'selesai':
                try:
                    from notifikasi.views import notif_ke_am
                    g_info = f' (Tiket {gangguan_obj.nomor_gangguan})' if gangguan_obj else ''
                    notif_ke_am(
                        tipe   = 'corrective_selesai',
                        judul  = f'Corrective selesai — {device.nama}',
                        pesan  = (
                            f'Tindakan perbaikan pada {device.nama} ({device.lokasi})'
                            f'{g_info} telah selesai. Tindakan: {tindakan[:100]}'
                        ),
                        level  = 'success',
                        url    = reverse('maintenance_view', kwargs={'pk': maint.pk}),
                        device = device,
                    )
                except Exception:
                    pass

            # Terbitkan BA bila operator menjawab Ya di popup saat simpan
            if request.POST.get('terbitkan_ba') == '1':
                _ba_terbit_lalu_ingatkan(request, maint, corr)

            # Redirect sesuai konteks
            if gangguan_obj and update_gangguan:
                return redirect('gangguan_detail', pk=gangguan_obj.pk)
            if gangguan_id:
                return redirect('gangguan_detail', pk=gangguan_id)
            if device_id:
                return redirect('device_view', pk=device_id)
            return redirect('maintenance_list')

    # Daftar gangguan aktif untuk dropdown
    from gangguan.models import Gangguan
    gangguan_aktif = Gangguan.objects.filter(
        status__in=['open', 'in_progress']
    ).order_by('-tanggal_gangguan')

    devices = Device.objects.filter(is_deleted=False).select_related('jenis').order_by('lokasi', 'nama')

    from datetime import date as _date
    return render(request, 'maintenance/corrective_form.html', {
        'device_init':    device_init,
        'gangguan_init':  gangguan_init,
        'gangguan_aktif': gangguan_aktif,
        'devices':        devices,
        'today_date':     _date.today().strftime('%Y-%m-%dT%H:%M'),
        'from_gangguan':  gangguan_id is not None,
        'from_device':    device_id is not None,
        'ba_terkait':     None,   # perbaikannya belum ada, jadi BA-nya pasti belum
        'pelaksana_error': pelaksana_error,
    })


# ─────────────────────────────────────────────────────────────────────
# DASHBOARD CATU DAYA — Discharge prediction + Inspection history
# ─────────────────────────────────────────────────────────────────────
@login_required
def catu_daya_dashboard(request):
    # Perhitungan discharge/status tinggal di maintenance/catu_daya.py — ekspor
    # Excel memakai fungsi yang sama, jadi layar dan berkas tidak bisa berbeda.
    THRESHOLD = catu_daya.THRESHOLD_VDC
    _linreg = catu_daya.linreg   # dipakai juga bagian UPS di bawah

    def _fv(v):
        """Float value or None."""
        return round(float(v), 3) if v is not None else None

    devices = list(catu_daya.perangkat_catu_daya())
    har_per_perangkat = catu_daya.rekaman_har(devices)

    devices_data = []
    for dev in devices:
        all_records = har_per_perangkat.get(dev.id)
        if not all_records:
            continue

        latest = all_records[-1]

        # ── Discharge curve + prediksi dari HAR terbaru ─────────────
        analisa = catu_daya.analisa_discharge(latest)
        slope = analisa['slope']

        # ── History semua HAR: V Batt, V Load, A Load, A Batt ──────
        history = []
        for rec in all_records:
            history.append({
                'date':        str(rec.maintenance.date),
                'v_battery':   _fv(rec.rect1_v_battery),
                'v_load':      _fv(rec.bat1_v_load),
                'a_load':      _fv(rec.rect1_a_load),
                'a_battery':   _fv(rec.rect1_a_battery),
                'v_rectifier': _fv(rec.rect1_v_rectifier),
                'v_total':     _fv(rec.bat1_v_total),
            })

        # ── Data inservice inspection terbaru ───────────────────────
        latest_insp = (
            InspectionCatuDaya.objects
            .filter(inspection__device=dev)
            .select_related('inspection')
            .order_by('-inspection__tanggal')
            .first()
        )
        insp_data = {}
        if latest_insp:
            insp_data = {
                'insp_tanggal':         str(catu_daya.tanggal_lokal(latest_insp.inspection.tanggal)),
                'insp_teg_baterai':     _fv(latest_insp.tegangan_baterai_dc),
                'insp_teg_load':        _fv(latest_insp.tegangan_load_dc),
                'insp_arus_load':       _fv(latest_insp.arus_load_dc),
                'insp_arus_baterai':    _fv(latest_insp.arus_baterai_dc),
                'insp_teg_input_ac':    _fv(latest_insp.tegangan_input_ac),
                'insp_arus_input_ac':   _fv(latest_insp.arus_input_ac),
                'insp_kondisi_rectifier': latest_insp.kondisi_rectifier or '',
                'insp_alarm_ground':    latest_insp.alarm_ground_fault or '',
                'insp_alarm_min_ac':    latest_insp.alarm_min_ac_fault or '',
                'insp_alarm_recti':     latest_insp.alarm_recti_fault or '',
                'insp_level_air':       latest_insp.level_air_bank or '',
                'insp_kondisi_keseluruhan': latest_insp.kondisi_keseluruhan or '',
                'insp_exhaust_fan':     latest_insp.exhaust_fan or '',
            }

        # ── Discharge curves dari HAR-HAR sebelumnya ────────────────
        discharge_history = []
        for rec in all_records[:-1]:   # semua kecuali latest, urut lama→baru
            h_actual = catu_daya.titik_discharge(rec)
            if any(p['t'] >= 0 for p in h_actual):
                discharge_history.append({
                    'date': str(rec.maintenance.date)[:10],
                    'actual': h_actual,
                })

        devices_data.append({
            'device_id':      dev.id,
            'device_name':    dev.nama,
            'lokasi':         dev.lokasi or '-',
            'tanggal':        str(latest.maintenance.date),
            'v_float_total':  catu_daya.v_float(latest),
            'v_total_field':  latest.bat1_v_total,
            # latest pemeliharaan metrics
            'v_battery':      latest.rect1_v_battery,
            'v_load':         latest.bat1_v_load,
            'a_load':         latest.rect1_a_load,
            'a_battery':      latest.rect1_a_battery,
            'v_rectifier':    latest.rect1_v_rectifier,
            # kartu "Hasil Pemeliharaan (HAR)" — bentuknya sama dengan kartu inspeksi
            'tanggal_har':      str(catu_daya.tanggal_lokal(latest.maintenance.date)),
            'har_rect_kondisi': latest.rect1_kondisi or '',
            'har_bat_kondisi':  latest.bat1_kondisi or '',
            'har_kabel':        latest.bat1_kondisi_kabel or '',
            'har_mur_baut':     latest.bat1_kondisi_mur_baut or '',
            'har_sel_rak':      latest.bat1_kondisi_sel_rak or '',
            'har_exhaust_fan':  latest.exhaust_fan or '',
            'har_kebersihan':   latest.kebersihan or '',
            'har_lampu':        latest.lampu_penerangan or '',
            'har_suhu':         _fv(latest.suhu_ruangan),
            # discharge
            'actual':         analisa['actual'],
            'prediction':     analisa['prediction'],
            'threshold_time': analisa['threshold_time'],
            'status':         analisa['status'],
            'slope':          round(slope, 4) if slope else None,
            'bat_merk':       latest.bat1_merk or '-',
            'bat_tipe':       latest.bat1_tipe or '-',
            'bat_kapasitas':  latest.bat1_kapasitas or '-',
            # historical series
            'history':           history,
            'discharge_history': discharge_history,
            # inservice inspection
            **insp_data,
        })

    # ── UPS Dashboard Data ────────────────────────────────────────────
    UPS_VAC_THRESHOLD = 170.0  # VAC minimum — threshold prediksi backup

    ups_devices = Device.objects.filter(
        is_deleted=False,
        jenis__isnull=False,
    ).filter(
        Q(jenis__name__icontains='ups')
    ).select_related('jenis').order_by('lokasi', 'nama')

    def _avg3(a, b, c):
        vs = [float(x) for x in (a, b, c) if x is not None]
        return round(sum(vs) / len(vs), 2) if vs else None

    ups_data = []
    for udev in ups_devices:
        u_recs = (
            MaintenanceUPS.objects
            .filter(maintenance__device=udev)
            .select_related('maintenance')
            .order_by('maintenance__date')
        )
        if not u_recs.exists():
            continue

        u_latest = u_recs.last()
        u_cells  = u_latest.bat_cells or []

        def _u_vd(field):
            row = next((c for c in u_cells if str(c.get('cell', '')) == 'vtotal'), None)
            if row:
                v = row.get(field)
                if v not in (None, '', 0):
                    try:
                        return round(float(v), 3)
                    except (TypeError, ValueError):
                        pass
            vals = [float(c[field]) for c in u_cells
                    if isinstance(c.get('cell'), int) and c.get(field) not in (None, '', 0)]
            return round(sum(vals), 3) if vals else None

        u_vfloat = _u_vd('v_float')
        u_actual = []
        if u_vfloat:
            u_actual.append({'t': -0.5, 'v': u_vfloat, 'label': 'V Float'})
        for _t, _f in [(0, 'vd_0'), (1, 'vd_1'), (2, 'vd_2'), (3, 'vd_3')]:
            _v = _u_vd(_f)
            if _v is not None:
                u_actual.append({'t': _t, 'v': _v})

        # Threshold DC ketika output AC ≈ 170 VAC (1.75 V/cell end-of-discharge)
        n_cell = u_latest.bat_jumlah_cell or 0
        bat_thr = round(n_cell * 1.75, 1) if n_cell else None

        u_prediction = []
        backup_time  = None
        u_bat_slope  = None
        u_dpts = [p for p in u_actual if p['t'] >= 0]
        if len(u_dpts) >= 2:
            xs_u = [p['t'] for p in u_dpts]
            ys_u = [p['v'] for p in u_dpts]
            sl_u, ic_u = _linreg(xs_u, ys_u)
            if sl_u is not None and sl_u < 0:
                u_bat_slope = sl_u
                for _t2 in [x / 2 for x in range(7, 25)]:
                    u_prediction.append({'t': _t2, 'v': round(sl_u * _t2 + ic_u, 3)})
                if bat_thr:
                    _t_thr = (bat_thr - ic_u) / sl_u
                    if _t_thr > 0:
                        backup_time = round(_t_thr, 2)

        # History per maintenance record
        u_history = []
        for u_rec in u_recs:
            u_history.append({
                'date':          str(u_rec.maintenance.date),
                'v_input':       _avg3(u_rec.v_input_r, u_rec.v_input_s, u_rec.v_input_t),
                'v_input_r':     _fv(u_rec.v_input_r),
                'v_input_s':     _fv(u_rec.v_input_s),
                'v_input_t':     _fv(u_rec.v_input_t),
                'v_output':      _avg3(u_rec.v_output_r, u_rec.v_output_s, u_rec.v_output_t),
                'v_output_r':    _fv(u_rec.v_output_r),
                'v_output_s':    _fv(u_rec.v_output_s),
                'v_output_t':    _fv(u_rec.v_output_t),
                'f_input':       _fv(u_rec.f_input),
                'f_output':      _fv(u_rec.f_output),
                'a_load':        _fv(u_rec.a_load),
                'percent_load':  _fv(u_rec.percent_load),
                'bat_v_total':   _fv(u_rec.bat_v_total),
            })

        # Prediksi kapan V Input PLN turun ke 170 VAC (tren historis)
        vin_pred = None
        vin_pts = [(h['date'], h['v_input']) for h in u_history if h['v_input'] is not None]
        if len(vin_pts) >= 2:
            from datetime import date as _ddate
            # date str bisa berupa datetime lengkap ('2026-07-16 01:54:00+00:00'),
            # ambil bagian tanggal saja agar fromisoformat tidak ValueError.
            _d0 = _ddate.fromisoformat(vin_pts[0][0][:10])
            _xs = [(_ddate.fromisoformat(d[:10]) - _d0).days for d, _ in vin_pts]
            _ys = [v for _, v in vin_pts]
            _sl, _ic = _linreg(_xs, _ys)
            if _sl is not None and _sl < 0 and _ic > UPS_VAC_THRESHOLD:
                _x_thr = (UPS_VAC_THRESHOLD - _ic) / _sl
                _days_rem = int(_x_thr - _xs[-1])
                if _days_rem > 0:
                    vin_pred = {
                        'days':      _days_rem,
                        'rate_mo':   round(_sl * 30, 2),
                    }

        v_in_lat  = _avg3(u_latest.v_input_r, u_latest.v_input_s, u_latest.v_input_t)
        v_out_lat = _avg3(u_latest.v_output_r, u_latest.v_output_s, u_latest.v_output_t)

        if (v_in_lat and v_in_lat < 180) or (v_out_lat and v_out_lat < 180):
            u_status = 'danger'
        elif (v_in_lat and v_in_lat < 200) or (backup_time and backup_time < 3):
            u_status = 'warning'
        else:
            u_status = 'ok'

        # Discharge history dari record sebelumnya
        u_disc_hist = []
        for u_rec in list(u_recs)[:-1]:
            h_cells  = u_rec.bat_cells or []
            h_vfloat = next((round(float(c['v_float']), 3)
                             for c in h_cells if str(c.get('cell', '')) == 'vtotal'
                             and c.get('v_float') not in (None, '', 0)), None)
            h_actual = []
            if h_vfloat:
                h_actual.append({'t': -0.5, 'v': h_vfloat})
            for _ht, _hf in [(0, 'vd_0'), (1, 'vd_1'), (2, 'vd_2'), (3, 'vd_3')]:
                _row = next((c for c in h_cells if str(c.get('cell', '')) == 'vtotal'), None)
                _hv  = _row.get(_hf) if _row else None
                if _hv not in (None, '', 0):
                    try:
                        h_actual.append({'t': _ht, 'v': round(float(_hv), 3)})
                    except (TypeError, ValueError):
                        pass
            if any(p['t'] >= 0 for p in h_actual):
                u_disc_hist.append({
                    'date':   str(u_rec.maintenance.date)[:10],
                    'actual': h_actual,
                })

        ups_data.append({
            'device_id':      udev.id,
            'device_name':    udev.nama,
            'lokasi':         udev.lokasi or '-',
            'tanggal':        str(u_latest.maintenance.date),
            'v_input':        v_in_lat,
            'v_output':       v_out_lat,
            'v_input_r':      _fv(u_latest.v_input_r),
            'v_input_s':      _fv(u_latest.v_input_s),
            'v_input_t':      _fv(u_latest.v_input_t),
            'v_output_r':     _fv(u_latest.v_output_r),
            'v_output_s':     _fv(u_latest.v_output_s),
            'v_output_t':     _fv(u_latest.v_output_t),
            'f_input':        _fv(u_latest.f_input),
            'f_output':       _fv(u_latest.f_output),
            'a_load':         _fv(u_latest.a_load),
            'percent_load':   _fv(u_latest.percent_load),
            'ups_merk':       u_latest.ups_merk or '-',
            'ups_model':      u_latest.ups_model or '-',
            'ups_kapasitas':  u_latest.ups_kapasitas or '-',
            'ups_kondisi':    u_latest.ups_kondisi or '',
            'bat_merk':       u_latest.bat_merk or '-',
            'bat_tipe':       u_latest.bat_tipe or '-',
            'bat_kapasitas':  u_latest.bat_kapasitas or '-',
            'bat_jumlah_cell': n_cell,
            'bat_v_total':    _fv(u_latest.bat_v_total),
            'bat_kondisi':    u_latest.bat_kondisi or '',
            'bat_threshold':  bat_thr,
            'actual':         u_actual,
            'prediction':     u_prediction,
            'backup_time':    backup_time,
            'bat_slope':      round(u_bat_slope, 4) if u_bat_slope else None,
            'history':        u_history,
            'discharge_history': u_disc_hist,
            'vin_pred':       vin_pred,
            'status':         u_status,
        })

    selected_id = request.GET.get('device')

    # ── Genset Dashboard Data ─────────────────────────────────────────
    from datetime import date as _date_type
    _today = _date_type.today()

    genset_devices = Device.objects.filter(
        is_deleted=False,
        jenis__isnull=False,
        jenis__name__iexact='GENSET',
    ).select_related('jenis').order_by('lokasi', 'nama')

    def _avg(*vals):
        vs = [float(v) for v in vals if v is not None]
        return round(sum(vs) / len(vs), 2) if vs else None

    genset_data = []
    for gdev in genset_devices:
        g_recs = (
            MaintenanceGenset.objects
            .filter(maintenance__device=gdev)
            .select_related('maintenance')
            .order_by('maintenance__date')
        )
        if not g_recs.exists():
            genset_data.append({
                'device_id': gdev.id, 'device_name': gdev.nama,
                'lokasi': gdev.lokasi or '-',
                'last_date': None, 'days_since': None,
                'weekly_status': 'no_data',
                'bbm_before': None, 'bbm_after': None,
                'rpm': None, 'engine_temp': None,
                'oil_pressure': None, 'bat_volt': None,
                'radiator': None, 'counter': None,
                'waktu_transisi': None,
                'pln_v_avg': None, 'gen_v_avg': None,
                'pln_f_avg': None, 'gen_f_avg': None,
                'history': [],
            })
            continue

        g_latest = g_recs.last()
        last_date = g_latest.maintenance.date.date() if hasattr(g_latest.maintenance.date, 'date') else g_latest.maintenance.date
        days_since = (_today - last_date).days
        weekly_status = 'ok' if days_since <= 7 else 'late'

        history = []
        for r in g_recs.order_by('-maintenance__date')[:12][::-1]:
            history.append({
                'date':        str(r.maintenance.date)[:10],
                'bbm_before':  _fv(r.tangki_bbm_sebelum),
                'bbm_after':   _fv(r.tangki_bbm_sesudah),
                'rpm':         _fv(r.rpm),
                'engine_temp': _fv(r.engine_temperature),
                'oil_pressure':_fv(r.oil_pressure),
                'bat_volt':    _fv(r.tegangan_batere),
                'bat_cond':    _fv(r.batere_condition),
                'counter':     _fv(r.counter_sesudah),
                'radiator':    _fv(r.radiator),
                'transisi':    _fv(r.waktu_transisi),
                'pln_v_avg':   _avg(r.pln_v_rn, r.pln_v_sn, r.pln_v_tn),
                'gen_v_avg':   _avg(r.gen_v_rn, r.gen_v_sn, r.gen_v_tn),
                'pln_f_avg':   _avg(r.pln_f_r,  r.pln_f_s,  r.pln_f_t),
                'gen_f_avg':   _avg(r.gen_f_r,  r.gen_f_s,  r.gen_f_t),
                'durasi':      round(r.durasi_menit, 1) if r.durasi_menit else None,
            })

        genset_data.append({
            'device_id':     gdev.id,
            'device_name':   gdev.nama,
            'lokasi':        gdev.lokasi or '-',
            'last_date':     str(last_date),
            'days_since':    days_since,
            'weekly_status': weekly_status,
            'bbm_before':    _fv(g_latest.tangki_bbm_sebelum),
            'bbm_after':     _fv(g_latest.tangki_bbm_sesudah),
            'rpm':           _fv(g_latest.rpm),
            'engine_temp':   _fv(g_latest.engine_temperature),
            'oil_pressure':  _fv(g_latest.oil_pressure),
            'bat_volt':      _fv(g_latest.tegangan_batere),
            'bat_cond':      _fv(g_latest.batere_condition),
            'radiator':      _fv(g_latest.radiator),
            'counter':       _fv(g_latest.counter_sesudah),
            'waktu_transisi':_fv(g_latest.waktu_transisi),
            'pln_v_avg':     _avg(g_latest.pln_v_rn, g_latest.pln_v_sn, g_latest.pln_v_tn),
            'gen_v_avg':     _avg(g_latest.gen_v_rn, g_latest.gen_v_sn, g_latest.gen_v_tn),
            'pln_f_avg':     _avg(g_latest.pln_f_r,  g_latest.pln_f_s,  g_latest.pln_f_t),
            'gen_f_avg':     _avg(g_latest.gen_f_r,  g_latest.gen_f_s,  g_latest.gen_f_t),
            'history':       history,
        })
    if selected_id:
        try:
            selected_id = int(selected_id)
        except ValueError:
            selected_id = None

    if not selected_id and devices_data:
        selected_id = devices_data[0]['device_id']

    ups_selected_id = ups_data[0]['device_id'] if ups_data else None

    return render(request, 'maintenance/catu_daya_dashboard.html', {
        'devices_data_json':   json.dumps(devices_data),
        'devices_data':        devices_data,
        'selected_id':         selected_id,
        'threshold':           THRESHOLD,
        'ups_data_json':       json.dumps(ups_data),
        'ups_data':            ups_data,
        'ups_vac_threshold':   UPS_VAC_THRESHOLD,
        'ups_selected_id':     ups_selected_id,
        'genset_data':         genset_data,
        'genset_data_json':    json.dumps(genset_data),
        'jumlah_perangkat_catu_daya': len(devices),
    })


@login_required
def catu_daya_export_excel(request):
    """Ekspor Excel tab Catu Daya / Rectifier.

    ?cakupan=semua (bawaan) — semua perangkat catu daya; yang belum pernah
    di-HAR tetap terdaftar dengan kolom HAR kosong.
    ?cakupan=har — hanya perangkat yang sudah di-HAR (= daftar di dashboard).
    Nilai lain ditolak, bukan jatuh ke bawaan: berkas yang isinya berbeda
    dari yang diminta tidak akan ketahuan setelah dilampirkan ke laporan.
    """
    from django.http import HttpResponseBadRequest

    cakupan = request.GET.get('cakupan') or 'semua'
    if cakupan not in catu_daya.CAKUPAN:
        return HttpResponseBadRequest(
            'Cakupan ekspor tidak dikenal. Pilih: ' + ', '.join(catu_daya.CAKUPAN))

    wb, nama_file = catu_daya.buat_workbook(cakupan)
    buf = BytesIO()
    wb.save(buf)
    response = HttpResponse(
        buf.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    response['Content-Disposition'] = f'attachment; filename="{nama_file}"'
    return response


# ─────────────────────────────────────────────────────────────────────
# CORRECTIVE MAINTENANCE — EDIT
# ─────────────────────────────────────────────────────────────────────
@login_required
@require_can_edit
def corrective_edit(request, pk):
    """
    Edit corrective maintenance. pk = Maintenance.pk
    (maintenance_edit() meredirect ke sini untuk tipe Corrective).
    """
    from maintenance.models import MaintenanceCorrective
    from datetime import date as _date

    maint = get_object_or_404(Maintenance, pk=pk)
    corr  = get_object_or_404(MaintenanceCorrective, maintenance=maint)
    device = maint.device

    # Terkunci begitu ditandatangani AM (GET maupun POST). Status Done sengaja
    # TIDAK mengunci: corrective dibuka-tutup lewat Status Perbaikan-nya
    # sendiri di form ini — beda dari maintenance_edit.
    def _tolak_karena_ttd():
        from django.contrib import messages
        messages.error(request, 'Pemeliharaan yang sudah ditandatangani tidak bisa diubah.')
        return redirect('maintenance_view', pk=pk)

    if maint.signed_by_id:
        return _tolak_karena_ttd()

    pelaksana_error = ''
    if request.method == 'POST':
        tanggal           = request.POST.get('tanggal', '').strip()
        # Pelaksana — JSON array dari tag-input, atau nama dipisah koma; wajib
        pelaksana_list    = bersihkan_pelaksana(
            request.POST.get('pelaksana_names_input') or request.POST.get('pelaksana_names', ''))
        if not pelaksana_list:
            pelaksana_error = PESAN_PELAKSANA_WAJIB
        jenis_kerusakan   = request.POST.get('jenis_kerusakan', '')
        deskripsi_masalah = request.POST.get('deskripsi_masalah', '').strip()
        tindakan          = request.POST.get('tindakan', '').strip()
        komponen_diganti  = request.POST.get('komponen_diganti') == 'on'
        nama_komponen     = request.POST.get('nama_komponen', '').strip()
        kondisi_sebelum   = request.POST.get('kondisi_sebelum', '').strip()
        kondisi_sesudah   = request.POST.get('kondisi_sesudah', '').strip()
        durasi_jam        = request.POST.get('durasi_jam', '') or None
        durasi_menit      = request.POST.get('durasi_menit', '') or None
        status_perbaikan  = request.POST.get('status_perbaikan', 'selesai')
        foto_sebelum      = request.FILES.get('foto_sebelum')
        foto_sesudah      = request.FILES.get('foto_sesudah')
        # Dropdown "Komponen Terkait" ada di form ini dan pilihannya bahkan
        # dipulihkan lewat JS, tapi dulu tidak pernah dibaca saat simpan —
        # perubahannya hilang tanpa pesan apa pun.
        komponen_terkait_pk = request.POST.get('komponen_terkait', '') or None

        if tanggal and deskripsi_masalah and tindakan and pelaksana_list:
            maint.date             = tanggal
            maint.description      = deskripsi_masalah
            maint.status           = 'Done' if status_perbaikan == 'selesai' else 'Open'
            maint.pelaksana_names  = pelaksana_list
            # UPDATE bersyarat, bukan save(): kalau AM menandatangani sesudah
            # `maint` dibaca di atas, save() polos akan menulis balik
            # signed_by=None dan TTD-nya hilang tanpa jejak.
            tersimpan = Maintenance.objects.filter(pk=pk, signed_by__isnull=True).update(
                date=maint.date, description=maint.description,
                status=maint.status, pelaksana_names=maint.pelaksana_names)
            if not tersimpan:
                return _tolak_karena_ttd()

            corr.jenis_kerusakan   = jenis_kerusakan
            corr.deskripsi_masalah = deskripsi_masalah
            corr.tindakan          = tindakan
            corr.komponen_diganti  = komponen_diganti
            corr.nama_komponen     = nama_komponen
            corr.kondisi_sebelum   = kondisi_sebelum
            corr.kondisi_sesudah   = kondisi_sesudah
            corr.durasi_jam        = int(durasi_jam)   if durasi_jam   else None
            corr.durasi_menit      = int(durasi_menit) if durasi_menit else None
            corr.status_perbaikan  = status_perbaikan
            if komponen_terkait_pk:
                from devices.models_komponen import DeviceComponent
                corr.komponen_terkait = DeviceComponent.objects.filter(
                    pk=komponen_terkait_pk).first()
            else:
                corr.komponen_terkait = None
            if foto_sebelum: corr.foto_sebelum = foto_sebelum
            if foto_sesudah: corr.foto_sesudah = foto_sesudah
            corr.save()

            _audit(request, 'update', 'maintenance', 'Maintenance',
                   maint.pk, f'{device.nama} — {tanggal}',
                   f'Corrective | Status: {maint.status}')

            if request.POST.get('terbitkan_ba') == '1':
                _ba_terbit_lalu_ingatkan(request, maint, corr)

            return redirect('maintenance_view', pk=maint.pk)

    # Pre-fill context
    try:
        tanggal_str = maint.date.strftime('%Y-%m-%dT%H:%M')
    except Exception:
        tanggal_str = str(maint.date) if maint.date else ''

    # Ditolak karena pelaksana kosong → tampilkan isian yang dikirim (kosong),
    # bukan nama lama dari database: kolom berisi nama dengan pesan "wajib
    # diisi" di atasnya hanya membingungkan.
    pelaksana_json = json.dumps(
        pelaksana_list if pelaksana_error else (maint.pelaksana_names or []))

    gangguan_aktif = Gangguan.objects.filter(
        status__in=['open', 'in_progress']
    ).order_by('-tanggal_gangguan')

    devices = Device.objects.filter(is_deleted=False).select_related('jenis').order_by('lokasi', 'nama')

    from datetime import date as _date
    return render(request, 'maintenance/corrective_form.html', {
        'device_init':          device,
        'gangguan_init':        corr.gangguan,
        'gangguan_aktif':       gangguan_aktif,
        'devices':              devices,
        'corr':                 corr,
        'is_edit':              True,
        'from_gangguan':        corr.gangguan is not None,
        'from_device':          True,
        'today_date':           tanggal_str,
        'pelaksana_init_json':  pelaksana_json,
        'pelaksana_error':      pelaksana_error,
        'ba_terkait':           BeritaAcaraRecord.objects.filter(
                                    sumber_maintenance=maint).first(),
    })


# ─────────────────────────────────────────────────────────────────────
# OFFLINE FORM — Download template & Upload hasil
# ─────────────────────────────────────────────────────────────────────
@login_required
def offline_form_download(request):
    """Placeholder — download template form offline (Excel/PDF)."""
    from django.http import HttpResponse
    return HttpResponse("Fitur offline form download belum tersedia.", status=501)


# ─────────────────────────────────────────────────────────────────────
# FORM OFFLINE — upload form PDF/Word + validasi "mengetahui" oleh AM
# ─────────────────────────────────────────────────────────────────────
# Alur & alasannya ada di docstring maintenance.models.FormOffline. Ringkasnya:
# selama menunggu validasi tidak ada yang menghitungnya; validasi AM membuat
# satu Maintenance (Preventive, Done, signed_by = AM) sehingga Laporan
# Pemeliharaan, riwayat perangkat, jadwal, dan health index ikut memuatnya.

FORM_OFFLINE_TAB = ('menunggu', 'divalidasi', 'ditolak', 'semua')


def _is_am(user):
    try:
        return bool(user.profile.is_asisten_manager)
    except Exception:
        return False


def _kembali_form_offline(tab='menunggu'):
    return redirect(f"{reverse('offline_form_upload')}?tab={tab}")


def _parse_form_offline(request):
    """Baca & periksa isian upload. Return (data, errors) — errors per kolom.

    Validator berkas dipanggil EKSPLISIT: objects.create() tidak pernah
    menjalankan validator field, dan begitulah .exe dulu lolos di BA upload.
    """
    from datetime import datetime
    from django.core.exceptions import ValidationError
    from fasop.hashids_helper import decode
    from .models import form_offline_validators

    data, errors = {}, {}

    pk = decode(request.POST.get('device', '').strip()) if request.POST.get('device') else None
    data['device'] = Device.objects.filter(pk=pk, is_deleted=False).first() if pk else None
    if not data['device']:
        errors['device'] = 'Pilih perangkat yang dipelihara.'

    teks_tanggal = request.POST.get('tanggal', '').strip()
    data['tanggal_teks'] = teks_tanggal
    data['tanggal'] = None
    if not teks_tanggal:
        errors['tanggal'] = 'Tanggal pemeliharaan wajib diisi.'
    else:
        try:
            data['tanggal'] = dj_timezone.make_aware(datetime.strptime(teks_tanggal, '%Y-%m-%dT%H:%M'))
        except ValueError:
            errors['tanggal'] = 'Format tanggal tidak terbaca.'
        else:
            if data['tanggal'] > dj_timezone.now() + dj_timezone.timedelta(minutes=5):
                errors['tanggal'] = 'Tanggal pemeliharaan tidak boleh di masa depan.'

    data['pelaksana'] = bersihkan_pelaksana(request.POST.get('pelaksana_names', ''))
    if not data['pelaksana']:
        errors['pelaksana'] = PESAN_PELAKSANA_WAJIB

    data['berkas'] = request.FILES.get('berkas')
    if not data['berkas']:
        errors['berkas'] = 'Pilih berkas form (PDF atau Word) yang akan diunggah.'
    else:
        for validator in form_offline_validators:
            try:
                validator(data['berkas'])
            except ValidationError as e:
                errors['berkas'] = ' '.join(e.messages)
                break
    return data, errors


@login_required
def offline_form_upload(request):
    """Halaman Form Offline: unggah form + daftar unggahan & validasinya."""
    from django.contrib import messages
    from devices.permissions import can_edit
    from fasop.hashids_helper import decode
    from .models import FormOffline

    from devices.permissions import can_lihat_semua
    bisa_upload   = can_edit(request.user)
    bisa_validasi = _is_am(request.user)
    # Management melihat semua unggahan (lihat-saja) — superuser termasuk
    # di can_lihat_semua.
    lihat_semua   = bisa_validasi or can_lihat_semua(request.user)

    form_data, errors = {}, {}
    if request.method == 'POST':
        if not bisa_upload:
            messages.error(request, 'Akun Anda tidak bisa mengunggah form offline.')
            return _kembali_form_offline()
        form_data, errors = _parse_form_offline(request)
        if not errors:
            fo = FormOffline.objects.create(
                device=form_data['device'],
                tanggal=form_data['tanggal'],
                pelaksana_names=form_data['pelaksana'],
                berkas=form_data['berkas'],
                nama_berkas=os.path.basename(form_data['berkas'].name)[:255],
                created_by=request.user,
            )
            tgl = dj_timezone.localtime(fo.tanggal).strftime('%d %b %Y %H:%M')
            _audit(request, 'create', 'maintenance', 'FormOffline', fo.pk,
                   f'{fo.device.nama} — {tgl}', f'Upload form offline: {fo.nama_berkas}')
            try:
                from notifikasi.views import notif_ke_am
                notif_ke_am(
                    tipe='form_offline_validasi',
                    judul=f'Form offline menunggu validasi — {fo.device.nama}',
                    pesan=(f'{request.user.get_full_name() or request.user.username} mengunggah form '
                           f'pemeliharaan offline {fo.device.nama} ({fo.device.lokasi}) tanggal {tgl}. '
                           f'Perlu validasi "mengetahui" sebelum masuk Laporan Pemeliharaan.'),
                    level='info',
                    url=f"{reverse('offline_form_upload')}?tab=menunggu",
                    device=fo.device,
                )
            except Exception:
                pass
            messages.success(
                request,
                f'Form offline {fo.device.nama} ({tgl}, pelaksana: {", ".join(fo.pelaksana_names)}) '
                f'berhasil diunggah dan menunggu validasi Asisten Manager.')
            return _kembali_form_offline()

    tab = request.GET.get('tab', 'menunggu')
    if tab not in FORM_OFFLINE_TAB:
        tab = 'menunggu'

    semua = FormOffline.objects.select_related('device', 'created_by', 'divalidasi_oleh', 'maintenance')
    if not lihat_semua:
        semua = semua.filter(created_by=request.user)
    jumlah = semua.aggregate(
        menunggu=Count('id', filter=Q(status=FormOffline.STATUS_MENUNGGU)),
        divalidasi=Count('id', filter=Q(status=FormOffline.STATUS_DIVALIDASI)),
        ditolak=Count('id', filter=Q(status=FormOffline.STATUS_DITOLAK)),
        semua=Count('id'),
    )
    daftar = semua if tab == 'semua' else semua.filter(status=tab)
    if tab == 'menunggu':
        daftar = daftar.order_by('created_at')     # yang paling lama menunggu dulu

    paginator = Paginator(daftar, BARIS_PER_HALAMAN)
    page_obj  = paginator.get_page(request.GET.get('page'))

    device_awal = None
    if request.method != 'POST' and request.GET.get('device'):
        device_awal = Device.objects.filter(pk=decode(request.GET['device']) or 0,
                                            is_deleted=False).first()

    return render(request, 'maintenance/form_offline.html', {
        'bisa_upload':   bisa_upload,
        'bisa_validasi': bisa_validasi,
        'lihat_semua':   lihat_semua,
        'devices':       Device.objects.filter(is_deleted=False).select_related('jenis').order_by('lokasi', 'nama'),
        'form_data':     form_data,
        'errors':        errors,
        'device_terpilih': form_data.get('device') or device_awal,
        'pelaksana_json': json.dumps(form_data.get('pelaksana') or []),
        'tanggal_awal':  form_data.get('tanggal_teks') or dj_timezone.localtime().strftime('%Y-%m-%dT%H:%M'),
        'tab':           tab,
        'jumlah':        jumlah,
        'daftar':        page_obj.object_list,
        'page_obj':      page_obj,
        'querystring':   urlencode({'tab': tab}),
    })


@login_required
@require_POST
def offline_form_validasi(request, pk):
    """AM memvalidasi ("mengetahui") form offline → jadi Maintenance terhitung."""
    from django.contrib import messages
    from django.db import transaction
    from .models import FormOffline

    if not _is_am(request.user):
        messages.error(request, 'Hanya Asisten Manager yang dapat memvalidasi form offline.')
        return _kembali_form_offline()

    sekarang = dj_timezone.now()
    with transaction.atomic():
        # Dikunci: dua AM yang menekan bersamaan tidak boleh melahirkan dua
        # Maintenance untuk satu form.
        fo = (FormOffline.objects.select_for_update(of=('self',))
              .select_related('device')
              .filter(pk=pk, status=FormOffline.STATUS_MENUNGGU).first())
        if not fo:
            messages.warning(request, 'Form ini sudah divalidasi, ditolak, atau dibatalkan pengunggahnya.')
            return _kembali_form_offline()
        m = Maintenance.objects.create(
            device=fo.device,
            maintenance_type='Preventive',
            date=fo.tanggal,
            status='Done',
            pelaksana_names=fo.pelaksana_names,
            description=f'Form offline: {fo.nama_berkas}',
            signed_by=request.user,
            signed_at=sekarang,
        )
        fo.maintenance     = m
        fo.status          = FormOffline.STATUS_DIVALIDASI
        fo.divalidasi_oleh = request.user
        fo.divalidasi_pada = sekarang
        fo.save(update_fields=['maintenance', 'status', 'divalidasi_oleh',
                               'divalidasi_pada', 'updated_at'])

    tgl = dj_timezone.localtime(fo.tanggal).strftime('%d %b %Y')
    _audit(request, 'sign', 'maintenance', 'FormOffline', fo.pk,
           f'{fo.device.nama} — {tgl}',
           f'Validasi (mengetahui) form offline → Maintenance #{m.pk}')
    if fo.created_by_id:
        try:
            from notifikasi.views import notif_ke_user
            notif_ke_user(
                fo.created_by, tipe='form_offline_hasil',
                judul=f'Form offline divalidasi — {fo.device.nama}',
                pesan=f'Form offline {fo.device.nama} tanggal {tgl} sudah divalidasi AM dan masuk Laporan Pemeliharaan.',
                level='success', url=reverse('maintenance_view', args=[m.pk]), device=fo.device,
            )
        except Exception:
            pass
    messages.success(request, f'Form offline {fo.device.nama} ({tgl}) divalidasi dan masuk Laporan Pemeliharaan.')
    return _kembali_form_offline()


@login_required
@require_POST
def offline_form_tolak(request, pk):
    """AM menolak form offline (mis. berkas salah perangkat) dengan alasan."""
    from django.contrib import messages
    from .models import FormOffline

    if not _is_am(request.user):
        messages.error(request, 'Hanya Asisten Manager yang dapat menolak form offline.')
        return _kembali_form_offline()

    alasan = request.POST.get('alasan', '').strip()
    if not alasan:
        messages.error(request, 'Tuliskan alasan penolakan supaya pengunggah tahu apa yang harus diperbaiki.')
        return _kembali_form_offline()

    diubah = FormOffline.objects.filter(pk=pk, status=FormOffline.STATUS_MENUNGGU).update(
        status=FormOffline.STATUS_DITOLAK, alasan_tolak=alasan,
        divalidasi_oleh=request.user, divalidasi_pada=dj_timezone.now(),
        updated_at=dj_timezone.now())
    if not diubah:
        messages.warning(request, 'Form ini sudah divalidasi, ditolak, atau dibatalkan pengunggahnya.')
        return _kembali_form_offline()

    fo = FormOffline.objects.select_related('device', 'created_by').get(pk=pk)
    tgl = dj_timezone.localtime(fo.tanggal).strftime('%d %b %Y')
    _audit(request, 'update', 'maintenance', 'FormOffline', fo.pk,
           f'{fo.device.nama} — {tgl}', f'Form offline ditolak: {alasan[:200]}')
    if fo.created_by_id:
        try:
            from notifikasi.views import notif_ke_user
            notif_ke_user(
                fo.created_by, tipe='form_offline_hasil',
                judul=f'Form offline ditolak — {fo.device.nama}',
                pesan=f'Form offline {fo.device.nama} tanggal {tgl} ditolak AM: {alasan}',
                level='warning', url=f"{reverse('offline_form_upload')}?tab=ditolak", device=fo.device,
            )
        except Exception:
            pass
    messages.success(request, f'Form offline {fo.device.nama} ({tgl}) ditolak.')
    return _kembali_form_offline()


@login_required
@require_POST
def offline_form_hapus(request, pk):
    """Pengunggah membatalkan unggahannya sendiri — hanya selama belum divalidasi.

    Form yang sudah divalidasi tidak bisa dihapus dari sini: ia sudah menjadi
    Maintenance yang terhitung di laporan, dan penghapusannya ikut aturan
    soft-delete pemeliharaan.
    """
    from django.contrib import messages
    from .models import FormOffline

    fo = get_object_or_404(FormOffline.objects.select_related('device'), pk=pk)
    if not (request.user.is_superuser or fo.created_by_id == request.user.id):
        messages.error(request, 'Hanya pengunggahnya yang dapat membatalkan form offline ini.')
        return _kembali_form_offline()
    if fo.status == FormOffline.STATUS_DIVALIDASI:
        messages.error(request, 'Form yang sudah divalidasi tidak bisa dibatalkan.')
        return _kembali_form_offline('divalidasi')

    tab = fo.status
    label = f'{fo.device.nama} — {dj_timezone.localtime(fo.tanggal):%d %b %Y}'
    berkas = fo.berkas
    fo.delete()
    try:
        berkas.delete(save=False)
    except Exception:
        logger.warning('Gagal menghapus berkas form offline %s', berkas.name, exc_info=True)
    _audit(request, 'delete', 'maintenance', 'FormOffline', pk, label, 'Form offline dibatalkan pengunggah')
    messages.success(request, f'Unggahan form offline {label} dibatalkan.')
    return _kembali_form_offline(tab)


def _sajikan_berkas_form_offline(fo):
    """PDF tampil inline; Word dipaksa jadi unduhan (tidak pernah dirender
    browser dari origin FASOP) — aturan yang sama dengan ba_preview."""
    from django.http import FileResponse
    nama = fo.nama_berkas or os.path.basename(fo.berkas.name)
    if fo.berkas_pdf:
        return FileResponse(fo.berkas.open('rb'), filename=nama, content_type='application/pdf')
    return FileResponse(fo.berkas.open('rb'), as_attachment=True, filename=nama)


@login_required
@xframe_options_sameorigin
def offline_form_berkas(request, pk):
    """Buka berkas form offline.

    Yang sudah divalidasi adalah bagian dari catatan pemeliharaan, jadi boleh
    dibuka siapa pun yang login (sama seperti PDF pemeliharaan). Yang belum
    divalidasi / ditolak hanya untuk pengunggahnya, AM, dan superuser.
    """
    from django.http import Http404
    from .models import FormOffline

    fo = get_object_or_404(FormOffline, pk=pk)
    if fo.status != FormOffline.STATUS_DIVALIDASI and not (
            request.user.is_superuser or _is_am(request.user)
            or fo.created_by_id == request.user.id):
        raise Http404
    if not fo.berkas:
        raise Http404
    return _sajikan_berkas_form_offline(fo)


# ─────────────────────────────────────────────────────────────────────
# EKSPOR DATA — BERITA ACARA (Pemasangan / Pembongkaran / Penggantian)
# ─────────────────────────────────────────────────────────────────────

_BULAN_ID_FULL = [
    'Januari','Februari','Maret','April','Mei','Juni',
    'Juli','Agustus','September','Oktober','November','Desember',
]


def _load_ba_sig_b64(user):
    """Return base64-encoded signature image for user, or empty string."""
    if not user:
        return ''
    try:
        import os as _os, base64 as _b
        path = user.profile.signature.path
        if path and _os.path.exists(path):
            with open(path, 'rb') as f:
                return _b.b64encode(f.read()).decode()
    except Exception:
        pass
    return ''


def _ba_ttd_ctx(record):
    """Build TTD context dict for BA PDF templates."""
    def _display(u):
        if not u:
            return ''
        try:
            return u.profile.get_display_name()
        except Exception:
            return u.get_full_name() or u.username

    return {
        'ttd_engineer_name':   _display(record.ttd_engineer),
        'ttd_engineer_sig_b64': _load_ba_sig_b64(record.ttd_engineer),
        'ttd_am_name':         _display(record.ttd_am),
        'ttd_am_sig_b64':      _load_ba_sig_b64(record.ttd_am),
    }

def _load_logo_b64():
    import os, base64
    from django.conf import settings
    logo_path = os.path.join(settings.BASE_DIR, 'static', 'img', 'pln_logo_conv.png')
    if os.path.exists(logo_path):
        with open(logo_path, 'rb') as f:
            return base64.b64encode(f.read()).decode()
    return ''


# ── Editor Berita Acara gabungan (column-driven) ────────────────────────────
_BA_DEFAULT_COLUMNS = {
    'pemasangan':   ['Nama Perangkat', 'Komponen', 'Jenis', 'Serial Number', 'Lokasi Tujuan', 'Keterangan'],
    'pembongkaran': ['Nama Perangkat', 'Komponen', 'Jenis', 'Serial Number', 'Lokasi Asal', 'Keterangan'],
    'penggantian':  ['Nama Perangkat', 'Jenis', 'Komponen Lama', 'Komponen Baru', 'Keterangan'],
    'gangguan':     ['Lokasi', 'Tanggal Gangguan', 'Tanggal Perbaikan', 'Peralatan', 'Komponen', 'Indikasi Gangguan', 'Keterangan'],
    'penormalan':   ['Lokasi', 'Peralatan', 'Tindakan', 'Keterangan'],
    'lainnya':      ['Uraian', 'Keterangan'],
}
_BA_JUDUL = {
    'pemasangan':   'BERITA ACARA PASANG / BONGKAR PERALATAN',
    'pembongkaran': 'BERITA ACARA PASANG / BONGKAR PERALATAN',
    'penggantian':  'BERITA ACARA PENGGANTIAN PERALATAN',
    'gangguan':     'BERITA ACARA GANGGUAN',
    'penormalan':   'BERITA ACARA PENORMALAN',
}


def _ba_terbit_lalu_ingatkan(request, maint, corr):
    """Terbitkan BA lalu beri tahu di layar bahwa BA itu belum selesai.

    Pesannya membawa tautan langsung ke editor BA — BA tanpa nomor yang cuma
    diberitahukan sekali lewat toast adalah BA yang akan terlupakan.
    """
    from django.contrib import messages
    from django.utils.safestring import mark_safe

    try:
        ba, dibuat = _ba_terbit_dari_corrective(request, maint, corr)
    except Exception:
        logger.exception('Gagal menerbitkan BA dari corrective %s', maint.pk)
        messages.error(
            request,
            'Perbaikan tersimpan, tapi Berita Acara gagal diterbitkan. '
            'Buat BA-nya manual lewat menu Berita Acara.')
        return None

    tautan = reverse('ba_edit', args=[ba.pk])
    if dibuat:
        messages.warning(
            request,
            mark_safe(
            f'Berita Acara terbit tanpa nomor dan PERLU DISELESAIKAN — '
            f'isi nomor BA lalu ajukan tanda tangan. '
            f'<a href="{tautan}" class="alert-link">Lengkapi BA sekarang</a>'))
    else:
        messages.info(
            request,
            mark_safe(f'Perbaikan ini sudah punya Berita Acara. '
                      f'<a href="{tautan}" class="alert-link">Buka BA-nya</a>'))
    return ba


def _ba_terbit_dari_corrective(request, maint, corr):
    """Terbitkan Berita Acara dari satu perbaikan corrective. Return (ba, dibuat).

    BENTUK BA-NYA TIDAK DIUBAH mengikuti form corrective — yang dipakai persis
    kolom bawaan BA jenis 'gangguan' (_BA_DEFAULT_COLUMNS), jadi hasilnya sama
    dengan BA yang diketik manual dan template PDF-nya tidak perlu disentuh.
    Isian corrective hanya dipetakan ke kolom-kolom itu.

    Nomornya sengaja DIKOSONGKAN: penomoran BA mengikuti agenda kantor, bukan
    sistem. Itu sebabnya BA ini terbit sebagai draft dan pembuatnya diberi
    notifikasi untuk melengkapinya.
    """
    from notifikasi.views import notif_ke_user

    # Baca ulang dari DB dulu: view korektif menyimpan `date` langsung dari
    # string POST, jadi di memori nilainya masih string dan bukan datetime.
    # Sekalian memastikan BA memotret apa yang BENAR-BENAR tersimpan.
    maint.refresh_from_db()

    # Satu perbaikan cukup satu BA — form corrective bisa disimpan berkali-kali
    ada = BeritaAcaraRecord.objects.filter(sumber_maintenance=maint).first()
    if ada:
        return ada, False

    device   = maint.device
    gangguan = corr.gangguan

    komponen = ''
    if corr.komponen_terkait_id:
        komponen = str(corr.komponen_terkait)
    elif corr.nama_komponen:
        komponen = corr.nama_komponen

    # Keterangan: tindakan, ditambah rincian yang tidak punya kolom sendiri
    ket = [corr.tindakan or '']
    if corr.kondisi_sebelum or corr.kondisi_sesudah:
        ket.append(f'Kondisi: {corr.kondisi_sebelum or "—"} → {corr.kondisi_sesudah or "—"}')
    if corr.durasi_jam or corr.durasi_menit:
        ket.append(f'Durasi: {corr.durasi_jam or 0} jam {corr.durasi_menit or 0} menit')
    if corr.komponen_diganti:
        ket.append('Ada komponen diganti')

    kolom = list(_BA_DEFAULT_COLUMNS['gangguan'])
    baris = [{
        'no': 1,
        'cells': [
            device.lokasi or '',
            dj_timezone.localtime(gangguan.tanggal_gangguan).strftime('%d/%m/%Y %H:%M')
                if gangguan and gangguan.tanggal_gangguan else '',
            dj_timezone.localtime(maint.date).strftime('%d/%m/%Y %H:%M') if maint.date else '',
            device.nama or '',
            komponen,
            corr.deskripsi_masalah or '',
            ' | '.join(p for p in ket if p),
        ],
    }]

    pelaksana = ', '.join(maint.pelaksana_names or []) or (
        request.user.get_full_name() or request.user.username)

    ba = BeritaAcaraRecord.objects.create(
        jenis='gangguan',
        nomor_ba='',                       # diisi manual, lihat docstring
        tanggal=dj_timezone.localtime(maint.date).date() if maint.date else date.today(),
        pelaksana=pelaksana[:200],
        catatan=(gangguan.nomor_gangguan if gangguan else ''),
        columns_data=kolom,
        rows_data=baris,
        sumber_maintenance=maint,
        created_by=request.user,
        ttd_status='draft',
    )
    _audit_ba(request, 'create', ba, 'Terbit dari form corrective')

    # Foto disalin jadi eviden, BUKAN ditunjuk: mengganti foto pemeliharaan
    # tidak boleh mengubah lampiran dokumen yang sudah diteken.
    urut = 0
    for foto, judul in ((corr.foto_sebelum, 'Sebelum perbaikan'),
                        (corr.foto_sesudah, 'Sesudah perbaikan')):
        if not foto:
            continue
        try:
            foto.open('rb')
            isi = foto.read()
        except Exception:
            continue
        finally:
            try:
                foto.close()
            except Exception:
                pass
        ev = BeritaAcaraEviden(ba=ba, catatan=judul, urutan=urut)
        ev.gambar.save(os.path.basename(foto.name), ContentFile(isi), save=True)
        urut += 1

    notif_ke_user(
        user=request.user,
        tipe='ba_perlu_dilengkapi',
        judul='Berita Acara perlu dilengkapi',
        pesan=(f'BA perbaikan {device.nama} ({device.lokasi}) sudah terbit '
               f'tanpa nomor. Isi nomor BA lalu ajukan tanda tangan.'),
        level='warning',
        url=reverse('ba_edit', args=[ba.pk]),
        device=device,
    )
    return ba, True


def _ba_default_columns_json():
    import json as _json
    return _json.dumps(_BA_DEFAULT_COLUMNS, ensure_ascii=False)


def _ba_judul(record):
    """Judul dokumen PDF — pakai jenis_lain (uppercase) bila kategori custom."""
    if record.jenis == 'lainnya':
        lbl = (record.jenis_lain or 'Lainnya').strip().upper()
        return f'BERITA ACARA {lbl}'
    return _BA_JUDUL.get(record.jenis, 'BERITA ACARA')


def _ba_columns_for(record):
    """Kolom efektif: columns_data bila ada, else turunkan dari key rows_data legacy."""
    if record.columns_data:
        return [str(c) for c in record.columns_data]
    cols = []
    for row in (record.rows_data or []):
        if isinstance(row, dict):
            for k in row.keys():
                if k != 'no' and k not in cols:
                    cols.append(k)
    return cols


def _ba_rows_as_cells(record, columns):
    """rows_data → list {'no', 'cells'} selaras `columns` (menangani baris legacy dict)."""
    out = []
    for i, row in enumerate(record.rows_data or []):
        if isinstance(row, dict) and 'cells' in row:
            cells = list(row.get('cells') or [])
        elif isinstance(row, dict):
            cells = [row.get(c, '') for c in columns]
        elif isinstance(row, (list, tuple)):
            cells = list(row)
        else:
            cells = [row]
        out.append({'no': i + 1, 'cells': cells})
    return out


def _ba_pdf_template_ctx(record):
    """(template, extra_ctx) untuk render PDF, sadar tipe generik/legacy.

    BA yang dibuat lewat editor gabungan punya `columns_data` → dirender template
    generik. Record legacy (columns_data kosong) tetap pakai template bawaan per
    jenis supaya tampilannya tak berubah."""
    template_map = {
        'pemasangan':   'maintenance/pdf/ba_pemasangan.html',
        'pembongkaran': 'maintenance/pdf/ba_pembongkaran.html',
        'penggantian':  'maintenance/pdf/ba_penggantian.html',
        'gangguan':     'maintenance/pdf/ba_gangguan.html',
    }
    if record.columns_data or record.jenis not in template_map:
        columns = _ba_columns_for(record)
        return 'maintenance/pdf/ba_generic.html', {
            'judul':   _ba_judul(record),
            'columns': columns,
            'rows':    _ba_rows_as_cells(record, columns),
        }
    return template_map[record.jenis], {}


def _hashid_decode(hid):
    """Decode hashid → pk (None bila tidak valid)."""
    from fasop.hashids_helper import decode as _dec
    try:
        return _dec(hid)
    except Exception:
        return None


def _ba_guess_mime(name):
    n = (name or '').lower()
    if n.endswith('.png'):
        return 'image/png'
    if n.endswith('.gif'):
        return 'image/gif'
    if n.endswith('.webp'):
        return 'image/webp'
    return 'image/jpeg'


def _ba_parse_editor_post(request, fallback_tanggal=None):
    """Baca data POST editor gabungan jadi dict bersih — tanpa menyentuh database.

    Dipakai bersama oleh penyimpanan (_ba_apply_editor) dan preview langsung
    (ba_preview_live), supaya isi preview persis sama dengan yang akan tersimpan."""
    import json as _json
    from datetime import datetime as _dt, date as _date

    nomor_input = request.POST.get('nomor_ba', '').strip()
    tanggal     = request.POST.get('tanggal', '').strip()
    jenis       = request.POST.get('jenis', 'lainnya').strip()

    valid_jenis = {k for k, _ in BeritaAcaraRecord.JENIS_CHOICES}
    if jenis not in valid_jenis:
        jenis = 'lainnya'

    try:
        columns = _json.loads(request.POST.get('columns_json') or '[]')
        columns = columns if isinstance(columns, list) else []
    except (ValueError, TypeError):
        columns = []
    columns = [str(c).strip() for c in columns if str(c).strip()]

    try:
        raw_rows = _json.loads(request.POST.get('rows_json') or '[]')
        raw_rows = raw_rows if isinstance(raw_rows, list) else []
    except (ValueError, TypeError):
        raw_rows = []
    rows = []
    for r in raw_rows:
        if isinstance(r, dict):
            cells = r.get('cells') or []
        elif isinstance(r, (list, tuple)):
            cells = list(r)
        else:
            cells = []
        cells = ['' if c is None else str(c) for c in cells]
        if len(cells) < len(columns):
            cells += [''] * (len(columns) - len(cells))
        elif len(cells) > len(columns):
            cells = cells[:len(columns)]
        if not any(c.strip() for c in cells):
            continue
        rows.append({'no': len(rows) + 1, 'cells': cells})

    tahun, _, _, _ = _ba_extra_ctx(tanggal, nomor_input)
    try:
        tanggal_date = _dt.strptime(tanggal, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        tanggal_date = fallback_tanggal or _date.today()

    return {
        'jenis':      jenis,
        'jenis_lain': request.POST.get('jenis_lain', '').strip() if jenis == 'lainnya' else '',
        'nomor_ba':   f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else '',
        'tanggal':    tanggal_date,
        'pelaksana':  request.POST.get('pelaksana', '').strip(),
        'nip':        request.POST.get('nip', '').strip(),
        'jabatan':    request.POST.get('jabatan', '').strip(),
        'catatan':    request.POST.get('catatan', '').strip(),
        'columns':    columns,
        'rows':       rows,
    }


def _ba_apply_editor(request, record):
    """Terapkan data POST editor gabungan ke `record` (baru/existing). Return nomor_ba.

    Menyimpan record + eviden. `record` boleh belum tersimpan (create) maupun sudah
    (edit). Kolom & baris dikirim sebagai hidden JSON (`columns_json`, `rows_json`)."""
    d = _ba_parse_editor_post(request, fallback_tanggal=record.tanggal if record.pk else None)

    record.jenis        = d['jenis']
    record.jenis_lain   = d['jenis_lain']
    record.nomor_ba     = d['nomor_ba']
    record.tanggal      = d['tanggal']
    record.pelaksana    = d['pelaksana']
    record.nip          = d['nip']
    record.jabatan      = d['jabatan']
    record.catatan      = d['catatan']
    record.columns_data = d['columns']
    record.rows_data    = d['rows']
    nomor_ba = d['nomor_ba']
    if not record.pk and not record.created_by_id:
        record.created_by = request.user
    record.save()

    # Eviden — hapus yang ditandai (edit) lalu tambah yang baru
    delete_ids = request.POST.getlist('delete_eviden[]')
    if delete_ids:
        import os as _os
        for ev_id in delete_ids:
            try:
                ev = BeritaAcaraEviden.objects.get(pk=ev_id, ba=record)
                if ev.gambar and _os.path.exists(ev.gambar.path):
                    _os.remove(ev.gambar.path)
                ev.delete()
            except Exception:
                pass
    new_files    = request.FILES.getlist('eviden')
    new_captions = request.POST.getlist('eviden_catatan[]')
    start = record.evidens.count()
    # objects.create() tidak menjalankan validasi ImageField, jadi file apa
    # pun (termasuk .exe) dulu tersimpan dengan ekstensi aslinya. forms.ImageField
    # memeriksa ekstensi DAN membuka isinya dengan Pillow.
    from django import forms as _forms
    from django.contrib import messages as _messages
    from django.core.exceptions import ValidationError as _VE
    pemeriksa = _forms.ImageField()
    urutan = start
    for i, f in enumerate(new_files):
        try:
            pemeriksa.clean(f)
        except _VE:
            _messages.warning(
                request,
                f'Eviden "{f.name}" dilewati: bukan file gambar yang valid (JPG/PNG).',
            )
            continue
        f.seek(0)
        cap = new_captions[i] if i < len(new_captions) else ''
        BeritaAcaraEviden.objects.create(ba=record, gambar=f, catatan=cap, urutan=urutan)
        urutan += 1
    return nomor_ba


def _pdf_unavailable_response(exc):
    """Respons ramah saat WeasyPrint gagal dipakai — bukan traceback mentah.

    Dua penyebab yang ditangani:
    - ImportError → paket weasyprint belum terpasang
    - OSError     → paket ada, tapi pustaka sistemnya tidak bisa dimuat
                    (di Windows: GTK3 runtime belum terpasang / tidak di PATH)
    Detail teknis hanya ditampilkan saat DEBUG agar tidak bocor ke pengguna."""
    from django.conf import settings as _settings
    from django.utils.html import escape as _escape
    pesan = (
        '<div style="font-family:system-ui,sans-serif;padding:24px;color:#334155;">'
        '<h3 style="margin:0 0 8px;font-size:16px;">Ekspor PDF belum tersedia</h3>'
        '<p style="margin:0;font-size:13px;">Pustaka <strong>WeasyPrint</strong> atau '
        'komponen sistemnya (GTK/Pango) belum terpasang dengan benar di server ini. '
        'Hubungi admin aplikasi.</p>'
    )
    if _settings.DEBUG:
        pesan += (f'<pre style="margin-top:12px;font-size:11px;color:#64748b;'
                  f'white-space:pre-wrap;">{_escape(str(exc))}</pre>')
    pesan += '</div>'
    return HttpResponse(pesan, status=500, content_type='text/html; charset=utf-8')


def _render_ba_pdf(template_name, ctx, filename):
    from django.template.loader import render_to_string
    try:
        import weasyprint
        html = render_to_string(template_name, ctx)
        pdf  = weasyprint.HTML(string=html).write_pdf()
        resp = HttpResponse(pdf, content_type='application/pdf')
        resp['Content-Disposition'] = f'attachment; filename="{filename}"'
        return resp
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)


def _format_tanggal(tanggal_str):
    """Convert '2026-04-15' → '15 April 2026' (locale-independent)."""
    try:
        from datetime import datetime
        d = datetime.strptime(tanggal_str, '%Y-%m-%d')
        return f'{d.day} {_BULAN_ID_FULL[d.month - 1]} {d.year}'
    except (ValueError, IndexError):
        return tanggal_str

def _format_tanggal_dmy(tanggal_str):
    """Convert '2026-04-15' -> '15-04-2026'."""
    try:
        from datetime import datetime
        d = datetime.strptime((tanggal_str or '').strip(), '%Y-%m-%d')
        return d.strftime('%d-%m-%Y')
    except (ValueError, TypeError, AttributeError):
        return tanggal_str


def _ba_device_context():
    """Shared GET context: full device list + filter options."""
    devices = Device.objects.filter(
        is_deleted=False
    ).select_related('jenis').order_by('jenis__name', 'nama')

    jenis_list = list(
        DeviceType.objects.values_list('name', flat=True).order_by('name')
    )
    lokasi_list = list(
        Device.objects.filter(is_deleted=False)
        .exclude(lokasi='').values_list('lokasi', flat=True)
        .distinct().order_by('lokasi')
    )
    return devices, jenis_list, lokasi_list


@login_required
def ba_device_search(request):
    """Pencarian perangkat untuk autocomplete sel editor BA (JSON)."""
    from django.http import JsonResponse as _JsonResponse
    q = request.GET.get('q', '').strip()
    qs = Device.objects.filter(is_deleted=False).select_related('jenis')
    if q:
        qs = qs.filter(
            Q(nama__icontains=q) | Q(lokasi__icontains=q) | Q(serial_number__icontains=q)
        )
    qs = qs.order_by('nama')[:15]
    results = [{
        'nama':          d.nama,
        'jenis':         d.jenis.name if d.jenis else '',
        'serial_number': d.serial_number or '',
        'lokasi':        d.lokasi or '',
        'merk':          d.merk or '',
    } for d in qs]
    return _JsonResponse({'results': results})


def _ba_extra_ctx(tanggal, nomor_ba):
    """Hitung hari, bulan-tahun, tahun, dan nama file dari tanggal & nomor BA."""
    import re as _re
    from datetime import datetime as _dt
    HARI_ID = ['Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu']
    try:
        d = _dt.strptime(tanggal, '%Y-%m-%d')
        tahun              = str(d.year)
        hari_display       = HARI_ID[d.weekday()]
        bulan_tahun_display = f'{_BULAN_ID_FULL[d.month - 1]} {d.year}'
    except (ValueError, IndexError):
        tahun = tanggal[:4] if tanggal else ''
        hari_display        = ''
        bulan_tahun_display = tanggal
    nomor_clean = _re.sub(r'[^\w]', '', nomor_ba) if nomor_ba else 'export'
    fname_base  = f'{nomor_clean}.BAPFASOPUP2BS-MKS{tahun}'
    return tahun, hari_display, bulan_tahun_display, fname_base


def _save_ba_record(jenis, nomor_ba, tanggal_str, pelaksana, nip, jabatan, catatan, rows, eviden_files, eviden_captions, user):
    """Simpan record BA + eviden ke database."""
    from datetime import datetime as _dt
    try:
        tanggal_date = _dt.strptime(tanggal_str, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        tanggal_date = None
    try:
        rec = BeritaAcaraRecord.objects.create(
            jenis=jenis,
            nomor_ba=nomor_ba,
            tanggal=tanggal_date,
            pelaksana=pelaksana,
            nip=nip,
            jabatan=jabatan,
            catatan=catatan,
            rows_data=rows,
            created_by=user,
        )
        for i, f in enumerate(eviden_files):
            try:
                f.seek(0)
            except Exception:
                pass
            catatan_ev = eviden_captions[i] if i < len(eviden_captions) else ''
            BeritaAcaraEviden.objects.create(ba=rec, gambar=f, catatan=catatan_ev, urutan=i)
    except Exception:
        pass  # jangan gagalkan export PDF jika penyimpanan error


def _ba_sort_key(rec):
    """Urutkan BA berdasarkan tahun & nomor urut pada nomor_ba (format
    '<nomor>.BA/FASOP/UP2BS-MKS/<tahun>'), bukan tanggal dibuat — sehingga BA
    yang di-input belakangan tapi bernomor/tahun lebih kecil tetap urut benar.

    BA yang BELUM bernomor selalu di paling atas (elemen pertama tuple).
    Sebelumnya nomornya jatuh ke -1 dan, karena daftarnya diurutkan menurun,
    justru terlempar ke dasar daftar — BA yang terbit otomatis dari form
    corrective jadi terkubur di bawah ratusan BA lama dan terbaca seperti
    "tidak masuk daftar". Padahal justru inilah yang paling perlu ditindak.
    """
    import re as _re_sort
    nomor_ba = (rec.nomor_ba or '').strip()
    m_tahun = _re_sort.search(r'(\d{4})\s*$', nomor_ba)
    tahun = int(m_tahun.group(1)) if m_tahun else (rec.tanggal.year if rec.tanggal else 0)
    m_nomor = _re_sort.match(r'^\s*(\d+)', nomor_ba)
    nomor = int(m_nomor.group(1)) if m_nomor else -1
    return (0 if nomor_ba else 1, tahun, nomor, rec.created_at)


@login_required
def ba_list(request):
    from django.contrib.auth import get_user_model as _get_user_model
    records_qs = (
        BeritaAcaraRecord.objects
        .select_related('created_by', 'ttd_req_to', 'ttd_engineer', 'ttd_am')
        .prefetch_related('evidens')
    )
    _User = _get_user_model()
    engineers = (
        _User.objects
        .filter(profile__role='technician', is_active=True)
        .select_related('profile')
        .order_by('profile__display_name', 'first_name')
    )
    # Role flags untuk template — lebih aman dari property chain
    try:
        user_role = request.user.profile.role
    except Exception:
        user_role = ''
    is_am         = request.user.is_superuser or (user_role == 'asisten_manager')
    is_technician = user_role == 'technician'
    # BA yang menunggu TTD dari user ini (engineer)
    pending_ttd_saya = records_qs.filter(
        ttd_status='menunggu_engineer', ttd_req_to=request.user
    ).count() if is_technician else 0
    # BA yang menunggu TTD AM
    pending_ttd_am = records_qs.filter(ttd_status='signed_engineer').count() if is_am else 0
    # BA yang terbit otomatis dari form corrective belum punya nomor — nomornya
    # mengikuti agenda kantor, jadi harus ada yang melengkapinya.
    belum_bernomor = records_qs.filter(nomor_ba='', ttd_status='draft').count()
    records = sorted(records_qs, key=_ba_sort_key, reverse=True)
    return render(request, 'maintenance/ba_list.html', {
        'records':          records,
        'engineers':        engineers,
        'is_am':            is_am,
        'is_technician':    is_technician,
        'pending_ttd_saya': pending_ttd_saya,
        'pending_ttd_am':   pending_ttd_am,
        'belum_bernomor':   belum_bernomor,
    })


@login_required
def ba_request_sign(request, pk):
    from django.contrib import messages as dj_messages
    from django.contrib.auth import get_user_model as _gum
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)
    if not (request.user.is_superuser or record.created_by == request.user):
        dj_messages.error(request, 'Tidak memiliki izin.')
        return redirect('ba_list')
    if request.method == 'POST':
        eng_id = request.POST.get('engineer_id')
        try:
            eng = _gum().objects.select_related('profile').get(
                pk=eng_id, profile__role='technician', is_active=True)
            # Hanya dari draft. Diminta ulang pada BA yang sudah ditandatangani,
            # statusnya mundur sementara TTD lamanya tetap ikut tercetak.
            if not (BeritaAcaraRecord.objects.filter(pk=pk, ttd_status='draft')
                    .update(ttd_req_to=eng, ttd_status='menunggu_engineer')):
                dj_messages.error(
                    request, 'BA ini sudah dalam proses TTD atau sudah selesai.')
                return redirect('ba_list')
            _audit_ba(request, 'status', record,
                      f'Minta TTD ke {eng.get_full_name() or eng.username}')
            eng_name = eng.profile.get_display_name() if hasattr(eng, 'profile') else eng.get_full_name() or eng.username
            dj_messages.success(request, f'Permintaan TTD dikirim ke {eng_name}.')
            # Kirim notifikasi ke engineer
            try:
                from notifikasi.views import notif_ke_user
                ba_url = '/maintenance/ba/'
                notif_ke_user(
                    user   = eng,
                    tipe   = 'ba_ttd_engineer',
                    judul  = f'Permintaan TTD Berita Acara',
                    pesan  = (
                        f'Anda diminta menandatangani Berita Acara '
                        f'{record.get_jenis_display()} — {record.nomor_ba or "(tanpa nomor)"}. '
                        f'Silakan buka halaman Berita Acara untuk menandatangani.'
                    ),
                    level  = 'info',
                    url    = ba_url,
                )
            except Exception:
                pass
        except Exception:
            dj_messages.error(request, 'Engineer tidak valid.')
    return redirect('ba_list')


@login_required
@require_POST
def ba_cancel_request(request, pk):
    """Tarik kembali permintaan TTD: menunggu_engineer → draft.

    Satu-satunya jalan keluar kalau salah memilih engineer atau isinya masih
    perlu diperbaiki. Hanya selama belum ada TTD.
    """
    from django.contrib import messages as dj_messages
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)
    if not (request.user.is_superuser or record.created_by == request.user):
        dj_messages.error(request, 'Tidak memiliki izin.')
        return redirect('ba_list')
    ditarik = (
        BeritaAcaraRecord.objects
        .filter(pk=pk, ttd_status='menunggu_engineer',
                ttd_engineer__isnull=True, ttd_am__isnull=True)
        .update(ttd_status='draft', ttd_req_to=None)
    )
    if ditarik:
        _audit_ba(request, 'status', record, 'Permintaan TTD dibatalkan')
        dj_messages.success(request, 'Permintaan TTD dibatalkan. BA kembali menjadi draft.')
    else:
        dj_messages.error(request, 'Permintaan TTD tidak bisa dibatalkan lagi.')
    return redirect('ba_list')


@login_required
def ba_sign_engineer(request, pk):
    from django.contrib import messages as dj_messages
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)
    # Hanya engineer yang diminta yang boleh TTD
    try:
        user_role = request.user.profile.role
    except Exception:
        user_role = ''
    if user_role not in ('technician',) and not request.user.is_superuser:
        dj_messages.error(request, 'Hanya Engineer / Teknisi yang dapat menandatangani bagian ini.')
        return redirect('ba_list')
    if record.ttd_status != 'menunggu_engineer' or record.ttd_req_to_id != request.user.pk:
        dj_messages.error(request, 'Anda tidak dapat menandatangani BA ini.')
        return redirect('ba_list')
    if request.method == 'POST':
        # UPDATE bersyarat: pembuatnya bisa saja membatalkan permintaan ini
        # sesudah status di atas dibaca.
        if not (BeritaAcaraRecord.objects
                .filter(pk=pk, ttd_status='menunggu_engineer', ttd_req_to=request.user)
                .update(ttd_engineer=request.user, ttd_engineer_at=dj_timezone.now(),
                        ttd_status='signed_engineer')):
            dj_messages.error(request, 'Anda tidak dapat menandatangani BA ini.')
            return redirect('ba_list')
        _audit_ba(request, 'sign', record, 'TTD Engineer')
        dj_messages.success(request, 'Berita Acara berhasil Anda tandatangani.')
        # Kirim notifikasi ke semua AM bahwa BA siap TTD AM
        try:
            from notifikasi.views import notif_ke_am
            eng_name = request.user.profile.get_display_name() if hasattr(request.user, 'profile') else request.user.get_full_name() or request.user.username
            notif_ke_am(
                tipe  = 'ba_ttd_am',
                judul = f'Berita Acara Siap TTD AM',
                pesan = (
                    f'Engineer {eng_name} telah menandatangani Berita Acara '
                    f'{record.get_jenis_display()} — {record.nomor_ba or "(tanpa nomor)"}. '
                    f'BA ini menunggu tanda tangan Asisten Manager.'
                ),
                level = 'info',
                url   = '/maintenance/ba/',
            )
        except Exception:
            pass
    return redirect('ba_list')


@login_required
def ba_sign_am(request, pk):
    from django.contrib import messages as dj_messages
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)
    try:
        is_am = request.user.profile.is_asisten_manager
    except Exception:
        is_am = False
    if not (request.user.is_superuser or is_am):
        dj_messages.error(request, 'Hanya Asisten Manager yang dapat menandatangani sebagai AM.')
        return redirect('ba_list')
    if record.ttd_status != 'signed_engineer':
        dj_messages.error(request, 'BA belum ditandatangani oleh engineer.')
        return redirect('ba_list')
    if request.method == 'POST':
        if not (BeritaAcaraRecord.objects
                .filter(pk=pk, ttd_status='signed_engineer')
                .update(ttd_am=request.user, ttd_am_at=dj_timezone.now(),
                        ttd_status='signed_am')):
            dj_messages.error(request, 'BA ini sudah ditandatangani Asisten Manager lain.')
            return redirect('ba_list')
        _audit_ba(request, 'sign', record, 'TTD AM')
        dj_messages.success(request, 'Berita Acara berhasil ditandatangani sebagai AM.')
    return redirect('ba_list')


@login_required
def ba_export(request, pk):
    import re as _re2
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)

    if record.file_upload:
        import os as _os
        from django.http import FileResponse
        return FileResponse(
            record.file_upload.open('rb'),
            as_attachment=True,
            filename=_os.path.basename(record.file_upload.name),
        )

    import base64 as _b64
    eviden_list = []
    for ev in record.evidens.all():
        if ev.gambar:
            try:
                with open(ev.gambar.path, 'rb') as f:
                    data = f.read()
                name = ev.gambar.name.lower()
                if name.endswith('.png'):
                    mime = 'image/png'
                elif name.endswith('.gif'):
                    mime = 'image/gif'
                else:
                    mime = 'image/jpeg'
                eviden_list.append({'b64': _b64.b64encode(data).decode(), 'mime': mime, 'catatan': ev.catatan})
            except Exception:
                pass

    HARI_ID = ['Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu']
    d = record.tanggal
    hari_display        = HARI_ID[d.weekday()]
    tanggal_display     = f'{d.day} {_BULAN_ID_FULL[d.month - 1]} {d.year}'
    bulan_tahun_display = f'{_BULAN_ID_FULL[d.month - 1]} {d.year}'

    ctx = {
        'logo_b64':             _load_logo_b64(),
        'nomor_ba':             record.nomor_ba,
        'tanggal_display':      tanggal_display,
        'hari_display':         hari_display,
        'bulan_tahun_display':  bulan_tahun_display,
        'pelaksana':            record.pelaksana,
        'nip':                  record.nip,
        'jabatan':              record.jabatan,
        'catatan':              record.catatan,
        'rows':                 record.rows_data,
        'eviden_list':          eviden_list,
        **_ba_ttd_ctx(record),
    }
    template, extra = _ba_pdf_template_ctx(record)
    ctx.update(extra)
    nomor_clean = _re2.sub(r'[^\w]', '', record.nomor_ba) if record.nomor_ba else 'export'
    return _render_ba_pdf(template, ctx, f'{nomor_clean}.pdf')


def _ba_editor_context(record, mode):
    """Context bersama untuk template editor gabungan (create & edit)."""
    import json as _json
    if record is not None and record.pk:
        columns = _ba_columns_for(record)
        rows_cells = [r['cells'] for r in _ba_rows_as_cells(record, columns)]
        tanggal_str  = record.tanggal.isoformat() if record.tanggal else date.today().isoformat()
        nomor_prefix = record.nomor_ba.split('.BA/')[0] if record.nomor_ba else ''
        existing_evidens = record.evidens.all().order_by('urutan')
        jenis_current      = record.jenis
        jenis_lain_current = record.jenis_lain
        catatan            = record.catatan
    else:
        columns, rows_cells = [], []
        tanggal_str  = date.today().isoformat()
        nomor_prefix = ''
        existing_evidens = []
        jenis_current      = 'pemasangan'
        jenis_lain_current = ''
        catatan            = ''
    from fasop.hashids_helper import encode as _enc
    lokasi_list = list(
        Device.objects.filter(is_deleted=False)
        .exclude(lokasi='').exclude(lokasi__isnull=True)
        .values_list('lokasi', flat=True).distinct().order_by('lokasi')
    )
    return {
        'mode':                  mode,
        'record':                record,
        'record_hid':            _enc(record.pk) if (record and record.pk) else '',
        'jenis_choices':         BeritaAcaraRecord.JENIS_CHOICES,
        'jenis_current':         jenis_current,
        'jenis_lain_current':    jenis_lain_current,
        'catatan':               catatan,
        'default_columns_json':  _ba_default_columns_json(),
        'columns_json':          _json.dumps(columns, ensure_ascii=False),
        'rows_json':             _json.dumps(rows_cells, ensure_ascii=False),
        'lokasi_json':           _json.dumps(lokasi_list, ensure_ascii=False),
        'existing_evidens':      existing_evidens,
        'tanggal_str':           tanggal_str,
        'nomor_prefix':          nomor_prefix,
    }


def _audit_ba(request, aksi, record, detail='', pk=None):
    """Catat aksi Berita Acara ke audit log. `pk` untuk baris yang sudah dihapus."""
    _audit(request, aksi, 'maintenance', 'Berita Acara', pk or record.pk,
           f'{record.kategori_display} — {record.nomor_ba or "(tanpa nomor)"}', detail)


@login_required
def ba_create(request):
    from django.contrib import messages as dj_messages
    if request.method == 'POST':
        record = BeritaAcaraRecord(created_by=request.user, ttd_status='draft')
        nomor_ba = _ba_apply_editor(request, record)
        _audit_ba(request, 'create', record)
        dj_messages.success(
            request,
            f'Berita Acara "{nomor_ba or "(tanpa nomor)"}" disimpan sebagai draft.'
        )
        if request.POST.get('action') == 'preview':
            return redirect('ba_preview', pk=record.pk)
        return redirect('ba_list')

    return render(request, 'maintenance/ba_editor.html', _ba_editor_context(None, 'create'))


@login_required
def ba_edit(request, pk):
    from django.contrib import messages as dj_messages
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)

    if not (request.user.is_superuser or record.created_by == request.user):
        dj_messages.error(request, 'Tidak memiliki izin untuk mengedit BA ini.')
        return redirect('ba_list')
    if record.ttd_status != 'draft':
        dj_messages.error(request, 'BA sudah dalam proses TTD dan tidak dapat diedit.')
        return redirect('ba_list')

    if request.method == 'POST':
        nomor_ba = _ba_apply_editor(request, record)
        _audit_ba(request, 'update', record)
        dj_messages.success(request, f'BA "{nomor_ba or "(tanpa nomor)"}" berhasil diperbarui.')
        if request.POST.get('action') == 'preview':
            return redirect('ba_preview', pk=record.pk)
        return redirect('ba_list')

    return render(request, 'maintenance/ba_editor.html', _ba_editor_context(record, 'edit'))


@login_required
@xframe_options_sameorigin   # ditampilkan dalam <iframe> panel editor; DENY (default) memblokirnya
def ba_preview_live(request):
    """Render PDF dari isi form editor tanpa menyimpan — untuk panel preview.

    Dipakai oleh panel kanan editor: form di-POST ke sini dengan target iframe,
    sehingga user melihat hasil akhirnya sebelum memutuskan menyimpan."""
    if request.method != 'POST':
        return HttpResponse('Preview hanya menerima POST.', status=405)

    import base64 as _b64
    d = _ba_parse_editor_post(request)

    # Record sementara (TIDAK disimpan) supaya helper PDF yang sudah ada bisa dipakai
    record = BeritaAcaraRecord(
        jenis=d['jenis'], jenis_lain=d['jenis_lain'], nomor_ba=d['nomor_ba'],
        tanggal=d['tanggal'], pelaksana=d['pelaksana'], nip=d['nip'],
        jabatan=d['jabatan'], catatan=d['catatan'],
        columns_data=d['columns'], rows_data=d['rows'],
    )

    # Eviden: yang sudah tersimpan (saat edit, kecuali yang ditandai hapus) + upload baru
    eviden_list = []
    hid = request.POST.get('record_hid', '').strip()
    if hid:
        pk = _hashid_decode(hid)
        if pk:
            deleted = set(request.POST.getlist('delete_eviden[]'))
            existing = BeritaAcaraRecord.objects.filter(pk=pk).first()
            # Syarat yang sama dengan ba_edit: record_hid datang dari POST, jadi
            # tanpa ini siapa pun bisa menunjuk BA orang lain.
            if existing and not (
                    existing.ttd_status == 'draft'
                    and (request.user.is_superuser or existing.created_by == request.user)):
                return HttpResponse('Tidak memiliki izin untuk BA ini.', status=403)
            if existing:
                # TTD TIDAK PERNAH ikut ke pratinjau: isinya masih datang dari
                # form dan belum ditandatangani siapa pun. Menyalin TTD di sini
                # berarti mencetak dokumen karangan dengan tanda tangan asli.
                for ev in existing.evidens.all():
                    if str(ev.pk) in deleted or not ev.gambar:
                        continue
                    try:
                        with open(ev.gambar.path, 'rb') as f:
                            eviden_list.append({
                                'b64': _b64.b64encode(f.read()).decode(),
                                'mime': _ba_guess_mime(ev.gambar.name),
                                'catatan': ev.catatan,
                            })
                    except Exception:
                        pass

    new_captions = request.POST.getlist('eviden_catatan[]')
    for i, f in enumerate(request.FILES.getlist('eviden')):
        try:
            f.seek(0)
            eviden_list.append({
                'b64': _b64.b64encode(f.read()).decode(),
                'mime': _ba_guess_mime(getattr(f, 'name', '')),
                'catatan': new_captions[i] if i < len(new_captions) else '',
            })
        except Exception:
            pass

    dt = record.tanggal
    HARI_ID = ['Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu']
    ctx = {
        'logo_b64':            _load_logo_b64(),
        'nomor_ba':            record.nomor_ba,
        'tanggal_display':     f'{dt.day} {_BULAN_ID_FULL[dt.month - 1]} {dt.year}',
        'hari_display':        HARI_ID[dt.weekday()],
        'bulan_tahun_display': f'{_BULAN_ID_FULL[dt.month - 1]} {dt.year}',
        'pelaksana':           record.pelaksana,
        'nip':                 record.nip,
        'jabatan':             record.jabatan,
        'catatan':             record.catatan,
        'rows':                record.rows_data,
        'eviden_list':         eviden_list,
        **_ba_ttd_ctx(record),
    }
    template, extra = _ba_pdf_template_ctx(record)
    ctx.update(extra)

    from django.template.loader import render_to_string
    try:
        import weasyprint
        pdf = weasyprint.HTML(string=render_to_string(template, ctx)).write_pdf()
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = 'inline; filename="preview.pdf"'
    resp['Cache-Control'] = 'no-store'
    return resp


@login_required
def ba_delete(request, pk):
    from django.contrib import messages as dj_messages
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)
    if not (request.user.is_superuser or record.created_by == request.user):
        dj_messages.error(request, 'Anda tidak memiliki izin untuk menghapus BA ini.')
        return redirect('ba_list')
    # Penghapusannya permanen, jadi dokumen yang sudah ditandatangani hanya
    # boleh dihapus superuser (aturan hard delete FASOP).
    if record.punya_ttd and not request.user.is_superuser:
        dj_messages.error(
            request, 'BA yang sudah ditandatangani hanya bisa dihapus Administrator.')
        return redirect('ba_list')
    if request.method == 'POST':
        for ev in record.evidens.all():
            if ev.gambar:
                try:
                    import os as _os
                    if _os.path.exists(ev.gambar.path):
                        _os.remove(ev.gambar.path)
                except Exception:
                    pass
        pk_lama, berkas = record.pk, record.file_upload.name if record.file_upload else ''
        record.delete()
        _audit_ba(request, 'delete', record, pk=pk_lama,
                  detail=f'Status TTD: {record.get_ttd_status_display()}'
                         + (f' | Berkas di server: {berkas}' if berkas else ''))
        dj_messages.success(request, 'Data BA berhasil dihapus.')
    return redirect('ba_list')


@login_required
def ba_preview(request, pk):
    import re as _re2
    record = get_object_or_404(BeritaAcaraRecord, pk=pk)

    if record.file_upload:
        from django.http import FileResponse
        # Hanya PDF yang boleh tampil inline. Berkas lain — termasuk yang
        # terlanjur terunggah sebelum ekstensi ditegakkan (.html, .svg, .exe)
        # — dipaksa jadi unduhan supaya tidak pernah dirender browser dari
        # origin FASOP.
        nama = os.path.basename(record.file_upload.name)
        if nama.lower().endswith('.pdf'):
            return FileResponse(record.file_upload.open('rb'), content_type='application/pdf')
        return FileResponse(record.file_upload.open('rb'), as_attachment=True, filename=nama)

    import base64 as _b64
    eviden_list = []
    for ev in record.evidens.all():
        if ev.gambar:
            try:
                with open(ev.gambar.path, 'rb') as f:
                    data = f.read()
                name = ev.gambar.name.lower()
                if name.endswith('.png'):
                    mime = 'image/png'
                elif name.endswith('.gif'):
                    mime = 'image/gif'
                else:
                    mime = 'image/jpeg'
                eviden_list.append({'b64': _b64.b64encode(data).decode(), 'mime': mime, 'catatan': ev.catatan})
            except Exception:
                pass

    HARI_ID = ['Senin', 'Selasa', 'Rabu', 'Kamis', 'Jumat', 'Sabtu', 'Minggu']
    d = record.tanggal
    hari_display        = HARI_ID[d.weekday()]
    tanggal_display     = f'{d.day} {_BULAN_ID_FULL[d.month - 1]} {d.year}'
    bulan_tahun_display = f'{_BULAN_ID_FULL[d.month - 1]} {d.year}'

    ctx = {
        'logo_b64':             _load_logo_b64(),
        'nomor_ba':             record.nomor_ba,
        'tanggal_display':      tanggal_display,
        'hari_display':         hari_display,
        'bulan_tahun_display':  bulan_tahun_display,
        'pelaksana':            record.pelaksana,
        'nip':                  record.nip,
        'jabatan':              record.jabatan,
        'catatan':              record.catatan,
        'rows':                 record.rows_data,
        'eviden_list':          eviden_list,
        **_ba_ttd_ctx(record),
    }
    template, extra = _ba_pdf_template_ctx(record)
    ctx.update(extra)
    from django.template.loader import render_to_string
    try:
        import weasyprint
        html = render_to_string(template, ctx)
        pdf  = weasyprint.HTML(string=html).write_pdf()
        nomor_clean = _re2.sub(r'[^\w]', '', record.nomor_ba) if record.nomor_ba else 'preview'
        resp = HttpResponse(pdf, content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="{nomor_clean}.pdf"'
        return resp
    except (ImportError, OSError) as _e:
        return _pdf_unavailable_response(_e)


@login_required
def ba_pemasangan(request):
    devices, jenis_list, lokasi_list = _ba_device_context()

    if request.method == 'POST':
        nomor_input     = request.POST.get('nomor_ba', '').strip()
        tanggal         = request.POST.get('tanggal', '').strip()
        pelaksana       = request.POST.get('pelaksana', '').strip()
        nip             = request.POST.get('nip', '').strip()
        jabatan         = request.POST.get('jabatan', '').strip()
        catatan         = request.POST.get('catatan', '').strip()
        device_ids       = request.POST.getlist('device_ids[]')
        komponen_labels  = request.POST.getlist('komponen_label[]')
        lokasi_tujuan    = request.POST.getlist('lokasi_tujuan[]')
        keterangan_list  = request.POST.getlist('keterangan[]')

        dev_map = {
            str(d.pk): d
            for d in Device.objects.select_related('jenis').filter(pk__in=device_ids)
        }
        rows = []
        for i, did in enumerate(device_ids):
            dev = dev_map.get(did)
            if not dev:
                continue
            rows.append({
                'no':            i + 1,
                'nama':          dev.nama,
                'jenis':         dev.jenis.name if dev.jenis else '-',
                'serial_number': dev.serial_number or '-',
                'komponen':      komponen_labels[i] if i < len(komponen_labels) else '',
                'lokasi_tujuan': lokasi_tujuan[i] if i < len(lokasi_tujuan) else (dev.lokasi or '-'),
                'keterangan':    keterangan_list[i] if i < len(keterangan_list) else '',
            })

        tahun, hari, bulan_tahun, fname_base = _ba_extra_ctx(tanggal, nomor_input)
        nomor_ba = f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else ''
        import base64 as _b64
        eviden_files    = request.FILES.getlist('eviden')
        eviden_captions = request.POST.getlist('eviden_catatan[]')
        _save_ba_record('pemasangan', nomor_ba, tanggal, pelaksana, nip, jabatan, catatan, rows, eviden_files, eviden_captions, request.user)
        from django.contrib import messages as _msg
        _msg.success(request, f'Berita Acara Pemasangan "{nomor_ba}" berhasil dibuat.')
        return redirect('ba_list')

    return render(request, 'maintenance/ba_pemasangan.html', {
        'devices':     devices,
        'jenis_list':  jenis_list,
        'lokasi_list': lokasi_list,
        'today':       date.today().isoformat(),
    })


@login_required
def ba_pembongkaran(request):
    devices, jenis_list, lokasi_list = _ba_device_context()

    if request.method == 'POST':
        nomor_input     = request.POST.get('nomor_ba', '').strip()
        tanggal         = request.POST.get('tanggal', '').strip()
        pelaksana       = request.POST.get('pelaksana', '').strip()
        nip             = request.POST.get('nip', '').strip()
        jabatan         = request.POST.get('jabatan', '').strip()
        catatan         = request.POST.get('catatan', '').strip()
        device_ids       = request.POST.getlist('device_ids[]')
        komponen_labels  = request.POST.getlist('komponen_label[]')
        keterangan_list  = request.POST.getlist('keterangan[]')

        dev_map = {
            str(d.pk): d
            for d in Device.objects.select_related('jenis').filter(pk__in=device_ids)
        }
        rows = []
        for i, did in enumerate(device_ids):
            dev = dev_map.get(did)
            if not dev:
                continue
            rows.append({
                'no':            i + 1,
                'nama':          dev.nama,
                'jenis':         dev.jenis.name if dev.jenis else '-',
                'serial_number': dev.serial_number or '-',
                'komponen':      komponen_labels[i] if i < len(komponen_labels) else '',
                'lokasi_asal':   dev.lokasi or '-',
                'keterangan':    keterangan_list[i] if i < len(keterangan_list) else '',
            })

        tahun, hari, bulan_tahun, fname_base = _ba_extra_ctx(tanggal, nomor_input)
        nomor_ba = f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else ''
        import base64 as _b64
        eviden_files    = request.FILES.getlist('eviden')
        eviden_captions = request.POST.getlist('eviden_catatan[]')
        _save_ba_record('pembongkaran', nomor_ba, tanggal, pelaksana, nip, jabatan, catatan, rows, eviden_files, eviden_captions, request.user)
        from django.contrib import messages as _msg
        _msg.success(request, f'Berita Acara Pembongkaran "{nomor_ba}" berhasil dibuat.')
        return redirect('ba_list')

    return render(request, 'maintenance/ba_pembongkaran.html', {
        'devices':     devices,
        'jenis_list':  jenis_list,
        'lokasi_list': lokasi_list,
        'today':       date.today().isoformat(),
    })


@login_required
def ba_penggantian(request):
    devices, jenis_list, lokasi_list = _ba_device_context()

    if request.method == 'POST':
        nomor_input     = request.POST.get('nomor_ba', '').strip()
        tanggal         = request.POST.get('tanggal', '').strip()
        pelaksana       = request.POST.get('pelaksana', '').strip()
        nip             = request.POST.get('nip', '').strip()
        jabatan         = request.POST.get('jabatan', '').strip()
        catatan         = request.POST.get('catatan', '').strip()
        device_ids      = request.POST.getlist('device_ids[]')
        komponen_lama   = request.POST.getlist('komponen_lama[]')
        komponen_baru   = request.POST.getlist('komponen_baru[]')
        keterangan_list = request.POST.getlist('keterangan[]')

        dev_map = {
            str(d.pk): d
            for d in Device.objects.select_related('jenis').filter(pk__in=device_ids)
        }
        rows = []
        for i, did in enumerate(device_ids):
            dev = dev_map.get(did)
            if not dev:
                continue
            rows.append({
                'no':            i + 1,
                'nama':          dev.nama,
                'jenis':         dev.jenis.name if dev.jenis else '-',
                'komponen_lama': komponen_lama[i] if i < len(komponen_lama) else '',
                'komponen_baru': komponen_baru[i] if i < len(komponen_baru) else '',
                'keterangan':    keterangan_list[i] if i < len(keterangan_list) else '',
            })

        tahun, hari, bulan_tahun, fname_base = _ba_extra_ctx(tanggal, nomor_input)
        nomor_ba = f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else ''
        import base64 as _b64
        eviden_files    = request.FILES.getlist('eviden')
        eviden_captions = request.POST.getlist('eviden_catatan[]')
        _save_ba_record('penggantian', nomor_ba, tanggal, pelaksana, nip, jabatan, catatan, rows, eviden_files, eviden_captions, request.user)
        from django.contrib import messages as _msg
        _msg.success(request, f'Berita Acara Penggantian "{nomor_ba}" berhasil dibuat.')
        return redirect('ba_list')

    return render(request, 'maintenance/ba_penggantian.html', {
        'devices':     devices,
        'jenis_list':  jenis_list,
        'lokasi_list': lokasi_list,
        'today':       date.today().isoformat(),
    })


@login_required
def ba_gangguan(request):
    if request.method == 'POST':
        nomor_input        = request.POST.get('nomor_ba', '').strip()
        tanggal            = request.POST.get('tanggal', '').strip()
        pelaksana          = request.POST.get('pelaksana', '').strip()
        nip                = request.POST.get('nip', '').strip()
        jabatan            = request.POST.get('jabatan', '').strip()
        catatan            = request.POST.get('catatan', '').strip()
        lokasi_list        = request.POST.getlist('lokasi[]')
        tgl_gangguan_list  = request.POST.getlist('tanggal_gangguan[]')
        tgl_perbaikan_list = request.POST.getlist('tanggal_perbaikan[]')
        peralatan_list     = request.POST.getlist('peralatan[]')
        tipe_list          = request.POST.getlist('tipe[]')
        serial_list        = request.POST.getlist('serial_number[]')
        komponen_list      = request.POST.getlist('komponen[]')
        merk_tipe_list     = request.POST.getlist('merk_tipe[]')
        indikasi_list      = request.POST.getlist('indikasi_gangguan[]')
        keterangan_list    = request.POST.getlist('keterangan[]')

        rows = []
        for i, lok in enumerate(lokasi_list):
            rows.append({
                'no':                i + 1,
                'lokasi':            lok,
                'tanggal_gangguan':  _format_tanggal_dmy(tgl_gangguan_list[i])  if i < len(tgl_gangguan_list)  else '',
                'tanggal_perbaikan': _format_tanggal_dmy(tgl_perbaikan_list[i]) if i < len(tgl_perbaikan_list) else '',
                'peralatan':         peralatan_list[i]     if i < len(peralatan_list)     else '',
                'tipe':              tipe_list[i]          if i < len(tipe_list)          else '',
                'serial_number':     serial_list[i]        if i < len(serial_list)        else '',
                'komponen':          komponen_list[i]      if i < len(komponen_list)      else '',
                'merk_tipe':         merk_tipe_list[i]     if i < len(merk_tipe_list)     else '',
                'indikasi_gangguan': indikasi_list[i]      if i < len(indikasi_list)      else '',
                'keterangan':        keterangan_list[i]    if i < len(keterangan_list)    else '',
            })

        tahun, hari, bulan_tahun, fname_base = _ba_extra_ctx(tanggal, nomor_input)
        nomor_ba        = f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else ''
        eviden_files    = request.FILES.getlist('eviden')
        eviden_captions = request.POST.getlist('eviden_catatan[]')
        _save_ba_record('gangguan', nomor_ba, tanggal, pelaksana, nip, jabatan, catatan, rows, eviden_files, eviden_captions, request.user)
        from django.contrib import messages as _msg
        _msg.success(request, f'Berita Acara Gangguan "{nomor_ba}" berhasil dibuat.')
        return redirect('ba_list')

    import json as _json
    # Build lokasi → devices map untuk filter peralatan di form
    devs_qs = Device.objects.filter(is_deleted=False).select_related('jenis').order_by('nama')
    lok_dev_map = {}
    for d in devs_qs:
        lok = (d.lokasi or '').strip()
        if not lok:
            continue
        if lok not in lok_dev_map:
            lok_dev_map[lok] = []
        lok_dev_map[lok].append({
            'nama':      d.nama,
            'tipe':      d.jenis.name if d.jenis else '',
            'serial_number': d.serial_number or '',
            'merk_tipe': d.merk or '',
        })
    return render(request, 'maintenance/ba_gangguan.html', {
        'today':              date.today().isoformat(),
        'lokasi_device_json': _json.dumps(lok_dev_map, ensure_ascii=False),
    })


@login_required
def ba_upload(request):
    from django.contrib import messages as dj_messages

    if request.method == 'POST':
        jenis       = request.POST.get('jenis', '').strip()
        nomor_input = request.POST.get('nomor_ba', '').strip()
        tanggal     = request.POST.get('tanggal', '').strip()
        pelaksana   = request.POST.get('pelaksana', '').strip()
        nip         = request.POST.get('nip', '').strip()
        jabatan     = request.POST.get('jabatan', '').strip()
        catatan     = request.POST.get('catatan', '').strip()
        file_upload = request.FILES.get('file_upload')

        errors = []
        if jenis not in dict(BeritaAcaraRecord.JENIS_CHOICES):
            errors.append('Perihal / jenis BA tidak valid.')
        if not tanggal:
            errors.append('Tanggal BA wajib diisi.')
        if not pelaksana:
            errors.append('Nama pengupload wajib diisi.')
        if not file_upload:
            errors.append('File BA wajib diupload.')
        else:
            # objects.create() di bawah TIDAK menjalankan validator field —
            # validator Django hanya jalan lewat form/full_clean(). Tanpa
            # pemanggilan eksplisit ini, file apa pun (termasuk .exe) tersimpan.
            from django.core.exceptions import ValidationError as _VE
            from .models import ba_file_validators
            for _validator in ba_file_validators:
                try:
                    _validator(file_upload)
                except _VE as exc:
                    errors.extend(exc.messages)
                    break

        tahun, _hari, _bulan_tahun, _fname = _ba_extra_ctx(tanggal, nomor_input)
        nomor_ba = f'{nomor_input}.BA/FASOP/UP2BS-MKS/{tahun}' if nomor_input else ''

        if not nomor_input:
            errors.append('Nomor BA wajib diisi.')
        elif BeritaAcaraRecord.objects.filter(nomor_ba=nomor_ba).exists():
            errors.append(f'Nomor BA "{nomor_ba}" sudah digunakan oleh BA lain. Gunakan nomor yang berbeda.')

        if errors:
            for e in errors:
                dj_messages.error(request, e)
            return render(request, 'maintenance/ba_upload.html', {
                'today':        date.today().isoformat(),
                'jenis_choices': BeritaAcaraRecord.JENIS_CHOICES,
                'form_data':    request.POST,
            })

        from datetime import datetime as _dt
        try:
            tanggal_date = _dt.strptime(tanggal, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            tanggal_date = date.today()

        record = BeritaAcaraRecord.objects.create(
            jenis=jenis,
            nomor_ba=nomor_ba,
            tanggal=tanggal_date,
            pelaksana=pelaksana,
            nip=nip,
            jabatan=jabatan,
            catatan=catatan,
            rows_data=[],
            file_upload=file_upload,
            created_by=request.user,
            ttd_status='signed_am',
        )
        _audit_ba(request, 'create', record, f'Unggah berkas: {record.file_upload.name}')
        dj_messages.success(request, f'Berita Acara "{record.nomor_ba}" berhasil diupload.')
        return redirect('ba_list')

    return render(request, 'maintenance/ba_upload.html', {
        'today':         date.today().isoformat(),
        'jenis_choices': BeritaAcaraRecord.JENIS_CHOICES,
    })
