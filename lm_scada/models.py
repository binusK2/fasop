"""Lead Measure SCADA — dua formulir yang berdiri sendiri.

``LeadMeasure`` (nomor ``LM-YYYYMM-XXXX``) = formulir LM BASIC: pengecekan
kesiapan bay SCADA di satu gardu induk (blok per bay, JSON di ``data``).
``CorrectiveLM`` (nomor ``CLM-YYYYMM-XXXX``) = formulir CORR LM: penelusuran
end-to-end satu sinyal. Keduanya dibuat terpisah (pengguna memilih jenisnya
saat membuat LM baru), masing-masing dengan gardu induk, TTD, Excel, dan PDF
sendiri. ``CorrectiveLM.lm`` hanya rujukan opsional ke LM BASIC asal
penelusurannya. Bentuk kedua formulir ditentukan lm_scada/formulir.py.

Tanda tangan digital (devices/ttd.py) — aturannya sama untuk kedua formulir
(``_Ttd``): penanda tangan tiap kotak DIPILIH di formulir (``user_<slot>``) dan
hanya orang itu yang bisa menandatangani kotaknya. Kotak pelaksana lebih dulu
(urutan bebas), lalu Mengetahui (Asisten Manager).

- LM BASIC: PELAKSANA 1–5 (yang dipilih saja) lalu Asisten Manager.
- Corrective LM: Pelaksana dan Team Leader lalu Asisten Manager.

Aturan siapa boleh menandatangani/membatalkan hidup di sini
(``izin_ttd`` / ``tolak_ttd``), bukan di view, supaya kartu TTD, tombol, dan
endpoint-nya tidak bisa berbeda pendapat.
"""
from django.contrib.auth.models import User
from django.db import models
from django.urls import reverse
from django.utils import timezone

from devices import ttd
from devices.models import SiteLocation

from . import formulir

LABEL_AM = 'Assistant Manager Fasilitas Operasi'
JUMLAH_PELAKSANA = 5               # baris kolom PELAKSANA formulir LM BASIC


def _nomor_berikut(model, awalan):
    prefix = timezone.now().strftime(f'{awalan}-%Y%m-')
    last = model.objects.filter(nomor__startswith=prefix).order_by('-nomor').first()
    try:
        seq = int(last.nomor.split('-')[-1]) + 1 if last else 1
    except (ValueError, IndexError):
        seq = 1
    return f'{prefix}{seq:04d}'


def _slot_ttd(label):
    """Empat field satu slot TTD: FK penanda tangan, nama, gambar (data URI), waktu."""
    return (
        models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                          related_name='+', verbose_name=f'TTD {label}'),
        models.CharField(max_length=150, blank=True, verbose_name=f'TTD {label} — nama'),
        models.TextField(blank=True, editable=False),
        models.DateTimeField(null=True, blank=True, verbose_name=f'TTD {label} — waktu'),
    )


def _user_pilihan(label):
    """Penanda tangan yang dipilih untuk satu kotak — hanya orang ini yang bisa menandatanganinya."""
    return models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                             verbose_name=label)


def _gabung(label):
    return label[0] if len(label) == 1 else f'{", ".join(label[:-1])} dan {label[-1]}'


class _Jejak(models.Model):
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dibuat oleh')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Diubah oleh')
    updated_at = models.DateTimeField(auto_now=True)
    is_deleted = models.BooleanField(default=False, db_index=True, verbose_name='Dihapus')
    deleted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+', verbose_name='Dihapus oleh')
    versi = models.PositiveIntegerField(default=1, editable=False)

    class Meta:
        abstract = True


