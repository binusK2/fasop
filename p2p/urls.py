from django.urls import path

from . import views

urlpatterns = [
    path('',                          views.p2p_list,      name='p2p_list'),
    path('baru/',                     views.p2p_baru,      name='p2p_baru'),
    path('<hid:pk>/',                 views.p2p_detail,    name='p2p_detail'),
    path('<hid:pk>/ubah/',            views.p2p_ubah,      name='p2p_ubah'),
    path('<hid:pk>/hapus/',           views.p2p_hapus,     name='p2p_hapus'),
    path('<hid:pk>/ekspor/',          views.p2p_ekspor,    name='p2p_ekspor'),
    path('<hid:pk>/pdf/',             views.p2p_pdf,       name='p2p_pdf'),
    path('<hid:pk>/ttd/',             views.p2p_ttd,       name='p2p_ttd'),
    path('<hid:pk>/ttd/batal/',       views.p2p_ttd_batal, name='p2p_ttd_batal'),
    path('<hid:pk>/lembar/tambah/',   views.lembar_tambah, name='p2p_lembar_tambah'),
    path('lembar/<hid:pk>/',          views.lembar_detail, name='p2p_lembar_detail'),
    path('lembar/<hid:pk>/ubah/',     views.lembar_ubah,   name='p2p_lembar_ubah'),
    path('lembar/<hid:pk>/ekspor/',   views.lembar_ekspor, name='p2p_lembar_ekspor'),
    path('lembar/<hid:pk>/pdf/',      views.lembar_pdf,    name='p2p_lembar_pdf'),
    path('lembar/<hid:pk>/hapus/',    views.lembar_hapus,  name='p2p_lembar_hapus'),
]
