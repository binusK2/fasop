from django.urls import path

from . import views

urlpatterns = [
    path('',                 views.panel_list,   name='panel_list'),
    path('tambah/',          views.panel_tambah, name='panel_tambah'),
    path('<hid:pk>/ubah/',   views.panel_ubah,   name='panel_ubah'),
    path('<hid:pk>/hapus/',  views.panel_hapus,  name='panel_hapus'),
]
