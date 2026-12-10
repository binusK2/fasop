from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver


@receiver(post_delete, sender='kwh_meter.FotoKwhMeter')
def _hapus_berkas_foto(sender, instance, **kwargs):
    """
    Buang berkas foto + thumbnail saat baris FotoKwhMeter benar-benar dihapus
    (site admin, atau ikut terhapus bersama meternya). Tombol hapus di halaman
    detail hanya soft delete dan sengaja membiarkan berkasnya supaya bisa
    dipulihkan — jadi di sinilah satu-satunya tempat berkas foto dibuang.

    Ditunda ke on_commit: kalau transaksi penghapusan dibatalkan, barisnya
    kembali dan berkasnya harus masih ada.
    """
    berkas = [(f.storage, f.name) for f in (instance.foto, instance.thumbnail) if f]
    if not berkas:
        return

    def _buang():
        for storage, nama in berkas:
            try:
                storage.delete(nama)
            except Exception:
                pass

    transaction.on_commit(_buang)
