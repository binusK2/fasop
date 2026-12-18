from django import forms

from .models import MonitoringBaterai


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
