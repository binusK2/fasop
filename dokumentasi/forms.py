from django import forms
from django.contrib.auth.models import User
from devices.models import Device
from .models import SettingRele, GambarDevice


class SettingReleForm(forms.ModelForm):
    class Meta:
        model = SettingRele
        fields = ['device', 'judul', 'tipe_setting', 'penyulang_bay',
                  'tanggal', 'file_setting', 'keterangan',
                  'checker', 'tanggal_cek']
        widgets = {
            'device':        forms.Select(attrs={'class': 'form-select', 'id': 'id_device'}),
            'judul':         forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Misal: Setting Rele OC/EF DS Tello Rev.2'}),
            'tipe_setting':  forms.Select(attrs={'class': 'form-select'}),
            'penyulang_bay': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Misal: Penyulang Tello / Bay 1'}),
            'tanggal':       forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'file_setting':  forms.FileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf,.xlsx,.xls,.ols,.rdb,.csv,.doc,.docx,.zip',
                'id': 'id_file_setting',
            }),
            'keterangan':    forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Catatan tambahan, acuan, referensi dokumen…'}),
            'checker':       forms.Select(attrs={'class': 'form-select'}),
            'tanggal_cek':   forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['device'].queryset = (
            Device.objects.filter(
                is_deleted=False,
                jenis__name__iregex=r'^(defense scheme|rele defense scheme|master trip|ufls)$',
            )
            .select_related('jenis')
            .order_by('lokasi', 'nama')
        )
        self.fields['device'].empty_label = '— Pilih Perangkat Rele —'
        self.fields['tipe_setting'].empty_label = '— Pilih Tipe Setting —'
        self.fields['checker'].queryset = (
            User.objects.filter(
                profile__role__in=('technician', 'asisten_manager')
            ).select_related('profile')
            .order_by('first_name', 'last_name')
        )
        self.fields['checker'].empty_label = '— Pilih Checker —'
        for f in ('checker', 'keterangan', 'tanggal_cek',
                  'file_setting', 'tipe_setting', 'penyulang_bay'):
            self.fields[f].required = False


class GambarDeviceForm(forms.ModelForm):
    class Meta:
        model = GambarDevice
        fields = ['device', 'judul', 'tipe', 'nomor_gambar', 'skala',
                  'tanggal', 'versi', 'file_gambar', 'keterangan',
                  'checker', 'tanggal_cek']
        widgets = {
            'device':       forms.Select(attrs={'class': 'form-select', 'id': 'id_device'}),
            'judul':        forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Misal: Wiring Diagram Panel C DS Tello'}),
            'tipe':         forms.Select(attrs={'class': 'form-select'}),
            'nomor_gambar': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Misal: DS-TELLO-WD-001'}),
            'skala':        forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Misal: 1:100 / NTS / A3'}),
            'tanggal':      forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
            'versi':        forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Rev.1 / v2.0'}),
            'file_gambar':  forms.FileInput(attrs={
                'class': 'form-control',
                'accept': '.pdf,.jpg,.jpeg,.png,.dwg,.dxf,.svg,.zip',
                'id': 'id_file_gambar',
            }),
            'keterangan':   forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Catatan tambahan, sumber gambar, referensi…'}),
            'checker':      forms.Select(attrs={'class': 'form-select'}),
            'tanggal_cek':  forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['device'].queryset = (
            Device.objects.filter(is_deleted=False)
            .select_related('jenis')
            .order_by('lokasi', 'nama')
        )
        self.fields['device'].empty_label = '— Pilih Perangkat —'
        self.fields['checker'].queryset = (
            User.objects.filter(
                profile__role__in=('technician', 'asisten_manager')
            ).select_related('profile')
            .order_by('first_name', 'last_name')
        )
        self.fields['checker'].empty_label = '— Pilih Checker —'
        for f in ('checker', 'versi', 'keterangan', 'tanggal_cek',
                  'file_gambar', 'nomor_gambar', 'skala'):
            self.fields[f].required = False


# ── Tabel Data ───────────────────────────────────────────────────────────────

from .tabel_data import MAKS_BARIS_BARU, MAKS_KOLOM  # noqa: E402

_KECIL = {'class': 'form-control form-control-sm'}


class TabelKosongForm(forms.Form):
    """Tabel baru: tentukan judul, berapa kolom, berapa baris."""
    judul = forms.CharField(max_length=200, label='Judul tabel',
                            widget=forms.TextInput(attrs={**_KECIL, 'placeholder': 'List IP IEC 104 RTU — Master Makassar'}))
    deskripsi = forms.CharField(required=False, label='Deskripsi',
                                widget=forms.Textarea(attrs={**_KECIL, 'rows': 2}))
    jumlah_kolom = forms.IntegerField(min_value=1, max_value=MAKS_KOLOM, initial=5,
                                      label='Jumlah kolom',
                                      widget=forms.NumberInput(attrs=_KECIL))
    jumlah_baris = forms.IntegerField(min_value=0, max_value=MAKS_BARIS_BARU, initial=10,
                                      label='Jumlah baris',
                                      widget=forms.NumberInput(attrs=_KECIL))


class TabelImporForm(forms.Form):
    """Tabel baru dari berkas Excel/CSV yang sudah ada."""
    berkas = forms.FileField(label='Berkas Excel / CSV',
                             widget=forms.ClearableFileInput(attrs={**_KECIL, 'accept': '.xlsx,.xlsm,.csv'}))
    judul = forms.CharField(max_length=200, required=False, label='Judul tabel',
                            help_text='Kosongkan untuk memakai nama berkas.',
                            widget=forms.TextInput(attrs=_KECIL))
    nama_sheet = forms.CharField(max_length=100, required=False, label='Nama sheet',
                                 help_text='Kosongkan untuk sheet yang aktif.',
                                 widget=forms.TextInput(attrs=_KECIL))
    baris_header = forms.IntegerField(min_value=1, max_value=1000, required=False,
                                      label='Baris header',
                                      help_text='Kosongkan untuk dicari otomatis.',
                                      widget=forms.NumberInput(attrs=_KECIL))
