"""
URL configuration for fasop project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.urls import path, re_path, include, register_converter
from django.contrib.auth import views as auth_views
from django.conf.urls.static import static
from django.views.defaults import page_not_found
from devices.views import fo_public
from fasop import client_ip, pwa_views, situs_views
from fasop.converters import HashIdConverter

register_converter(HashIdConverter, 'hid')

handler404 = 'django.views.defaults.page_not_found'

urlpatterns = [
    path('secure-panel/', admin.site.urls),
    # Verifikasi Google Search Console — hanya nama di GOOGLE_SITE_VERIFICATION.
    re_path(r'^(?P<nama>google[0-9a-zA-Z]+\.html)$', situs_views.google_verifikasi,
            name='google_verifikasi'),
    # Diagnosa IP klien di belakang proxy — superuser saja (lihat fasop/client_ip.py).
    path('cek-ip/', client_ip.cek_ip, name='cek_ip'),
    path('', include('devices.urls')),
    path('maintenance/', include('maintenance.urls')),
    path('gangguan/', include('gangguan.urls')),
    path('health-index/', include('health_index.urls')),
    path('notifikasi/', include('notifikasi.urls')),
    path('jadwal/', include('jadwal.urls')),

    # REST API — untuk integrasi n8n / Google Sheets
    path('api/v1/', include('api.urls')),

    # Gudang — alat uji & spare part
    path('gudang/', include('gudang.urls')),

    # kWh Meter — sistem aset terpisah dari Peralatan (role Meter, Teknisi, superuser)
    path('kwh-meter/', include('kwh_meter.urls')),

    # Panel — data pelengkap, bukan aset dan tanpa pemeliharaan
    path('panel/', include('panel.urls')),

    # Inservice Inspection — role Operator
    path('inspection/', include('inspection.urls')),

    # Opsis — Monitoring Pembangkit (role Opsis)
    path('opsis/logsheet/', include('logsheet.urls')),
    path('opsis/', include('opsis.urls')),

    # Device Monitor — Status RTU Realtime + Availability + Zabbix (host status)
    path('device-mon/', include('device_mon.urls')),

    # Kinerja SCADATEL — uptime harian ANALOG/DIGITAL dari OFDB up2bmakassar (read-only)
    path('kinerja-scadatel/', include('up2bmakassar.urls')),

    # Common Enemy — Masalah kronik / berulang pada peralatan
    path('common-enemy/', include('common_enemy.urls')),

    # Dokumentasi — Setting Rele & Gambar/Wiring Diagram
    path('dokumentasi/', include('dokumentasi.urls')),
    path('p2p-scada/', include('p2p.urls')),
    path('lm-scada/', include('lm_scada.urls')),
    path('lead-measure/', include('lead_measure.urls')),

    # SCADA Availability — RTU Availability & RCD Success Rate
    path('scada-av/', include('scada_av.urls')),

    # Audit Log — superuser only
    path('audit-log/', include('auditlog.urls')),

    # Live Streaming — pemeliharaan lapangan (role Teknisi & Asisten Manager)
    path('streaming/', include('streaming.urls')),

    # Public FO page — tanpa login (QR scan)
    path('fo/public/<str:token>/', fo_public, name='fo_public'),

    # PWA — service worker (scope root), manifest, & halaman offline
    path('service-worker.js', pwa_views.service_worker, name='service_worker'),
    path('manifest.webmanifest', pwa_views.manifest, name='pwa_manifest'),
    path('offline/', pwa_views.offline, name='pwa_offline'),

    path('login/', auth_views.LoginView.as_view(template_name='registration/login.html'), name='login'),
    path('logout/', auth_views.LogoutView.as_view(), name='logout'),
    path('ganti-password/', include('devices.urls_auth')),

    

]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)