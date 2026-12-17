from django.urls import path

from . import views

urlpatterns = [
    path('', views.lm_list, name='lm_list'),
    # "LM baru" → pilih jenis formulir, lalu masing-masing form pembuatnya.
    path('baru/', views.lm_baru, name='lm_baru'),
    path('baru/basic/', views.lm_baru_basic, name='lm_baru_basic'),
    path('korektif/baru/', views.korektif_baru, name='lm_korektif_baru'),
    # LM BASIC
    path('<hid:pk>/', views.lm_detail, name='lm_detail'),
    path('<hid:pk>/ubah/', views.lm_ubah, name='lm_ubah'),
    path('<hid:pk>/isian/ubah/', views.lm_isian, name='lm_isian'),
    path('<hid:pk>/ekspor/', views.lm_ekspor, name='lm_ekspor'),
    path('<hid:pk>/hapus/', views.lm_hapus, name='lm_hapus'),
    path('<hid:pk>/pdf/', views.lm_pdf, name='lm_pdf'),
    path('<hid:pk>/ttd/', views.lm_ttd, name='lm_ttd'),
    path('<hid:pk>/ttd/batal/', views.lm_ttd_batal, name='lm_ttd_batal'),
    # Corrective LM
    path('korektif/<hid:pk>/', views.korektif_detail, name='lm_korektif_detail'),
    path('korektif/<hid:pk>/ubah/', views.korektif_ubah, name='lm_korektif_ubah'),
    path('korektif/<hid:pk>/data/ubah/', views.korektif_data, name='lm_korektif_data'),
    path('korektif/<hid:pk>/ekspor/', views.korektif_ekspor, name='lm_korektif_ekspor'),
    path('korektif/<hid:pk>/hapus/', views.korektif_hapus, name='lm_korektif_hapus'),
    path('korektif/<hid:pk>/pdf/', views.korektif_pdf, name='lm_korektif_pdf'),
    path('korektif/<hid:pk>/ttd/', views.korektif_ttd, name='lm_korektif_ttd'),
    path('korektif/<hid:pk>/ttd/batal/', views.korektif_ttd_batal, name='lm_korektif_ttd_batal'),
]
