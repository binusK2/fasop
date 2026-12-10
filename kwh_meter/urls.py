from django.urls import path

from . import views

app_name = 'kwh_meter'

urlpatterns = [
    path('',                              views.dashboard,        name='dashboard_aset'),
    path('meter/',                        views.meter_list,       name='meter_list'),
    path('meter/tambah/',                 views.meter_create,     name='meter_create'),
    path('meter/<hid:hid>/',              views.meter_detail,     name='meter_detail'),
    path('meter/<hid:hid>/edit/',         views.meter_edit,       name='meter_edit'),
    path('meter/<hid:hid>/hapus/',        views.meter_delete,     name='meter_delete'),
    path('meter/<hid:hid>/foto/',         views.foto_tambah,      name='foto_tambah'),
    path('foto/<hid:hid>/hapus/',         views.foto_hapus,       name='foto_hapus'),
    # Pembacaan: 404 selama KWH_PEMBACAAN_AKTIF mati (lihat pembacaan.pembacaan_aktif).
    path('meter/<hid:hid>/baca/',         views.pembacaan_tambah, name='pembacaan_tambah'),
    path('pembacaan/<hid:hid>/edit/',     views.pembacaan_edit,   name='pembacaan_edit'),
    path('pembacaan/<hid:hid>/hapus/',    views.pembacaan_hapus,  name='pembacaan_hapus'),
]
