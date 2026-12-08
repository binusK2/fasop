from django.db import migrations, models


def arus_hijau(apps, schema_editor):
    """Gauge arus (IDC*) yang sudah didaftarkan jadi hijau polos."""
    AmbangDcmon = apps.get_model('device_mon', 'AmbangDcmon')
    AmbangDcmon.objects.filter(besaran__startswith='IDC').update(gauge_polos=True)


class Migration(migrations.Migration):

    dependencies = [
        ('device_mon', '0012_ambangdcmon'),
    ]

    operations = [
        migrations.AddField(
            model_name='ambangdcmon',
            name='gauge_polos',
            field=models.BooleanField(
                default=False, verbose_name='Gauge hijau polos',
                help_text='Busur gauge hijau penuh tanpa zona merah/kuning (dipakai untuk '
                          'arus/IDC). Ambang yang diisi tetap menentukan status rectifier.'),
        ),
        migrations.RunPython(arus_hijau, migrations.RunPython.noop),
    ]
