from django import forms

from devices.models import SiteLocation

from . import formulir
from .models import P2P

_TEKS = {'class': 'form-control form-control-sm'}


class P2PForm(forms.ModelForm):
    class Meta:
        model = P2P
        fields = ['lokasi', 'nama_gi', 'tanggal', 'pekerjaan',
                  'pengawas1_instansi', 'pengawas1_nama',
                  'pengawas2_instansi', 'pengawas2_nama',
                  'pelaksana_instansi', 'pelaksana_nama']
        widgets = {
            'lokasi': forms.Select(attrs={'class': 'form-select form-select-sm select-lokasi',
                                          'data-placeholder': 'Cari gardu induk...'}),
            'nama_gi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'Kosongkan = sama dengan nama lokasi'}),
            'tanggal': forms.DateInput(attrs={**_TEKS, 'type': 'date'}, format='%Y-%m-%d'),
            'pekerjaan': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. Penambahan bay SMLTR-3'}),
            'pengawas1_instansi': forms.TextInput(attrs=_TEKS),
            'pengawas1_nama': forms.TextInput(attrs=_TEKS),
            'pengawas2_instansi': forms.TextInput(attrs=_TEKS),
            'pengawas2_nama': forms.TextInput(attrs=_TEKS),
            'pelaksana_instansi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'PT ...'}),
            'pelaksana_nama': forms.TextInput(attrs=_TEKS),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['lokasi'].queryset = SiteLocation.objects.order_by('nama')
        self.fields['lokasi'].empty_label = ''
        self.fields['nama_gi'].required = False

    def clean(self):
        data = super().clean()
        if not data.get('nama_gi') and data.get('lokasi'):
            data['nama_gi'] = data['lokasi'].nama
        return data


class LembarBaruForm(forms.Form):
    jenis = forms.MultipleChoiceField(
        label='Formulir', choices=formulir.PILIHAN_JENIS,
        initial=[k for k, _ in formulir.PILIHAN_JENIS],
        widget=forms.CheckboxSelectMultiple)
    nama_bay = forms.CharField(
        label='Bay', max_length=100, required=False,
        widget=forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. SMLTR-3'}))
    isi_baku = forms.BooleanField(
        label='Isi dengan daftar point baku formulir', required=False, initial=True)
