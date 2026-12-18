"""Perakitan progress Lead Measure per bidang — dipakai dashboard dan halaman data.

``hitung_bidang()`` adalah satu-satunya jalan dari baris rincian (modul bidang) ke angka
yang tampil: target manual, ringkasan, kumulatif per bulan, pecahan per jenis, dan
ringkasan per ULTG. Dashboard dan halaman data memanggilnya dengan argumen yang sama,
jadi angka di tab halaman data tidak bisa berbeda dengan kartu dashboard.
"""
from django.utils import timezone

from . import prosis, telekomunikasi
from .models import TargetLeadMeasure
from .umum import BULAN, TANPA_ULTG, kumulatif, linier, per_bulan, peta_ultg, ringkas, ringkas_isian

# Urutan = urutan di dashboard & sidebar. Bidang baru cukup ditambahkan di sini.
BIDANG = (telekomunikasi, prosis)
URL_BIDANG = {'tel': 'lead_tel', 'pro': 'lead_pro'}


def semua_lm():
    """[(modul bidang, definisi LM)] seluruh bidang — untuk halaman Target."""
    return [(modul, lm) for modul in BIDANG for lm in modul.LM]


def bidang(kode):
    return next((m for m in BIDANG if m.KODE == kode), None)


def target_manual(tahun):
    """{kode LM: target} yang diisi untuk tahun itu (baris dengan target kosong dilewati)."""
    return {t.kode: t.target for t in TargetLeadMeasure.objects.filter(tahun=tahun, target__isnull=False)}


def fungsi_ringkas(lm):
    """LM berbentuk isian kegiatan tidak punya populasi — lihat ``umum.ringkas_isian``."""
    return ringkas_isian if lm.get('jenis_data') == 'isian' else ringkas


def _ringkas_tanpa_data(target):
    return {'target': target, 'target_manual': target is not None, 'populasi': None, 'realisasi': None,
            'sisa': None, 'persen': None, 'persen_bar': 0, 'cakupan': None, 'cakupan_persen': None,
            'sudah_ttd': 0, 'belum_ttd': 0, 'dari_offline': 0}


def _rekap_bulan(baris, tahun, target, hari_ini):
    """Realisasi per bulan + subtotal semester, bentuk tabel monitoring LM (Excel).

    Target per bulan/semester = target tahunan dibagi rata (monitoring LM menulis
    "5 unit / bulan", "90/semester"). Bulan yang belum datang ditandai, tidak dinilai."""
    target_bulan = target / 12 if target else None
    target_smt = target / 2 if target else None
    if baris is None:
        nilai, sebelum = [None] * 12, 0
    else:
        nilai, sebelum = per_bulan(baris, tahun)

    def sel(n, tgt, masa_depan):
        return {'n': n, 'masa_depan': masa_depan,
                'capai': n is not None and tgt is not None and not masa_depan and n >= tgt}

    bulan = [sel(n, target_bulan, (tahun, i) > (hari_ini.year, hari_ini.month))
             for i, n in enumerate(nilai, start=1)]
    smt = []
    for awal in (0, 6):
        isi = nilai[awal:awal + 6]
        n = None if baris is None else sum(isi)
        smt.append(sel(n, target_smt, (tahun, awal + 1) > (hari_ini.year, hari_ini.month)))
    return {'bulan': bulan, 'sebelum': sebelum, 'smt1': smt[0], 'smt2': smt[1],
            'target_bulan': target_bulan, 'target_smt': target_smt}


def hitung_bidang(modul, tahun, ultg=None, hari_ini=None, ultg_peta=None, targets=None):
    """Progress semua LM satu bidang untuk ``tahun``.

    ``ultg`` menyaring kartu, grafik, dan rincian; ringkasan per ULTG selalu memuat semua
    ULTG. Target manual hanya dipakai tanpa saringan ULTG (lihat ``TargetLeadMeasure``)."""
    hari_ini = hari_ini or timezone.localdate()
    ultg_peta = peta_ultg() if ultg_peta is None else ultg_peta
    targets = target_manual(tahun) if targets is None else targets
    semua = modul.baris_semua(tahun, ultg_peta)

    lm_hasil = []
    for lm in modul.LM:
        baris = semua[lm['kode']]
        target = targets.get(lm['kode']) if ultg is None else None
        if baris is None:
            r = _ringkas_tanpa_data(target)
            lm_hasil.append({**lm, **r, 'baris': None, 'kumulatif': [None] * 12, 'tanpa_data': True,
                             'rekap': _rekap_bulan(None, tahun, target, hari_ini)})
            continue
        if ultg is not None:
            baris = [b for b in baris if b['ultg'] and b['ultg'].pk == ultg.pk]
        r = fungsi_ringkas(lm)(baris, target)
        hasil = {**lm, **r, 'baris': baris, 'tanpa_data': False,
                 'kumulatif': kumulatif(baris, tahun, hari_ini, r['target']),
                 'rekap': _rekap_bulan(baris, tahun, r['target'], hari_ini)}
        if lm.get('per_jenis'):
            hasil['rincian_jenis'] = [
                {'jenis': j, 'label': label, **ringkas([b for b in baris if b['jenis'].lower() == j.lower()])}
                for j, label in lm['per_jenis']]
        hasil['tidak_target'] = sum(1 for b in baris if not b.get('dihitung', True))
        lm_hasil.append(hasil)

    # Ringkasan per ULTG (tanpa saringan, target = populasi ULTG).
    nama = sorted({b['ultg_nama'] for daftar in semua.values() if daftar for b in daftar},
                  key=lambda n: (n == TANPA_ULTG, n))
    objek_ultg = {u.nama: u for u in ultg_peta.values()}
    per_ultg = []
    for n in nama:
        sel = []
        for lm in modul.LM:
            daftar = semua[lm['kode']]
            sel.append({**(fungsi_ringkas(lm)([b for b in daftar if b['ultg_nama'] == n]) if daftar is not None
                           else _ringkas_tanpa_data(None)), 'warna': lm['warna']})
        per_ultg.append({'nama': n, 'ultg': objek_ultg.get(n), 'lm': sel})

    # Rata-rata capaian: tiap LM dibatasi 100 % supaya satu LM yang jauh melampaui target
    # tidak menutupi LM lain yang tertinggal.
    nilai = [min(h['persen'], 100.0) for h in lm_hasil if h['persen'] is not None]
    return {
        'kode': modul.KODE,
        'nama': modul.NAMA,
        'url': URL_BIDANG[modul.KODE],
        'lm': lm_hasil,
        'rata': round(sum(nilai) / len(nilai), 1) if nilai else None,
        'per_ultg': per_ultg,
    }


def hitung(tahun, ultg=None, hari_ini=None):
    """Dashboard: progress semua bidang. Peta ULTG dan target manual dibaca sekali."""
    ultg_peta = peta_ultg()
    targets = target_manual(tahun)
    daftar = [hitung_bidang(m, tahun, ultg, hari_ini, ultg_peta, targets) for m in BIDANG]
    return {
        'tahun': tahun,
        'bidang': daftar,
        'bulan': BULAN,
        'linier': linier(),
    }
