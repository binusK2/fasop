from django import forms
from django.contrib.auth.models import User

from devices import ttd
from devices.models import SiteLocation

from . import formulir
from .models import CorrectiveLM, LeadMeasure

_TEKS = {'class': 'form-control form-control-sm'}
_PILIH = {'class': 'form-select form-select-sm'}
_LOKASI = forms.Select(attrs={'class': 'form-select form-select-sm select-lokasi',
                              'data-placeholder': 'Cari gardu induk...'})


def nama_gi_bawaan(lokasi):
    """Nama GI di formulir bila dikosongkan: "GI " + nama lokasi."""
    nama = lokasi.nama
    return nama if nama.upper().startswith('GI ') else f'GI {nama}'


def _siapkan_lokasi(form):
    form.fields['lokasi'].queryset = SiteLocation.objects.order_by('nama')
    form.fields['lokasi'].empty_label = ''
    form.fields['nama_gi'].required = False


LABEL_ROLE = {'asisten_manager': 'Asisten Manager', 'technician': 'Teknisi'}


def pilihan_penanda_tangan(roles):
    """User aktif ber-role ``roles``, dikelompokkan per role (urutan ``roles``) lalu per nama
    tampilan — nama yang sama dengan yang tercetak di kotak tanda tangan."""
    users = list(User.objects.filter(is_active=True, profile__role__in=roles).select_related('profile'))
    users.sort(key=lambda u: (roles.index(u.profile.role), ttd.nama_ttd(u).lower()))
    pilihan = [('', '— pilih —')]
    for role in roles:
        isi = [(u.pk, ttd.nama_ttd(u)) for u in users if u.profile.role == role]
        if not isi:
            continue
        if len(roles) > 1:
            pilihan.append((LABEL_ROLE.get(role, role), isi))
        else:
            pilihan.extend(isi)
    return pilihan


class _PenandaTangan:
    """Pemilih penanda tangan (``user_<slot>``) sebuah formulir LM SCADA: pilihan dari
    ``model.ROLE_PILIHAN``, satu orang tidak boleh mengisi dua kotak, dan pelaksana pertama
    bawaan = pembuat formulir (bila Teknisi). Boleh dikosongkan dulu — formulir baru bisa
    ditandatangani setelah penanda tangannya dipilih (``model.siap_ttd``)."""

    def _siapkan_penanda_tangan(self, buat, pembuat):
        model = self._meta.model
        for slot, _, label in model.SLOT_TTD:
            f = f'user_{slot}'
            roles = model.ROLE_PILIHAN[slot]
            fld = self.fields[f]
            fld.queryset = User.objects.filter(is_active=True, profile__role__in=roles)
            fld.choices = pilihan_penanda_tangan(roles)
            fld.widget.attrs.update(_PILIH)
            fld.help_text = ' atau '.join(LABEL_ROLE.get(r, r) for r in roles)
            # Penanda tangan lama yang kini nonaktif/berganti role tetap terlihat terpilih,
            # supaya menyimpan form tidak diam-diam mengosongkannya.
            lama = getattr(self.instance, f'{f}_id', None)
            if lama and not fld.queryset.filter(pk=lama).exists():
                fld.queryset = User.objects.filter(pk=lama) | fld.queryset
                fld.choices = [*fld.choices, (lama, f'{ttd.nama_ttd(getattr(self.instance, f))} (tidak aktif)')]
        pertama = self.fields[f'user_{model.SLOT_TTD[0][0]}']
        if buat and pembuat and not self.is_bound and pertama.queryset.filter(pk=pembuat.pk).exists():
            self.initial.setdefault(f'user_{model.SLOT_TTD[0][0]}', pembuat.pk)

    def penanda_tangan(self):
        """Pemilih per kotak + nama ketikan lama (formulir dari sebelum penanda tangan dipilih)."""
        model = self._meta.model
        hasil = []
        for slot, _, label in model.SLOT_TTD:
            lama = self.instance.nama_lama(slot) if self.instance.pk else ''
            hasil.append({'f': self[f'user_{slot}'], 'slot': slot,
                          'lama': '' if getattr(self.instance, f'user_{slot}_id', None) else lama})
        return hasil

    def _cek_dobel(self, data):
        """Dua tanda tangan dari satu orang tidak memeriksa apa pun."""
        dilihat = {}
        for f in self._meta.model.field_user():
            u = data.get(f)
            if u is None:
                continue
            if u.pk in dilihat:
                self.add_error(f, f'Sudah dipilih sebagai {self.fields[dilihat[u.pk]].label} — pilih orang lain.')
            else:
                dilihat[u.pk] = f


