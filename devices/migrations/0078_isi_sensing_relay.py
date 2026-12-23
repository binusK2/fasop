"""Isi awal Sensing Relay & Skema dari nama relay.

Hanya nama yang jelas. ADS, CDSAS, RL1/RL2, dan UVRS sengaja dibiarkan kosong:
sensing-nya belum diputuskan, jadi form pemeliharaannya tetap yang lama. Isian
yang sudah ada tidak ditimpa.
"""
import re

from django.db import migrations

# awalan nama → (sensing, skema)
AWALAN = {
    'UFR': ('Frekuensi', None), 'UFLS': ('Frekuensi', 'UFLS'), 'OFGS': ('Frekuensi', 'OFGS'),
    'UVLS': ('Tegangan', 'UVLS'), 'OVLS': ('Tegangan', 'OVLS'), 'OVTS': ('Tegangan', 'OVTS'),
    'OLS': ('Arus', 'OLS'), 'OGS': ('Arus', 'OGS'), 'UPLS': ('Arus', 'UPLS'),
}


def dari_nama(nama):
    """('OLS-UVLS IBT #1 …') → (['Arus', 'Tegangan'], ['OLS', 'UVLS'])."""
    kata = (nama or '').upper().split()
    cocok = [AWALAN.get(b) for b in re.split(r'[-/]', kata[0])] if kata else []
    if not cocok or None in cocok:
        return [], []
    sensing = [s for s in ('Frekuensi', 'Tegangan', 'Arus') if s in {c[0] for c in cocok}]
    skema = [c[1] for c in cocok if c[1]]
    if 'Frekuensi' in sensing and 'ISLAND' in kata:
        skema.append('ISLAND')
    return sensing, skema


def isi(apps, schema_editor):
    Device = apps.get_model('devices', 'Device')
    for d in Device.objects.filter(jenis__name__in=('RELE DEFENSE SCHEME', 'DEFENSE SCHEME', 'UFLS')) \
            .values('pk', 'nama', 'spesifikasi', 'jenis__name'):
        spek = d['spesifikasi'] if isinstance(d['spesifikasi'], dict) else {}
        if spek.get('sensing_relay') or spek.get('skema_relay'):
            continue
        sensing, skema = dari_nama(d['nama'])
        if d['jenis__name'] == 'UFLS':
            sensing, skema = ['Frekuensi'], ['UFLS']
        if not sensing:
            continue
        spek = {**spek, 'sensing_relay': sensing}
        if skema:
            spek['skema_relay'] = skema
        Device.objects.filter(pk=d['pk']).update(spesifikasi=spek)


class Migration(migrations.Migration):

    dependencies = [('devices', '0077_asset_id_kedua')]

    operations = [migrations.RunPython(isi, migrations.RunPython.noop)]
