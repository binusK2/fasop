from django import forms
from django.utils import timezone

from devices.models import SiteLocation

from .models import MonitoringBaterai, ScanKit


class MonitoringBateraiForm(forms.ModelForm):
    class Meta:
        model = MonitoringBaterai
        fields = ('status', 'tanggal_pasang', 'perangkat', 'keterangan')
        widgets = {
            'status': forms.Select(attrs={'class': 'form-select'}),
            'tanggal_pasang': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
            'perangkat': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'mis. merk / tipe sensor baterai'}),
            'keterangan': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }

    def clean(self):
        data = super().clean()
        # Progress dihitung per tahun dari tanggal terpasang — tanpa tanggal, GI itu tidak
        # bisa dimasukkan ke tahun mana pun dan diam-diam tidak terhitung.
        if data.get('status') == MonitoringBaterai.TERPASANG and not data.get('tanggal_pasang'):
            self.add_error('tanggal_pasang', 'Isi tanggal terpasang — progress dihitung per tahun dari tanggal ini.')
        if data.get('status') == MonitoringBaterai.TIDAK_TARGET and not (data.get('keterangan') or '').strip():
            self.add_error('keterangan', 'Tulis alasan GI ini tidak ditargetkan.')
        return data


class ScanKitForm(forms.ModelForm):
    """Isian satu kegiatan SCAN KIT (LM Prosis 2)."""

    class Meta:
        model = ScanKit
        fields = ('tanggal', 'jumlah', 'lokasi', 'pelaksana', 'ketidaksesuaian', 'tindak_lanjut')
        widgets = {
            'tanggal': forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
            'lokasi': forms.Select(attrs={'class': 'form-select'}),
            'jumlah': forms.NumberInput(attrs={'class': 'form-control', 'min': 1, 'max': 999}),
            'pelaksana': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Nama pelaksana, pisahkan dengan koma'}),
            'ketidaksesuaian': forms.Textarea(attrs={'class': 'form-control', 'rows': 3,
                                                     'placeholder': 'Kosongkan bila semua setting sesuai Grid Code'}),
            'tindak_lanjut': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .prosis import adalah_pembangkit

        # Pembangkit di atas, lokasi lain di bawahnya: SCAN KIT hampir selalu di pembangkit,
        # tapi setting proteksi pembangkit kadang diperiksa dari GI tempatnya terhubung.
        lokasi = list(SiteLocation.objects.order_by('nama'))
        kit = [(s.pk, s.nama) for s in lokasi if adalah_pembangkit(s.nama)]
        lain = [(s.pk, s.nama) for s in lokasi if not adalah_pembangkit(s.nama)]
        self.fields['lokasi'].choices = [('', '— pilih lokasi —'), ('Pembangkit', kit), ('Lokasi lain', lain)]
        self.fields['lokasi'].error_messages['required'] = 'Pilih lokasi kegiatan.'
        self.fields['pelaksana'].error_messages['required'] = 'Isi nama pelaksana.'

    def clean_tanggal(self):
        tanggal = self.cleaned_data['tanggal']
        if tanggal > timezone.localdate():
            raise forms.ValidationError('Tanggal scanning tidak boleh di masa depan.')
        if tanggal.year < 2020:
            raise forms.ValidationError('Tanggal terlalu lama.')
        return tanggal

    def clean_pelaksana(self):
        # Spasi ganda dirapatkan; isian kosong sudah ditolak sebagai "wajib" (CharField strip).
        return ' '.join(self.cleaned_data['pelaksana'].split())
