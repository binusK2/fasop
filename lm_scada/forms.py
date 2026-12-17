from django import forms

from devices.models import SiteLocation

from . import formulir
from .models import CorrectiveLM, LeadMeasure

_TEKS = {'class': 'form-control form-control-sm'}
_PILIH = {'class': 'form-select form-select-sm'}
JUMLAH_PELAKSANA = 5


class LeadMeasureForm(forms.ModelForm):
    """Data kepala & tanda tangan formulir LM BASIC. Isian bay diisi di editor.

    ``daftar_bay`` hanya ada saat membuat LM baru (``buat=True``)."""

    daftar_bay = forms.CharField(
        label='Daftar bay', required=False,
        widget=forms.Textarea(attrs={**_TEKS, 'rows': 5,
                                     'placeholder': 'Satu bay per baris, mis.\nOHL TELLO-1\nOHL TELLO-2\nTRAFO-1'}),
        help_text='Boleh dikosongkan dan ditambahkan nanti di halaman isian.')

    class Meta:
        model = LeadMeasure
        fields = ['lokasi', 'nama_gi', 'area', 'tegangan_kv', 'tanggal', 'mengetahui']
        widgets = {
            'lokasi': forms.Select(attrs={'class': 'form-select form-select-sm select-lokasi',
                                          'data-placeholder': 'Cari gardu induk...'}),
            'nama_gi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'Kosongkan = "GI " + nama lokasi'}),
            'area': forms.Select(attrs=_PILIH),
            'tegangan_kv': forms.Select(attrs=_PILIH),
            'tanggal': forms.DateInput(attrs={**_TEKS, 'type': 'date'}, format='%Y-%m-%d'),
            'mengetahui': forms.TextInput(attrs={**_TEKS, 'placeholder': 'Nama Assistant Manager Fasilitas Operasi'}),
        }

    def __init__(self, *args, buat=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['lokasi'].queryset = SiteLocation.objects.order_by('nama')
        self.fields['lokasi'].empty_label = ''
        self.fields['nama_gi'].required = False
        self.fields['tegangan_kv'].choices = [('', '—')] + LeadMeasure.TEGANGAN_CHOICES
        nama = list(self.instance.pelaksana or []) if self.instance.pk else []
        for i in range(JUMLAH_PELAKSANA):
            self.fields[f'pelaksana_{i + 1}'] = forms.CharField(
                label=f'Pelaksana {i + 1}', max_length=100, required=False,
                initial=nama[i] if i < len(nama) else '',
                widget=forms.TextInput(attrs=_TEKS))
        if not buat:
            del self.fields['daftar_bay']

    def pelaksana_fields(self):
        return [self[f'pelaksana_{i + 1}'] for i in range(JUMLAH_PELAKSANA)]

    def clean_daftar_bay(self):
        try:
            return formulir.daftar_bay(self.cleaned_data.get('daftar_bay'))
        except formulir.DataTidakValid as e:
            raise forms.ValidationError(str(e))

    def clean(self):
        data = super().clean()
        if not data.get('nama_gi') and data.get('lokasi'):
            nama = data['lokasi'].nama
            data['nama_gi'] = nama if nama.upper().startswith('GI ') else f'GI {nama}'
        nama = [formulir.teks(data.get(f'pelaksana_{i + 1}'), 'Pelaksana', 100)
                for i in range(JUMLAH_PELAKSANA)]
        data['pelaksana'] = [n for n in nama if n]
        return data

    def has_changed(self):
        return super().has_changed() or self.cleaned_data.get('pelaksana') != (self.instance.pelaksana or [])

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.pelaksana = self.cleaned_data['pelaksana']
        if commit:
            obj.save()
        return obj


class KorektifBaruForm(forms.ModelForm):
    class Meta:
        model = CorrectiveLM
        fields = ['jenis_sinyal', 'bay', 'nama_sinyal']
        widgets = {
            'jenis_sinyal': forms.Select(attrs=_PILIH),
            'bay': forms.TextInput(attrs={**_TEKS, 'list': 'lm-daftar-bay', 'placeholder': 'mis. TRAFO-1'}),
            'nama_sinyal': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. Remote Control CB'}),
        }
