from django.urls import path
from . import views
from . import views_tabel as tabel

urlpatterns = [
    path('setting/',                    views.setting_list,   name='setting_rele_list'),
    path('setting/tambah/',             views.setting_create, name='setting_rele_create'),
    path('setting/<hid:pk>/',           views.setting_detail, name='setting_rele_detail'),
    path('setting/<hid:pk>/edit/',      views.setting_update, name='setting_rele_update'),
    path('setting/<hid:pk>/submit/',    views.setting_submit, name='setting_rele_submit'),
    path('setting/<hid:pk>/verify/',    views.setting_verify, name='setting_rele_verify'),
    path('setting/<hid:pk>/revisi/',    views.setting_revisi, name='setting_rele_revisi'),
    path('gambar/',                     views.gambar_list,    name='gambar_rele_list'),
    path('gambar/tambah/',              views.gambar_create,  name='gambar_rele_create'),
    path('gambar/<hid:pk>/',            views.gambar_detail,  name='gambar_rele_detail'),
    path('gambar/<hid:pk>/edit/',       views.gambar_update,  name='gambar_rele_update'),

    # Tabel Data — tabel dinamis (dokumentasi/views_tabel.py)
    path('tabel/',                                       tabel.tabel_list,     name='tabel_data_list'),
    path('tabel/baru/',                                  tabel.tabel_baru,     name='tabel_data_baru'),
    path('tabel/<hid:pk>/',                              tabel.tabel_detail,   name='tabel_data_detail'),
    path('tabel/<hid:pk>/ubah/',                         tabel.tabel_ubah,     name='tabel_data_ubah'),
    path('tabel/<hid:pk>/ekspor/',                       tabel.tabel_ekspor,   name='tabel_data_ekspor'),
    path('tabel/<hid:pk>/hapus/',                        tabel.tabel_hapus,    name='tabel_data_hapus'),
    path('tabel/<hid:pk>/riwayat/',                      tabel.tabel_riwayat,  name='tabel_data_riwayat'),
    path('tabel/<hid:pk>/riwayat/<int:versi>/',          tabel.tabel_revisi,   name='tabel_data_revisi'),
    path('tabel/<hid:pk>/riwayat/<int:versi>/pulihkan/', tabel.tabel_pulihkan, name='tabel_data_pulihkan'),
]
