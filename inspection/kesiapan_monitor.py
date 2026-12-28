"""
Snapshot Device Monitor → tabel laporan Kesiapan FASOP.

Remote Station sejak awal dipotret dari `device_mon.RTU`. Modul ini memberi
tabel lain cara yang sama: isinya host yang benar-benar dipantau beserta status
saat tombolnya ditekan, bukan daftar aset yang semuanya dianggap Normal.

Sumbernya:

    semua tabel  → host Zabbix aktif (`ZabbixHost`), dibagi per GRUP
    Catu Daya    → ditambah rectifier dari DC Monitoring (`device_mon.dcmon`)

Host masuk tabel mana ditentukan `ZabbixGroup.seksi_kesiapan` (site admin).
Dikosongkan = ditebak dari nama grupnya (`tebak_seksi`): host VoIP di Zabbix
bernama lokasi saja ("GI BAKARU"), jadi hanya nama GRUP-nya ("VoIP Makassar")
yang memberi tahu bahwa itu VoIP. Host di luar grup semacam itu masih dicoba
dari namanya sendiri, supaya VoIP yang belum dikelompokkan tidak hilang.
"""
import re

from django.db import transaction
from django.db.models import Prefetch
from django.utils import timezone

from .models import KesiapanFasilitas, KesiapanItem

# Seksi yang bisa dipotret dari sini. Remote Station punya jalurnya sendiri.
SEKSI_MONITOR = ('master_station', 'telekomunikasi', 'catu_daya', 'proteksi_sistem')

# Seksi yang SELURUH isinya dari Device Monitor: tidak ada tombol muat dari
# aset, dan baris aset yang belum disentuh diganti saat snapshot pertama.
SEKSI_PENUH_MONITOR = {'telekomunikasi': ('VoIP',)}

POLA_SEKSI = (
    ('telekomunikasi',  re.compile(r'voip', re.I)),
    ('proteksi_sistem', re.compile(r'\bdfr\b', re.I)),
    ('master_station',  re.compile(r'\b(master\s*station|vm\s*scada|workstation\s*scada)\b', re.I)),
    ('catu_daya',       re.compile(r'\b(ups|genset|rectifier)\b', re.I)),
)

TIDAK_DITAMPILKAN = 'tidak'


def tebak_seksi(teks):
    """Seksi dari nama grup/host, atau '' bila tidak dikenali."""
    for seksi, pola in POLA_SEKSI:
        if pola.search(teks or ''):
            return seksi
    return ''


def seksi_grup(grup):
    """Seksi efektif satu ZabbixGroup: pilihan admin, atau tebakan namanya."""
    return grup.seksi_kesiapan or tebak_seksi(grup.nama)


def host_seksi(seksi):
    """[(host, nama grup)] milik satu seksi — tiap host sekali saja, urut
    seperti sidebar Device Monitor (instansi → grup → host)."""
    from device_mon.models import ZabbixGroup, ZabbixHost

    aktif = (ZabbixHost.objects.filter(aktif=True, instance__aktif=True)
             .select_related('instance', 'lokasi', 'device'))
    grup_grup = (
        ZabbixGroup.objects.filter(aktif=True, instance__aktif=True)
        .order_by('instance__urutan', 'instance__nama', 'urutan', 'nama')
        .prefetch_related(Prefetch('hosts', queryset=aktif))
    )
    hasil, label, sudah_diputuskan = [], {}, set()
    for grup in grup_grup:
        milik = seksi_grup(grup)
        if not milik:
            continue
        for host in grup.hosts.all():
            sudah_diputuskan.add(host.pk)
            if milik != seksi:
                continue
            if host.pk in label:
                label[host.pk].append(grup.nama)
            else:
                label[host.pk] = [grup.nama]
                hasil.append(host)

    for host in aktif:
        if host.pk in sudah_diputuskan:
            continue
        if (tebak_seksi(host.nama) or tebak_seksi(host.groups)) == seksi:
            label[host.pk] = [host.instance.nama]
            hasil.append(host)
    return [(h, ', '.join(label[h.pk])) for h in hasil]


def _status_host(host):
    """(status, keterangan) — klasifikasinya milik Device Monitor (state_class).

    Warning (mis. ping lambat) tetap Normal: perangkatnya masih melayani, dan
    Device Monitor pun tidak menghitungnya sebagai gangguan. Alasannya tetap
    ditulis. Status yang tidak diketahui TIDAK dianggap normal, sama dengan RTU.
    """
    from device_mon.zabbix_api import state_class
    kelas = state_class(host.state, host.severity)
    if kelas == 'ok':
        return 'normal', ''
    if kelas == 'warning':
        return 'normal', f'Warning: {host.problem_name or host.severity}'
    if kelas == 'problem':
        return 'gangguan', host.problem_name or host.severity
    return 'gangguan', 'Status tidak diketahui Device Monitor'


def _baris_zabbix(seksi):
    baris = []
    for host, grup in host_seksi(seksi):
        status, info = _status_host(host)
        if host.lokasi_id:
            lokasi = host.lokasi.nama
        else:
            lokasi = (host.device.lokasi or '') if host.device_id else ''
        baris.append({
            'source_zabbix': host, 'titik_dc': '', 'device': host.device,
            'nama': str(host), 'lokasi': lokasi, 'status': status,
            'sumber_monitor': grup, 'info_monitor': info,
        })
    return baris


