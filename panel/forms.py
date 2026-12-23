from django import forms
from django.utils import timezone

from devices.models import DeviceType, SiteLocation

from .models import Panel

_TEKS = {'class': 'form-control form-control-sm'}


class PanelForm(forms.ModelForm):
    class Meta:
        model = Panel
        fields = ['lokasi', 'untuk_peralatan', 'merk', 'tipe', 'asset_id',
                  'posisi', 'tahun_pasang', 'keterangan']
        widgets = {
            'lokasi': forms.Select(attrs={'class': 'form-select form-select-sm select-lokasi',
                                          'data-placeholder': 'Cari lokasi...'}),
            'untuk_peralatan': forms.TextInput(attrs={**_TEKS, 'list': 'saran-peralatan',
                                                      'placeholder': 'mis. RTU, Rectifier 48 V'}),
            'merk': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. Rittal'}),
            'tipe': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. TS 8'}),
            'asset_id': forms.TextInput(attrs={**_TEKS, 'inputmode': 'numeric'}),
            'posisi': forms.TextInput(attrs={**_TEKS, 'placeholder': 'mis. Ruang kontrol, +R05'}),
            'tahun_pasang': forms.NumberInput(attrs={**_TEKS, 'placeholder': 'mis. 2019'}),
            'keterangan': forms.Textarea(attrs={**_TEKS, 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['lokasi'].queryset = SiteLocation.objects.order_by('nama')
        self.fields['lokasi'].empty_label = ''

    def saran_peralatan(self):
        """Saran isian saja — peralatan di luar daftar tetap boleh diketik."""
        return DeviceType.objects.order_by('name').values_list('name', flat=True)

    def clean_asset_id(self):
        # Aturan yang sama dengan Asset ID di Peralatan (devices.forms).
        nilai = self.cleaned_data.get('asset_id') or ''
        if nilai and not nilai.isdigit():
            raise forms.ValidationError('Asset ID hanya boleh berisi angka.')
        return nilai

    def clean_tahun_pasang(self):
        tahun = self.cleaned_data.get('tahun_pasang')
        if tahun is not None and not 1950 <= tahun <= timezone.localdate().year:
            raise forms.ValidationError(f'Isi tahun antara 1950 dan {timezone.localdate().year}.')
        return tahun
