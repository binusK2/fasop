from django.apps import AppConfig


class KwhMeterConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'kwh_meter'
    verbose_name = 'kWh Meter'

    def ready(self):
        from . import signals  # noqa: F401 — mendaftarkan receiver hapus berkas foto