class _Ttd(models.Model):
    """TTD digital kedua formulir. Subkelas mengisi ``SLOT_TTD`` — kotak tanda tangan
    kiri ke kanan: (slot, judul kotak, label penanda tangan), dengan ``am`` selalu
    terakhir — plus ``ROLE_PILIHAN`` (slot → role yang boleh dipilih), field
    ``user_<slot>`` & ``ttd_<slot>*`` per slot, ``isi_siap``, ``PESAN_ISI``,
    ``LABEL_AWAL``, ``nama_lama(slot)``, dan ``belum_dipilih()``.

    Hanya orang yang dipilih untuk sebuah kotak yang bisa menandatanganinya —
    superuser pun tidak menandatangani kotak orang lain. Kotak sebelum ``am`` yang
    dipilih ditandatangani lebih dulu (urutan bebas), lalu Asisten Manager. Selama
    ada satu TTD saja, isi formulirnya terkunci."""
    JENIS_DOK = 'Formulir'
    SLOT_TTD = ()
    ROLE_PILIHAN = {}
    LABEL_AWAL = 'Pelaksana'
    PESAN_ISI = ''
    LABEL_STATUS = {'selesai': 'Selesai — TTD AM', 'am': 'Menunggu TTD AM', 'proses': 'Proses TTD',
                    'draft': 'Belum TTD'}

    user_am = _user_pilihan('Mengetahui (Asisten Manager)')
    ttd_am, ttd_am_nama, ttd_am_gambar, ttd_am_at = _slot_ttd('AM')

    class Meta:
        abstract = True

    @classmethod
    def field_gambar(cls):
        """Kolom gambar TTD (data URI, bisa puluhan KB) — di-defer di halaman daftar."""
        return [f'ttd_{s}_gambar' for s, _, _ in cls.SLOT_TTD]

    @classmethod
    def field_user(cls):
        return [f'user_{s}' for s, _, _ in cls.SLOT_TTD]

    @classmethod
    def slot_awal(cls):
        """Kotak yang ditandatangani sebelum Asisten Manager."""
        return [s for s, _, _ in cls.SLOT_TTD if s != 'am']

    @property
    def terkunci(self):
        """Sudah ditandatangani → isi formulir tidak boleh diubah."""
        return any(self.sudah_ttd(s) for s, _, _ in self.SLOT_TTD)

    def sudah_ttd(self, slot):
        return getattr(self, f'ttd_{slot}_at') is not None

    def dipilih(self, slot):
        return getattr(self, f'user_{slot}_id')

    def label_slot(self, slot):
        return {s: label for s, _, label in self.SLOT_TTD}[slot]

    @property
    def label_status_ttd(self):
        return self.LABEL_STATUS[self.status_ttd]

    @property
    def slot_am(self):
        return ttd.slot(self, 'am', LABEL_AM)

    def nama_slot(self, slot):
        """Nama di kotak tanda tangan: penanda tangan bila sudah TTD, lalu user yang
        dipilih, lalu nama ketikan lama."""
        if self.sudah_ttd(slot):
            return getattr(self, f'ttd_{slot}_nama')
        if self.dipilih(slot):
            return ttd.nama_ttd(getattr(self, f'user_{slot}'))
        return self.nama_lama(slot)

    @property
    def nama_mengetahui(self):
        return self.nama_slot('am')

    def awal_aktif(self):
        """Kotak sebelum Asisten Manager yang harus ditandatangani: yang dipilih (atau sudah TTD)."""
        return [s for s in self.slot_awal() if self.dipilih(s) or self.sudah_ttd(s)]

    def _awal_kurang(self):
        return [s for s in self.awal_aktif() if not self.sudah_ttd(s)]

    def _awal_selesai(self):
        return bool(self.awal_aktif()) and not self._awal_kurang()

    def slot_kartu(self):
        """Kotak yang digambar di kartu TTD (``(slot, judul, label)``)."""
        return self.SLOT_TTD

    @property
    def siap_ttd(self):
        return self.isi_siap and not self.belum_dipilih()

    @property
    def pesan_belum_siap(self):
        if not self.isi_siap:
            return self.PESAN_ISI
        kurang = self.belum_dipilih()
        if kurang:
            return (f'Pilih dulu {", ".join(kurang)} di Ubah Data — hanya orang yang dipilih '
                    f'yang bisa menandatangani kotaknya.')
        return ''

    @property
    def status_ttd(self):
        if self.ttd_am_at:
            return 'selesai'
        if self._awal_selesai():
            return 'am'
        if any(self.sudah_ttd(s) for s in self.slot_awal()):
            return 'proses'
        return 'draft'

    def menunggu_ttd(self):
        """Label kotak yang masih harus ditandatangani berikutnya (kosong = selesai)."""
        kurang = [self.label_slot(s) for s in self._awal_kurang()]
        if kurang:
            return kurang
        return [] if self.ttd_am_at else [self.label_slot('am')]

    def izin_ttd(self, user):
        """Tombol TTD/batal mana yang boleh tampil & dipakai ``user``. Tiap kotak hanya oleh orang
        yang dipilih untuknya. Batal: penanda tangannya sendiri, superuser, atau Asisten Manager
        yang dipilih (mengembalikan TTD pelaksana untuk diperbaiki) — selama AM belum menandatangani."""
        uid, am = user.pk, self.ttd_am_at
        izin = {}
        for s in self.slot_awal():
            ada = self.sudah_ttd(s)
            izin[f'ttd_{s}'] = self.siap_ttd and uid == self.dipilih(s) and not ada and not am
            izin[f'batal_{s}'] = ada and not am and (user.is_superuser or uid == getattr(self, f'ttd_{s}_id')
                                                    or uid == self.user_am_id)
        izin['ttd_am'] = self.siap_ttd and uid == self.user_am_id and not am and self._awal_selesai()
        izin['batal_am'] = bool(am) and (user.is_superuser or uid == self.ttd_am_id)
        return izin

    def tolak_ttd(self, user, slot):
        """None = boleh menandatangani ``slot``; selain itu (jenis, pesan) — jenis 'izin'
        dijawab 403, 'info'/'error' jadi pesan di halaman formulir."""
        if slot not in {s for s, _, _ in self.SLOT_TTD} or not self.dipilih(slot) or user.pk != self.dipilih(slot):
            return ('izin', '')
        label = self.label_slot(slot)
        if self.sudah_ttd(slot):
            return ('info', f'{self.JENIS_DOK} ini sudah ditandatangani {label} '
                            f'({getattr(self, f"ttd_{slot}_nama")}).')
        if not self.siap_ttd:
            return ('error', self.pesan_belum_siap)
        if slot == 'am' and not self._awal_selesai():
            kurang = [self.label_slot(s) for s in self._awal_kurang()] or [self.LABEL_AWAL]
            return ('error', f'{self.JENIS_DOK} ini belum ditandatangani {_gabung(kurang)}.')
        if slot != 'am' and self.ttd_am_at:
            return ('error', f'{self.JENIS_DOK} ini sudah ditandatangani Asisten Manager.')
        return None

    def info_slot(self, slot):
        """Baris kartu TTD: judul kecil, nama orang yang dipilih, keterangan selama belum TTD."""
        dipilih = self.dipilih(slot)
        if not dipilih:
            tunggu = 'Belum dipilih'
        elif slot != 'am':
            tunggu = 'Belum ditandatangani'
        elif self._awal_selesai():
            tunggu = 'Menunggu TTD Asisten Manager'
        else:
            tunggu = f'Setelah {self.LABEL_AWAL} menandatangani'
        return {'judul': 'Mengetahui — Asisten Manager' if slot == 'am' else self.label_slot(slot),
                'utama': ttd.nama_ttd(getattr(self, f'user_{slot}')) if dipilih else '',
                'tunggu': tunggu}


