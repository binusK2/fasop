"""
Management command: collect_dcmon
Salin isi sys_dcmon (nilai terkini tiap titik rectifier) ke PostgreSQL FASOP
(`device_mon.SnapDcmon`) — satu baris per titik per menit — untuk grafik
riwayat di halaman DC Monitoring.

sys_dcmon tidak menyimpan histori, jadi tabel snapshot inilah satu-satunya
sumber grafik. Lokasi tabel mengikuti DCMON_SOURCE yang sama dengan halaman
(bawaan: historian MSSQL bila tabelnya tidak ada di PostgreSQL FASOP).

Saat sumber tak terjangkau TIDAK ada yang ditulis — menulis nol akan tergambar
sebagai jurang "semua rectifier mati", padahal yang putus koneksinya.

Riwayat yang lebih tua dari DCMON_RETENSI_HARI (bawaan 30) dihapus tiap jalan.

Crontab (tiap menit):
    * * * * * cd /path/to/fasop && /path/to/venv/bin/python manage.py collect_dcmon >> /var/log/fasop/collect_dcmon.log 2>&1
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from device_mon import dcmon


class Command(BaseCommand):
    help = 'Salin isi sys_dcmon (MSSQL) ke riwayat SnapDcmon di PostgreSQL'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true',
                            help='Tampilkan yang akan disimpan tanpa menulis apa pun')

    def handle(self, *args, **options):
        dry_run = options.get('dry_run', False)
        sekarang = timezone.now()
        info = {}
        try:
            kolom, baris = dcmon.baca_mentah(info)
            pasangan = dcmon.titik_dan_nilai(kolom, baris)
        except Exception as e:
            self.stderr.write(f'[ERROR] Gagal membaca {info.get("tabel") or "sys_dcmon"} '
                              f'({info.get("sumber") or "-"}): {e}')
            return

        if not pasangan:
            self.stdout.write(f'Tidak ada titik di {info.get("tabel")} — tidak ada yang disimpan.')
            return

        if dry_run:
            for nama, nilai in pasangan:
                gi, rect, bes = dcmon.urai_titik(nama)
                self.stdout.write(f'[DRY] {nama:<28} {nilai!s:>10}  '
                                  f'{gi or "-"} / {rect or "-"} / {bes or "-"}')
            self.stdout.write(f'[DRY] {len(pasangan)} titik dari {info.get("sumber")} '
                              f'{info.get("tabel")} — tidak ada yang ditulis.')
            return

        n = dcmon.simpan_riwayat(pasangan, sekarang)
        dihapus = dcmon.hapus_riwayat_lama(sekarang)
        self.stdout.write(f'{sekarang:%Y-%m-%d %H:%M} {n} titik dari {info.get("sumber")} '
                          f'{info.get("tabel")} disimpan'
                          + (f', {dihapus} baris lama dihapus' if dihapus else '') + '.')
