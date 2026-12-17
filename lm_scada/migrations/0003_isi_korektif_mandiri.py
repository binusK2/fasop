"""Corrective LM jadi dokumen mandiri: isi identitasnya dari LM BASIC induknya.

Sebelumnya Corrective LM menumpang pada satu Lead Measure: gardu induk, area,
dan tanda tangannya milik LM itu, dan menghapus LM ikut menutup semua
corrective-nya. Sekarang tiap corrective menyimpan semua itu sendiri, jadi
nilai lamanya disalin apa adanya:

- lokasi, nama GI, area, dan tanggal (bila kosong) dari LM induknya;
- TTD Engineer & AM induknya — dulu TTD LM berlaku untuk corrective-nya juga,
  jadi formulir yang sudah ditandatangani tetap tertandatangani (dan terkunci);
- corrective milik LM yang sudah dihapus ikut ditandai terhapus, karena dulu
  ia memang tidak terlihat lagi; tanpa ini ia muncul kembali di daftar;
- nomor CLM-YYYYMM-XXXX menurut bulan dibuat, urut waktu pembuatan.

Rujukan ``lm`` dibiarkan: kini ia berarti "ditelusuri dari LM BASIC ini".
"""
from django.db import migrations
from django.utils import timezone

FIELD_TTD = [f'ttd_{slot}{akhiran}' for slot in ('engineer', 'am')
             for akhiran in ('_id', '_nama', '_gambar', '_at')]


def isi(apps, schema_editor):
    CorrectiveLM = apps.get_model('lm_scada', 'CorrectiveLM')
    urut = {}
    for k in CorrectiveLM.objects.select_related('lm').order_by('created_at', 'id'):
        lm = k.lm
        if lm is not None:
            k.lokasi_id = lm.lokasi_id
            k.nama_gi = lm.nama_gi
            k.area = lm.area
            k.tanggal = k.tanggal or lm.tanggal
            for f in FIELD_TTD:
                setattr(k, f, getattr(lm, f))
            if lm.is_deleted and not k.is_deleted:
                k.is_deleted = True
                k.deleted_by_id = lm.deleted_by_id
        if k.tanggal is None:
            k.tanggal = timezone.localdate(k.created_at) if k.created_at else timezone.localdate()
        prefix = (k.created_at or timezone.now()).strftime('CLM-%Y%m-')
        urut[prefix] = urut.get(prefix, 0) + 1
        k.nomor = f'{prefix}{urut[prefix]:04d}'
        k.save()


class Migration(migrations.Migration):

    dependencies = [
        ('lm_scada', '0002_korektif_mandiri'),
    ]

    operations = [
        migrations.RunPython(isi, migrations.RunPython.noop),
    ]
