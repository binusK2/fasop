"""Kolom FR.01-OPS.19 (Formulir Pemeliharaan DFR dan PMU) untuk MaintenanceDFR.

Dua kolom ditambahkan dengan bawaan SEMENTARA yang berbeda dari modelnya,
supaya baris lama tidak berubah arti:

- `satuan_tegangan='kV'`: form lama berlabel kV, formulir baku memakai V.
- `pembersihan_parts=''`: pertanyaan ini belum ada di form lama, jadi tidak
  boleh terbaca "Iya".
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('maintenance', '0061_form_offline'),
    ]

    operations = [
        migrations.AddField(
            model_name='maintenancedfr',
            name='conv_rx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='Converter Rx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='conv_tx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='Converter Tx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='fisik_alarm_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Pemeriksaan Fisik & Alarm — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='fo_rx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='FO Rx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='fo_tx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='FO Tx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='fungsi_rekaman_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Pemeriksaan Fungsi Rekaman — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='indoor_panel_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Membersihkan Indoor Panel — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='kartu_kontrol_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Mengisi Kartu Kontrol — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='lan_rx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='LAN Rx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='lan_tx_nilai',
            field=models.CharField(blank=True, max_length=50, verbose_name='LAN Tx — nilai'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='outdoor_panel_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Membersihkan Outdoor Panel — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='pembersihan_parts',
            field=models.CharField(blank=True, choices=[('Ya', 'Iya'), ('Tidak', 'Tidak')], default='', max_length=5, verbose_name='Pembersihan Parts'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='ping_dfr_loss',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping DFR (% loss)'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='ping_server_loss',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping Server (% loss)'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='pmu_status',
            field=models.CharField(blank=True, choices=[('Include', 'Include PMU'), ('NA', 'NA PMU')], default='', max_length=10, verbose_name='Data PMU'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='pmu_via',
            field=models.CharField(blank=True, choices=[('WAMS', 'WAMS'), ('PMU Connection Tester', 'PMU Connection Tester')], default='', max_length=25, verbose_name='Data PMU via'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='rekaman_gangguan_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Rekaman Gangguan — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='satuan_tegangan',
            field=models.CharField(choices=[('V', 'V'), ('kV', 'kV')], default='kV', editable=False, max_length=2, verbose_name='Satuan Tegangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='software_config_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Software/Config — keterangan'),
        ),
        migrations.AddField(
            model_name='maintenancedfr',
            name='waktu_dfr_ket',
            field=models.CharField(blank=True, max_length=100, verbose_name='Pengecekan Waktu DFR — keterangan'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='dfr_aktif',
            field=models.CharField(blank=True, choices=[('Ya', 'Iya'), ('Tidak', 'Tidak')], default='', max_length=5, verbose_name='DFR Aktif (form lama)'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='indoor_panel',
            field=models.CharField(blank=True, choices=[('Bersih', 'Bersih'), ('Kotor', 'Kotor')], default='Bersih', max_length=30, verbose_name='Membersihkan Indoor Panel'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='kartu_kontrol',
            field=models.CharField(blank=True, choices=[('Terisi', 'Terisi'), ('Tidak', 'Tidak')], default='Terisi', max_length=30, verbose_name='Mengisi Kartu Kontrol'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='kondisi_gps',
            field=models.CharField(blank=True, choices=[('Terhubung', 'Terkoneksi'), ('No Koneksi', 'No Koneksi')], default='Terhubung', max_length=15, verbose_name='Kondisi Koneksi GPS'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='outdoor_panel',
            field=models.CharField(blank=True, choices=[('Bersih', 'Bersih'), ('Kotor', 'Kotor')], default='Bersih', max_length=30, verbose_name='Membersihkan Outdoor Panel'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='ping_dfr_1',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping DFR (ms)'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='ping_dfr_2',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping DFR #2 (ms, form lama)'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='ping_server_1',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping Server (ms)'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='ping_server_2',
            field=models.CharField(blank=True, max_length=10, verbose_name='Ping Server #2 (ms, form lama)'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='tergrounding',
            field=models.CharField(blank=True, choices=[('Ya', 'Iya'), ('Tidak', 'Tidak')], default='Ya', max_length=5, verbose_name='Tergrounding'),
        ),
        # Bawaan sebenarnya, untuk baris BARU (lihat docstring).
        migrations.AlterField(
            model_name='maintenancedfr',
            name='satuan_tegangan',
            field=models.CharField(choices=[('V', 'V'), ('kV', 'kV')], default='V', editable=False, max_length=2, verbose_name='Satuan Tegangan'),
        ),
        migrations.AlterField(
            model_name='maintenancedfr',
            name='pembersihan_parts',
            field=models.CharField(blank=True, choices=[('Ya', 'Iya'), ('Tidak', 'Tidak')], default='Ya', max_length=5, verbose_name='Pembersihan Parts'),
        ),
    ]
