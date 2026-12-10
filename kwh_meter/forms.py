from datetime import timedelta

from django import forms
from django.db import models
from django.utils import timezone

from devices.models import SiteLocation

from .foto import MultiFotoField
from .models import FotoKwhMeter, KwhMeter, PembacaanKwh, PemilikAset


def _gaya(form):
    """Kelas Bootstrap untuk semua widget — template cukup menggambar field-nya."""
    for nama, field in form.fields.items():
        w = field.widget
        if isinstance(w, (forms.Select, forms.SelectMultiple)):
            w.attrs.setdefault('class', 'form-select form-select-sm')
        elif isinstance(w, forms.ClearableFileInput):
            w.attrs.setdefault('class', 'form-control form-control-sm')
        else:
            w.attrs.setdefault('class', 'form-control form-control-sm')


class KwhMeterForm(forms.ModelForm):
    lokasi = forms.ModelChoiceField(
        queryset=SiteLocation.objects.order_by('nama'),
        label='Lokasi / GI',
        empty_label='— Pilih lokasi —',
        help_text='Master lokasi yang sama dengan Peralatan.',
    )
    pemilik = forms.ModelChoiceField(
        queryset=PemilikAset.objects.none(),   # diisi di __init__
        required=False,
        label='Pemilik Aset',
        empty_label='— Belum ditentukan —',
        help_text='Aset ini dimiliki oleh siapa. Pilihannya diatur Administrator di site admin.',
    )
    # Bukan field model: berkasnya disimpan sebagai FotoKwhMeter oleh view
    # (kwh_meter.foto.simpan_foto) setelah meternya tersimpan.
    foto_baru = MultiFotoField(
        label='Foto Peralatan',
        help_text='Bisa pilih beberapa sekaligus (JPG/PNG/WebP, maks 10 MB per foto). '
                  'Foto yang sudah ada dikelola di halaman detail.',
    )
    keterangan_foto = forms.CharField(
        max_length=200, required=False, label='Keterangan Foto',
        help_text='Berlaku untuk semua foto yang dipilih di atas.',
        widget=forms.TextInput(attrs={'list': 'saran-ket-foto',
                                      'placeholder': 'mis. Tampak depan'}),
    )

    class Meta:
        model = KwhMeter
        fields = [
            'lokasi', 'nama', 'pemilik', 'fungsi', 'status_operasi', 'nomor_meter',
            'merk', 'tipe', 'serial_number', 'jenis_meter', 'fasa', 'kelas_akurasi',
            'tegangan_nominal', 'arus_nominal', 'rasio_ct', 'rasio_pt', 'faktor_kali',
            'konstanta', 'komunikasi',
            'tahun_pasang', 'tanggal_tera', 'tera_berikutnya', 'nomor_segel',
            'keterangan',
        ]
        widgets = {
            'tanggal_tera': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'tera_berikutnya': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'keterangan': forms.Textarea(attrs={'rows': 3}),
            'faktor_kali': forms.NumberInput(attrs={'step': 'any', 'min': '0'}),
            'tahun_pasang': forms.NumberInput(attrs={'min': '1950', 'max': '2100'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _gaya(self)
        # TomSelect (base.html) memasang pencarian ke .select-lokasi.
        self.fields['lokasi'].widget.attrs['class'] = 'form-select form-select-sm select-lokasi'
        self.fields['kelas_akurasi'].choices = [('', '—')] + list(KwhMeter.KELAS_CHOICES)
        # Hanya pemilik aktif yang ditawarkan, tapi pemilik lama yang sudah
        # dinonaktifkan tetap terpilih saat meternya diedit — kalau tidak,
        # menyimpan form akan diam-diam mengosongkan pemiliknya.
        pemilik = PemilikAset.objects.filter(aktif=True)
        if self.instance.pk and self.instance.pemilik_id:
            pemilik = PemilikAset.objects.filter(
                models.Q(aktif=True) | models.Q(pk=self.instance.pemilik_id))
        self.fields['pemilik'].queryset = pemilik.order_by('urutan', 'nama')
        self.saran_keterangan_foto = FotoKwhMeter.SARAN_KETERANGAN

    def clean_serial_number(self):
        sn = (self.cleaned_data.get('serial_number') or '').strip()
        if sn:
            kembar = KwhMeter.objects.filter(is_deleted=False, serial_number__iexact=sn)
            if self.instance.pk:
                kembar = kembar.exclude(pk=self.instance.pk)
            lain = kembar.select_related('lokasi').first()
            if lain:
                raise forms.ValidationError(
                    f'Serial number ini sudah dipakai "{lain.nama}" di {lain.lokasi}.'
                )
        return sn

    def clean_faktor_kali(self):
        nilai = self.cleaned_data.get('faktor_kali')
        if nilai is not None and nilai <= 0:
            raise forms.ValidationError('Faktor kali harus lebih dari 0.')
        return nilai

    def clean(self):
        data = super().clean()
        tera, berikut = data.get('tanggal_tera'), data.get('tera_berikutnya')
        if tera and berikut and berikut <= tera:
            self.add_error('tera_berikutnya', 'Harus sesudah tanggal tera terakhir.')
        return data


class PembacaanKwhForm(forms.ModelForm):
    class Meta:
        model = PembacaanKwh
        fields = ['waktu_baca', *PembacaanKwh.FIELD_STAND, 'foto', 'catatan']
        widgets = {
            'waktu_baca': forms.DateTimeInput(attrs={'type': 'datetime-local'},
                                              format='%Y-%m-%dT%H:%M'),
            'catatan': forms.Textarea(attrs={'rows': 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _gaya(self)
        self.fields['waktu_baca'].input_formats = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M',
                                                   '%Y-%m-%dT%H:%M:%S']
        for f in PembacaanKwh.FIELD_STAND:
            self.fields[f].widget.attrs.update({'step': 'any', 'min': '0', 'inputmode': 'decimal'})
        if not self.instance.pk and not self.is_bound:
            self.initial.setdefault('waktu_baca', timezone.localtime().replace(second=0, microsecond=0))

    def clean(self):
        data = super().clean()
        if all(data.get(f) is None for f in PembacaanKwh.FIELD_STAND):
            raise forms.ValidationError('Isi minimal satu stand (kWh / kVARh).')
        for f in PembacaanKwh.FIELD_STAND:
            v = data.get(f)
            if v is not None and v < 0:
                self.add_error(f, 'Stand meter tidak boleh negatif.')
        waktu = data.get('waktu_baca')
        if waktu and waktu > timezone.now() + timedelta(minutes=5):
            self.add_error('waktu_baca', 'Waktu baca tidak boleh di masa depan.')
        return data