class LeadMeasure(_Ttd, _Jejak):
    AREA_CHOICES = [(a, a) for a in formulir.AREA]
    TEGANGAN_CHOICES = [(t, f'{t} kV') for t in formulir.TEGANGAN]

    nomor = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='lead_measure_set',
                               verbose_name='Gardu Induk')
    nama_gi = models.CharField(max_length=150, verbose_name='Lokasi di formulir',
                               help_text='Tertulis di baris "LOKASI" formulir, mis. GI Panakkukang.')
    area = models.CharField(max_length=20, choices=AREA_CHOICES, default=formulir.AREA[0],
                            verbose_name='Area')
    tegangan_kv = models.CharField(max_length=5, choices=TEGANGAN_CHOICES, blank=True,
                                   verbose_name='Tegangan GI (kV)')
    tanggal = models.DateField(verbose_name='Tanggal')
    data = models.JSONField(default=formulir.data_lm_kosong, verbose_name='Isian LM BASIC')
    # Penanda tangan yang dipilih — baris PELAKSANA 1–5 (Teknisi) dan Mengetahui (lihat _Ttd).
    user_pelaksana1 = _user_pilihan('Pelaksana 1')
    user_pelaksana2 = _user_pilihan('Pelaksana 2')
    user_pelaksana3 = _user_pilihan('Pelaksana 3')
    user_pelaksana4 = _user_pilihan('Pelaksana 4')
    user_pelaksana5 = _user_pilihan('Pelaksana 5')
    # Nama ketikan dari sebelum penanda tangan dipilih dari daftar user. Hanya
    # ditampilkan untuk baris yang belum dipilih; tidak lagi diisi dari layar.
    pelaksana = models.JSONField(default=list, blank=True, verbose_name='Pelaksana (nama lama)')
    mengetahui = models.CharField(max_length=100, blank=True, verbose_name='Mengetahui (nama lama)')
    ttd_pelaksana1, ttd_pelaksana1_nama, ttd_pelaksana1_gambar, ttd_pelaksana1_at = _slot_ttd('Pelaksana 1')
    ttd_pelaksana2, ttd_pelaksana2_nama, ttd_pelaksana2_gambar, ttd_pelaksana2_at = _slot_ttd('Pelaksana 2')
    ttd_pelaksana3, ttd_pelaksana3_nama, ttd_pelaksana3_gambar, ttd_pelaksana3_at = _slot_ttd('Pelaksana 3')
    ttd_pelaksana4, ttd_pelaksana4_nama, ttd_pelaksana4_gambar, ttd_pelaksana4_at = _slot_ttd('Pelaksana 4')
    ttd_pelaksana5, ttd_pelaksana5_nama, ttd_pelaksana5_gambar, ttd_pelaksana5_at = _slot_ttd('Pelaksana 5')

    JENIS_DOK = 'LM BASIC'
    SLOT_PELAKSANA = tuple(f'pelaksana{i}' for i in range(1, JUMLAH_PELAKSANA + 1))
    SLOT_TTD = (*((s, f'Pelaksana {i}', f'Pelaksana {i}') for i, s in enumerate(SLOT_PELAKSANA, 1)),
                ('am', 'Mengetahui', 'Asisten Manager'))
    # Kotak Mengetahui sengaja juga menawarkan Teknisi (permintaan pengguna, Des 2026).
    ROLE_PILIHAN = {**{s: ('technician',) for s in SLOT_PELAKSANA}, 'am': ('asisten_manager', 'technician')}
    LABEL_AWAL = 'semua Pelaksana'
    PESAN_ISI = 'Isi LM BASIC dulu — formulir tanpa bay belum bisa ditandatangani.'

    class Meta:
        verbose_name = 'Lead Measure SCADA'
        verbose_name_plural = 'Lead Measure SCADA'
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.nomor} — {self.nama_gi}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _nomor_berikut(LeadMeasure, 'LM')
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('lm_detail', kwargs={'pk': self.pk})

    def ringkas(self):
        return formulir.ringkas_lm(self.data)

    @property
    def isi_siap(self):
        return bool(self.nama_bay)

    @property
    def nama_bay(self):
        return [b['bay'] for b in (self.data or {}).get('bay') or [] if b.get('bay')]

    # ── Penanda tangan: PELAKSANA yang dipilih (urutan bebas), lalu Asisten Manager ──

    def nama_lama(self, slot):
        if slot == 'am':
            return self.mengetahui
        lama = self.pelaksana or []
        i = self.SLOT_PELAKSANA.index(slot)
        return lama[i] if i < len(lama) else ''

    @property
    def baris_pelaksana(self):
        """Lima baris kolom PELAKSANA formulir (yang kosong tetap digambar): nomor, nama, slot TTD."""
        return [{'nomor': i, 'nama': self.nama_slot(s), 's': ttd.slot(self, s, f'Pelaksana {i}')}
                for i, s in enumerate(self.SLOT_PELAKSANA, 1)]

    def belum_dipilih(self):
        kurang = [] if any(self.dipilih(s) for s in self.SLOT_PELAKSANA) else ['Pelaksana']
        return kurang + ([] if self.user_am_id else ['Asisten Manager'])

    def slot_kartu(self):
        """Hanya baris PELAKSANA yang dipilih (atau sudah TTD) — lima baris "Belum dipilih" hanya
        memenuhi kartu. Bila belum ada satu pun, satu baris yang menyebut itu."""
        aktif = set(self.awal_aktif()) or {self.SLOT_PELAKSANA[0]}
        return tuple(t for t in self.SLOT_TTD if t[0] in aktif or t[0] == 'am')