class LeadMeasureForm(_PenandaTangan, forms.ModelForm):
    """Data kepala & penanda tangan formulir LM BASIC. Isian bay diisi di editor.

    ``daftar_bay`` hanya ada saat membuat LM baru (``buat=True``). Penanda tangan:
    PELAKSANA 1–5 (Teknisi) dan Mengetahui (Asisten Manager atau Teknisi)."""

    daftar_bay = forms.CharField(
        label='Daftar bay', required=False,
        widget=forms.Textarea(attrs={**_TEKS, 'rows': 5,
                                     'placeholder': 'Satu bay per baris, mis.\nOHL TELLO-1\nOHL TELLO-2\nTRAFO-1'}),
        help_text='Boleh dikosongkan dan ditambahkan nanti di halaman isian.')

    class Meta:
        model = LeadMeasure
        fields = ['lokasi', 'nama_gi', 'area', 'tegangan_kv', 'tanggal', *LeadMeasure.field_user()]
        widgets = {
            'lokasi': _LOKASI,
            'nama_gi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'Kosongkan = "GI " + nama lokasi'}),
            'area': forms.Select(attrs=_PILIH),
            'tegangan_kv': forms.Select(attrs=_PILIH),
            'tanggal': forms.DateInput(attrs={**_TEKS, 'type': 'date'}, format='%Y-%m-%d'),
        }

    def __init__(self, *args, buat=False, pembuat=None, **kwargs):
        super().__init__(*args, **kwargs)
        _siapkan_lokasi(self)
        self.fields['tegangan_kv'].choices = [('', '—')] + LeadMeasure.TEGANGAN_CHOICES
        self._siapkan_penanda_tangan(buat, pembuat)
        if not buat:
            del self.fields['daftar_bay']

    def clean_daftar_bay(self):
        try:
            return formulir.daftar_bay(self.cleaned_data.get('daftar_bay'))
        except formulir.DataTidakValid as e:
            raise forms.ValidationError(str(e))

    def clean(self):
        data = super().clean()
        if not data.get('nama_gi') and data.get('lokasi'):
            data['nama_gi'] = nama_gi_bawaan(data['lokasi'])
        self._cek_dobel(data)
        return data


class KorektifForm(_PenandaTangan, forms.ModelForm):
    """Data kepala Corrective LM. Isian daftar periksa diisi di editor.

    ``buat=True``: formulir baru (gardu induk + tanggal + sinyal yang ditelusuri).
    Selain itu "Ubah Data": gardu induk dan penanda tangan — sinyal & tanggal
    diubah dari editor, supaya satu field tidak punya dua tempat simpan.
    Penanda tangan: Pelaksana & Team Leader (Teknisi), Mengetahui (Asisten
    Manager atau Teknisi)."""

    FIELD_USER = tuple(CorrectiveLM.field_user())

    class Meta:
        model = CorrectiveLM
        fields = ['lokasi', 'nama_gi', 'area', 'tanggal', 'jenis_sinyal', 'bay', 'nama_sinyal',
                  *CorrectiveLM.field_user()]
        widgets = {
            'lokasi': _LOKASI,
            'nama_gi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'Kosongkan = "GI " + nama lokasi'}),
            'area': forms.Select(attrs=_PILIH),
            'tanggal': forms.DateInput(attrs={**_TEKS, 'type': 'date'}, format='%Y-%m-%d'),
            'jenis_sinyal': forms.Select(attrs=_PILIH),
            'bay': forms.TextInput(attrs={**_TEKS, 'list': 'lm-daftar-bay', 'placeholder': 'mis. TRAFO-1'}),
            'nama_sinyal': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. PMT, KONTROL CLOSE'}),
        }

    def __init__(self, *args, buat=False, pembuat=None, **kwargs):
        super().__init__(*args, **kwargs)
        _siapkan_lokasi(self)
        if not buat:
            for f in ('tanggal', 'jenis_sinyal', 'bay', 'nama_sinyal'):
                del self.fields[f]
        self._siapkan_penanda_tangan(buat, pembuat)

    def clean(self):
        data = super().clean()
        if not data.get('nama_gi') and data.get('lokasi'):
            data['nama_gi'] = nama_gi_bawaan(data['lokasi'])
        for f, label, maks in (('bay', 'Bay / Peralatan', 100), ('nama_sinyal', 'Nama Sinyal / Point', 150)):
            if f in self.fields:
                try:
                    data[f] = formulir.teks(data.get(f), label, maks)
                except formulir.DataTidakValid as e:
                    self.add_error(f, str(e))
        self._cek_dobel(data)
        return data
