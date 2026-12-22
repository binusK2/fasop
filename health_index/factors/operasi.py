"""
health_index/factors/operasi.py — Faktor Status Operasi
"""
from .base import BaseFactor


class StatusOperasiFactor(BaseFactor):
    key  = 'status_operasi'
    nama = 'Status Operasi'
    icon = 'bi-activity'

    def calculate(self, device, bobot_maks):
        if device.status_operasi == 'tidak_operasi':
            return self._result(
                device.get_status_operasi_display(),
                'Peralatan rusak / tidak beroperasi',
                bobot_maks, 'danger', bobot_maks
            )
        keterangan = {
            'standby_on': 'Peralatan menyala, fungsinya belum digunakan',
            'standby_off': 'Peralatan sengaja dimatikan — tidak ikut rata-rata Health Index',
        }.get(device.status_operasi, 'Peralatan beroperasi normal')
        return self._result(
            device.get_status_operasi_display(),
            keterangan,
            0, 'good', bobot_maks
        )