def _baris_rectifier():
    """(baris, pesan error) dari DC Monitoring."""
    from device_mon import dcmon
    from device_mon.models import RTU
    data = dcmon.baca_dcmon_cached()
    if not data['ok']:
        return [], data['error'] or 'tidak terbaca'
    # Kode GI di sys_dcmon ("TELLO5") sama dengan nama RTU, yang sudah punya
    # nama gardunya.
    lokasi = {n.upper(): l for n, l in RTU.objects.values_list('nama', 'lokasi')}
    baris = []
    for r in data['rect']['rectifier']:
        normal = r['kelas'] in ('normal', 'warning')
        info = r['alasan'] or ''
        if r['kelas'] == 'warning':
            info = f'Warning: {info}'
        baris.append({
            'source_zabbix': None, 'titik_dc': f"{r['gi']}_{r['rectifier']}",
            'device': None, 'nama': f"{r['rectifier']} {r['gi']}",
            'lokasi': lokasi.get(r['gi']) or '',
            'status': 'normal' if normal else 'gangguan',
            'sumber_monitor': 'DC Monitoring', 'info_monitor': info,
        })
    return baris, ''


KOLOM_SNAPSHOT = ('nama', 'lokasi', 'status', 'sumber_monitor', 'info_monitor')


@transaction.atomic
def _simpan(report, seksi, baris):
    """Tambah/perbarui item. Keterangan & kondisi isian orang tidak disentuh."""
    # Dua tombol yang ditekan bersamaan tidak boleh menggandakan barisnya.
    KesiapanFasilitas.objects.select_for_update().get(pk=report.pk)
    items = list(report.items.filter(seksi=seksi).select_related('device__jenis'))
    per_host  = {i.source_zabbix_id: i for i in items if i.source_zabbix_id}
    per_titik = {i.titik_dc: i for i in items if i.titik_dc}
    # Baris aset untuk perangkat yang sama diambil alih, bukan digandakan.
    per_aset  = {i.device_id: i for i in items
                 if i.device_id and not i.source_zabbix_id}
    pertama = not per_host

    baru, ubah, diambil = [], [], set()
    for urutan, b in enumerate(baris, start=1):
        host = b['source_zabbix']
        if host is not None:
            item = per_host.get(host.pk)
            if item is None and b['device'] is not None:
                item = per_aset.pop(b['device'].pk, None)
        else:
            item = per_titik.get(b['titik_dc'])
        if item is None:
            item = KesiapanItem(kesiapan=report, seksi=seksi, titik_dc=b['titik_dc'])
            baru.append(item)
        else:
            ubah.append(item)
            diambil.add(item.pk)
        item.source_zabbix = host
        if b['device'] is not None:
            item.device = b['device']
        item.urutan = urutan
        item.lokasi = b['lokasi'][:100]
        for kolom in ('nama', 'status', 'sumber_monitor', 'info_monitor'):
            maks = KesiapanItem._meta.get_field(kolom).max_length
            setattr(item, kolom, b[kolom][:maks])

    diganti = 0
    jenis_aset = {j.lower() for j in SEKSI_PENUH_MONITOR.get(seksi, ())}
    if pertama and baris and jenis_aset:
        usang = [
            i.pk for i in items
            if i.pk not in diambil and i.device_id and i.device.jenis
            and i.device.jenis.name.lower() in jenis_aset
            and i.status == 'normal' and not i.keterangan
        ]
        KesiapanItem.objects.filter(pk__in=usang).delete()
        diganti = len(usang)

    KesiapanItem.objects.bulk_create(baru)
    KesiapanItem.objects.bulk_update(
        ubah, KOLOM_SNAPSHOT + ('urutan', 'device', 'source_zabbix'))
    return len(baru), diganti


def snapshot(report, seksi, label):
    """Potret Device Monitor ke satu seksi. Return (level, teks) untuk tabelnya."""
    zabbix = _baris_zabbix(seksi)
    rect, error_dc = _baris_rectifier() if seksi == 'catu_daya' else ([], '')
    baris = rect + zabbix
    catatan_dc = f' DC Monitoring gagal dibaca: {error_dc}' if error_dc else ''
    if not baris:
        return 'warning', (
            f'Belum ada host {label} di Device Monitor. Tandai grupnya di Admin → '
            f'Device Mon → Grup Host Zabbix, kolom "Tabel Kesiapan FASOP".{catatan_dc}'
        )

    baru, diganti = _simpan(report, seksi, baris)
    gangguan = sum(1 for b in baris if b['status'] == 'gangguan')
    teks = (f'Snapshot {label} selesai — {len(baris)} perangkat dari Device Monitor '
            f'({baru} baru, {gangguan} gangguan).')
    if diganti:
        teks += f' {diganti} baris dari data aset diganti.'
    sinkron = max((b['source_zabbix'].last_synced_at for b in zabbix
                   if b['source_zabbix'].last_synced_at), default=None)
    if sinkron:
        teks += f' Sinkron Zabbix terakhir {timezone.localtime(sinkron):%d/%m/%Y %H:%M}.'
    return ('warning' if error_dc else 'success'), teks + catatan_dc
