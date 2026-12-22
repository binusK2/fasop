from django.urls import path
from django.views.generic import RedirectView
from . import views

urlpatterns = [
    path('', views.maintenance_list, name='maintenance_list'),
    path('maintenance/add/<hid:device_id>/', views.maintenance_create, name='maintenance_add_device'),
    path('api/pelaksana-search/', views.pelaksana_search, name='pelaksana_search'),
    path('maintenance/delete/<hid:pk>/', views.maintenance_delete, name='maintenance_delete'),
    path('update_status/<hid:pk>/', views.maintenance_update_status, name='maintenance_update_status'),
    path('view/<hid:pk>/', views.maintenance_detail, name='maintenance_view'),
    path('edit/<hid:pk>/', views.maintenance_edit, name='maintenance_edit'),

    # ✅ BARU: Laporan bulanan & Export
    path('report/', views.maintenance_report, name='maintenance_report'),
    path('export/', views.export_maintenance_excel, name='export_maintenance_excel'),
    path('berita-acara/', views.berita_acara_config, name='berita_acara_config'),
    path('berita-acara/excel/', views.berita_acara_excel, name='berita_acara_excel'),
    path('berita-acara/pdf/', views.berita_acara_pdf, name='berita_acara_pdf'),
    path('export-pdf/<hid:pk>/', views.export_maintenance_pdf, name='export_maintenance_pdf'),
    path('blank-pdf/<hid:device_id>/', views.blank_maintenance_pdf, name='blank_maintenance_pdf'),
    path('sign/<hid:pk>/', views.maintenance_sign, name='maintenance_sign'),
    path('catatan-am/<hid:pk>/', views.maintenance_catatan_am_edit, name='maintenance_catatan_am_edit'),
    path('profile/', views.profile_view, name='profile_view'),
    # Approval & Coverage
    path('approval/', views.maintenance_approval, name='maintenance_approval'),
    path('approval/ttd-massal/', views.maintenance_bulk_sign, name='maintenance_bulk_sign'),
    path('coverage/', views.maintenance_coverage, name='maintenance_coverage'),

    # Dashboard Catu Daya
    path('catu-daya/', views.catu_daya_dashboard, name='catu_daya_dashboard'),
    path('catu-daya/export/', views.catu_daya_export_excel, name='catu_daya_export_excel'),

    # Corrective Maintenance
    path('corrective/add/',                       views.corrective_add,                              name='corrective_add'),
    path('corrective/device/<hid:device_id>/',    lambda r, device_id: views.corrective_add(r, device_id=device_id),    name='corrective_add_device'),
    path('corrective/gangguan/<hid:gangguan_id>/', lambda r, gangguan_id: views.corrective_add(r, gangguan_id=gangguan_id), name='corrective_add_gangguan'),
    path('corrective/edit/<hid:pk>/',             views.corrective_edit, name='corrective_edit'),
    # Offline Form (download template & upload)
    path('offline/download/', views.offline_form_download, name='offline_form_download'),
    path('offline/upload/',   views.offline_form_upload,   name='offline_form_upload'),
    path('offline/<hid:pk>/validasi/', views.offline_form_validasi, name='offline_form_validasi'),
    path('offline/<hid:pk>/tolak/',    views.offline_form_tolak,    name='offline_form_tolak'),
    path('offline/<hid:pk>/hapus/',    views.offline_form_hapus,    name='offline_form_hapus'),
    path('offline/<hid:pk>/berkas/',   views.offline_form_berkas,   name='offline_form_berkas'),

    # Ekspor Data — Berita Acara (editor gabungan)
    path('ekspor/buat/',         views.ba_create,       name='ba_create'),
    path('ekspor/preview-live/', views.ba_preview_live, name='ba_preview_live'),
    path('ekspor/device-search/', views.ba_device_search, name='ba_device_search'),
    path('ekspor/upload/',       views.ba_upload,       name='ba_upload'),
    # Route editor per-jenis lama → dialihkan ke editor gabungan (nama dipertahankan)
    path('ekspor/pemasangan/',   RedirectView.as_view(pattern_name='ba_create', permanent=False), name='ba_pemasangan'),
    path('ekspor/pembongkaran/', RedirectView.as_view(pattern_name='ba_create', permanent=False), name='ba_pembongkaran'),
    path('ekspor/penggantian/',  RedirectView.as_view(pattern_name='ba_create', permanent=False), name='ba_penggantian'),
    path('ekspor/gangguan/',     RedirectView.as_view(pattern_name='ba_create', permanent=False), name='ba_gangguan'),

    # List & aksi BA
    path('ekspor/list/',                    views.ba_list,         name='ba_list'),
    path('ekspor/<hid:pk>/edit/',           views.ba_edit,         name='ba_edit'),
    path('ekspor/<hid:pk>/export/',         views.ba_export,       name='ba_export'),
    path('ekspor/<hid:pk>/preview/',        views.ba_preview,      name='ba_preview'),
    path('ekspor/<hid:pk>/hapus/',          views.ba_delete,       name='ba_delete'),
    path('ekspor/<hid:pk>/minta-ttd/',      views.ba_request_sign, name='ba_request_sign'),
    path('ekspor/<hid:pk>/batal-minta-ttd/', views.ba_cancel_request, name='ba_cancel_request'),
    path('ekspor/<hid:pk>/ttd-engineer/',   views.ba_sign_engineer,name='ba_sign_engineer'),
    path('ekspor/<hid:pk>/ttd-am/',         views.ba_sign_am,      name='ba_sign_am'),
]