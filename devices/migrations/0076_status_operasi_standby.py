from django.db import migrations, models


def betulkan_aktif(apps, schema_editor):
    """"Penggantian Perangkat" pernah menyimpan alat baru berstatus 'aktif', yang bukan pilihan
    status mana pun — alatnya jadi tidak terhitung Operasi di semua rekap."""
    apps.get_model('devices', 'Device').objects.filter(status_operasi='aktif').update(status_operasi='operasi')


class Migration(migrations.Migration):

    dependencies = [
        ('devices', '0075_userprofile_role_management'),
    ]

    operations = [
        migrations.AlterField(
            model_name='device',
            name='status_operasi',
            field=models.CharField(
                choices=[('operasi', 'Operasi'), ('standby_on', 'Standby ON'),
                         ('standby_off', 'Standby OFF'), ('tidak_operasi', 'Tidak Operasi (Rusak)')],
                default='operasi',
                help_text='Operasi & Standby ON masuk pemeliharaan rutin dan inspeksi; '
                          'Standby OFF & Tidak Operasi tidak.',
                max_length=20, verbose_name='Status Operasi'),
        ),
        migrations.RunPython(betulkan_aktif, migrations.RunPython.noop),
    ]
