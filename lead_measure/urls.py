from django.urls import path

from . import views

# Nama URL berawalan "lead_" — jangan "lm_": sidebar menandai menu LM SCADA aktif untuk
# setiap url_name berawalan "lm_".
urlpatterns = [
    path('telekomunikasi/', views.telekomunikasi, name='lead_tel'),
    path('telekomunikasi/baterai/<hid:pk>/ubah/', views.baterai_ubah, name='lead_tel_baterai_ubah'),
]
