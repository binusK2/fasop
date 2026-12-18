from django.urls import path

from . import views

# Nama URL berawalan "lead_" — jangan "lm_": sidebar menandai menu LM SCADA aktif untuk
# setiap url_name berawalan "lm_". Halaman target berakhiran /ubah/ supaya tertangkap
# pola tautan-ubah tes role Management.
urlpatterns = [
    path('', views.dashboard, name='lead_dashboard'),
    path('target/ubah/', views.target_ubah, name='lead_target_ubah'),
    path('telekomunikasi/', views.telekomunikasi, name='lead_tel'),
    path('telekomunikasi/baterai/<hid:pk>/ubah/', views.baterai_ubah, name='lead_tel_baterai_ubah'),
    path('prosis/', views.prosis, name='lead_pro'),
    path('prosis/scan-kit/baru/', views.scan_baru, name='lead_scan_baru'),
    path('prosis/scan-kit/<hid:pk>/ubah/', views.scan_ubah, name='lead_scan_ubah'),
    path('prosis/scan-kit/<hid:pk>/hapus/', views.scan_hapus, name='lead_scan_hapus'),
    path('prosis/scan-kit/<hid:pk>/ttd/', views.scan_ttd, name='lead_scan_ttd'),
    path('prosis/scan-kit/<hid:pk>/batal-ttd/', views.scan_batal_ttd, name='lead_scan_batal_ttd'),
]