class CorrectiveLM(_Ttd, _Jejak):
    JENIS_CHOICES = formulir.PILIHAN_JENIS
    PROTOKOL_CHOICES = [(p, p) for p in formulir.PROTOKOL]
    JENIS_DOK = 'Corrective LM'
    # Kotak tanda tangan kaki formulir CORR LM, kiri ke kanan: (slot, judul kotak, label penanda tangan).
    SLOT_TTD = (('pelaksana', 'Pelaksana', 'Pelaksana'), ('team_leader', 'Team Leader', 'Team Leader'),
                ('am', 'Mengetahui', 'Asisten Manager'))
    # Pemilih penanda tangan → role UserProfile yang ditawarkan (forms.KorektifForm).
    # Kotak Mengetahui sengaja juga menawarkan Teknisi (permintaan pengguna, Des 2026).
    ROLE_PILIHAN = {
        'pelaksana': ('technician',),
        'team_leader': ('technician',),
        'am': ('asisten_manager', 'technician'),
    }
    LABEL_AWAL = 'Pelaksana & Team Leader'
    PESAN_ISI = 'Isi bay atau nama sinyal dulu — formulir tanpa identitas sinyal belum bisa ditandatangani.'

    nomor = models.CharField(max_length=25, unique=True, editable=False, verbose_name='Nomor')
    lokasi = models.ForeignKey(SiteLocation, on_delete=models.PROTECT, related_name='corrective_lm_set',
                               verbose_name='Gardu Induk')
    nama_gi = models.CharField(max_length=150, verbose_name='Gardu Induk di formulir',
                               help_text='Tertulis di baris "Gardu Induk" formulir, mis. GI Panakkukang.')
    area = models.CharField(max_length=20, choices=LeadMeasure.AREA_CHOICES, default=formulir.AREA[0],
                            verbose_name='Area')
    # Rujukan opsional: LM BASIC yang isian "Tidak"-nya ditelusuri lewat formulir ini.
    lm = models.ForeignKey(LeadMeasure, on_delete=models.SET_NULL, null=True, blank=True,
                           related_name='korektif', verbose_name='Ditelusuri dari LM BASIC')
    tanggal = models.DateField(verbose_name='Tanggal')
    bay = models.CharField(max_length=100, blank=True, verbose_name='Bay / Peralatan')
    rtu = models.CharField(max_length=100, blank=True, verbose_name='RTU / Gateway SAS')
    nama_sinyal = models.CharField(max_length=150, blank=True, verbose_name='Nama Sinyal / Point')
    jenis_sinyal = models.CharField(max_length=3, choices=JENIS_CHOICES, verbose_name='Jenis Sinyal')
    asdu_ioa = models.CharField(max_length=50, blank=True, verbose_name='ASDU / IOA')
    protokol = models.CharField(max_length=10, choices=PROTOKOL_CHOICES, blank=True,
                                verbose_name='Protokol')
    data = models.JSONField(default=formulir.data_korektif_kosong, verbose_name='Isian daftar periksa')
    temuan = models.TextField(blank=True, verbose_name='Temuan & tindak lanjut')

    # Penanda tangan yang dipilih — hanya orang ini yang bisa menandatangani kotaknya.
    user_pelaksana = _user_pilihan('Pelaksana')
    user_team_leader = _user_pilihan('Team Leader')
    # Nama ketikan dari sebelum penanda tangan dipilih dari daftar user. Hanya
    # ditampilkan selama belum ada user yang dipilih; tidak lagi diisi dari layar.
    pelaksana = models.CharField(max_length=100, blank=True, verbose_name='Pelaksana (nama lama)')
    team_leader = models.CharField(max_length=100, blank=True, verbose_name='Team Leader (nama lama)')
    mengetahui = models.CharField(max_length=100, blank=True, verbose_name='Mengetahui (nama lama)')

    ttd_pelaksana, ttd_pelaksana_nama, ttd_pelaksana_gambar, ttd_pelaksana_at = _slot_ttd('Pelaksana')
    ttd_team_leader, ttd_team_leader_nama, ttd_team_leader_gambar, ttd_team_leader_at = _slot_ttd('Team Leader')

    class Meta:
        verbose_name = 'Corrective Lead Measure'
        verbose_name_plural = 'Corrective Lead Measure'
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.nomor} — {self.judul_pendek}'

    def save(self, *args, **kwargs):
        if not self.nomor:
            self.nomor = _nomor_berikut(CorrectiveLM, 'CLM')
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return reverse('lm_korektif_detail', kwargs={'pk': self.pk})

    @property
    def judul_pendek(self):
        bagian = [self.jenis_sinyal, self.bay, self.nama_sinyal]
        return ' · '.join(b for b in bagian if b)

    def ringkas(self):
        return formulir.ringkas_korektif(self.jenis_sinyal, self.data)

    @property
    def lm_asal(self):
        """LM BASIC asal penelusuran, hanya bila masih ada."""
        return self.lm if self.lm_id and not self.lm.is_deleted else None

    # ── Penanda tangan: Pelaksana & Team Leader (urutan bebas), lalu Asisten Manager ──

    def nama_lama(self, slot):
        return {'pelaksana': self.pelaksana, 'team_leader': self.team_leader, 'am': self.mengetahui}[slot]

    @property
    def nama_pelaksana(self):
        return self.nama_slot('pelaksana')

    @property
    def nama_team_leader(self):
        return self.nama_slot('team_leader')

    @property
    def kaki_ttd(self):
        """Tiga kotak kaki formulir (halaman lihat & PDF): judul, slot TTD, nama."""
        return [{'judul': judul, 's': ttd.slot(self, s, label), 'nama': self.nama_slot(s)}
                for s, judul, label in self.SLOT_TTD]

    def belum_dipilih(self):
        return [label for s, _, label in self.SLOT_TTD if not self.dipilih(s)]

    @property
    def isi_siap(self):
        return bool(self.bay or self.nama_sinyal)
