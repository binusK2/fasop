from django.contrib import admin, messages
from django.contrib.admin.views.autocomplete import AutocompleteJsonView
from django.contrib.admin.widgets import AutocompleteSelect, RelatedFieldWidgetWrapper
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from .models import (AmbangDcmon, SnapDcmon, RTU, RTULog, RTUAlertLog, ZabbixInstance, ZabbixHost,
                     ZabbixEventLog, ZabbixWebhookLog, ZabbixGroup, ZabbixAlertLog)


LOG_TERAKHIR = 20


def tabel_log(log, induk, kolom):
    """
    Tabel bacaan berisi LOG_TERAKHIR baris log terbaru + tautan ke semuanya.

    Sengaja bukan inline: inline mengirim isian tersembunyi untuk SETIAP baris
    log saat Save (max_num tidak membatasi baris yang sudah ada). Begitu lewat
    DATA_UPLOAD_MAX_NUMBER_FIELDS (1000), sekitar 325 log, Django menjawab Bad
    Request 400 dan host/RTU itu tidak bisa disimpan lagi.
    """
    opts = log.model._meta
    field = {k: opts.get_field(k) for k in kolom}

    def isi(baris, nama):
        if field[nama].choices:
            return getattr(baris, f'get_{nama}_display')()
        nilai = getattr(baris, nama)
        if nilai is True or nilai is False:
            return 'Ya' if nilai else 'Tidak'
        if hasattr(nilai, 'tzinfo'):
            return f'{timezone.localtime(nilai):%d-%m-%Y %H:%M:%S}'
        return '—' if nilai in (None, '') else nilai

    baris = list(log.all()[:LOG_TERAKHIR])      # Meta.ordering: terbaru dulu
    if not baris:
        return 'Belum ada log.'
    url = reverse(f'admin:{opts.app_label}_{opts.model_name}_changelist')
    return format_html(
        '<table><thead><tr>{}</tr></thead><tbody>{}</tbody></table>'
        '<p><a href="{}?{}__id__exact={}">Lihat semua log</a></p>',
        format_html_join('', '<th>{}</th>', ((str(field[k].verbose_name).capitalize(),) for k in kolom)),
        format_html_join('', '<tr>{}</tr>', (
            (format_html_join('', '<td>{}</td>', ((isi(b, k),) for k in kolom)),) for b in baris)),
        url, log.field.name, induk.pk,
    )


@admin.register(RTU)
class RTUAdmin(admin.ModelAdmin):
    list_display  = ('nama', 'lokasi', 'state', 'state_sejak', 'urutan', 'aktif', 'wa_alert')
    list_editable = ('lokasi', 'urutan', 'aktif', 'wa_alert')
    list_display_links = ('nama',)
    list_filter   = ('state', 'aktif', 'wa_alert')
    search_fields = ('nama', 'lokasi')
    readonly_fields = ('state', 'state_sejak', 'log_state')

    @admin.display(description='Log state terakhir')
    def log_state(self, obj):
        return tabel_log(obj.logs, obj, ('state', 'mulai', 'selesai', 'durasi_menit')) if obj.pk else '—'


@admin.register(RTULog)
class RTULogAdmin(admin.ModelAdmin):
    list_display  = ('rtu', 'state', 'mulai', 'selesai', 'durasi_menit')
    list_filter   = ('state', 'rtu')
    date_hierarchy = 'mulai'
    readonly_fields = ('rtu', 'state', 'mulai', 'selesai', 'durasi_menit')
    ordering      = ('-mulai',)


@admin.register(RTUAlertLog)
class RTUAlertLogAdmin(admin.ModelAdmin):
    list_display  = ('rtu', 'jenis', 'terkirim', 'keterangan', 'created_at')
    list_filter   = ('jenis', 'terkirim', 'rtu')
    date_hierarchy = 'created_at'
    search_fields = ('rtu__nama', 'keterangan', 'pesan')
    readonly_fields = ('rtu', 'jenis', 'pesan', 'terkirim', 'keterangan', 'created_at')
    ordering      = ('-created_at',)


@admin.register(ZabbixInstance)
class ZabbixInstanceAdmin(admin.ModelAdmin):
    list_display = ('nama', 'kode', 'url_efektif', 'urutan', 'aktif')
    list_editable = ('urutan', 'aktif')
    list_display_links = ('nama',)
    list_filter = ('aktif',)
    search_fields = ('nama', 'kode')
    actions = ('uji_koneksi',)

    fieldsets = (
        (None, {'fields': ('kode', 'nama', 'urutan', 'aktif')}),
        ('Koneksi Zabbix API', {
            'fields': ('api_url', 'api_token', 'api_user', 'api_password',
                       'api_timeout', 'host_groups'),
            'description': (
                'Kosongkan seluruh field di sini untuk memakai ZABBIX_API_* dari <code>.env</code> '
                '(perilaku bawaan instansi pertama, "Zabbix Telkom"). Instansi baru umumnya perlu '
                'mengisi sendiri karena server Zabbix-nya berbeda.'
            ),
        }),
        ('Webhook (push realtime)', {
            'fields': ('webhook_token',),
            'description': (
                'Kosong = jatuh ke <code>ZABBIX_WEBHOOK_TOKEN</code> di <code>.env</code>. URL webhook '
                'instansi ini: <code>/device-mon/zabbix/&lt;kode&gt;/webhook/</code>.'
            ),
        }),
        ('Blast WhatsApp', {'fields': ('wa_chat_ids',)}),
    )

    def url_efektif(self, obj):
        return obj.api_url_efektif() or '—'
    url_efektif.short_description = 'URL API Efektif'

    @admin.action(description='Uji koneksi Zabbix API sekarang')
    def uji_koneksi(self, request, queryset):
        from device_mon.zabbix_api import ZabbixAPIError

        for instansi in queryset:
            try:
                hosts = instansi.client().get_hosts(group_names=instansi.host_groups_list())
                self.message_user(
                    request, f'{instansi.nama}: OK, {len(hosts)} host terbaca dari '
                             f'{instansi.api_url_efektif() or "(URL kosong)"}.',
                    messages.SUCCESS,
                )
            except ZabbixAPIError as e:
                self.message_user(request, f'{instansi.nama}: GAGAL — {e}', messages.ERROR)
            except Exception as e:
                self.message_user(request, f'{instansi.nama}: GAGAL tak terduga — {e}', messages.ERROR)


def label_perangkat(device):
    """Nama saja tidak cukup: 'BCU_KOPEL' dan sejenisnya ada di puluhan lokasi."""
    label = f'{device.nama} — {device.lokasi or "tanpa lokasi"}'
    return f'{label} (dihapus)' if device.is_deleted else label


class PilihanPerangkatView(AutocompleteJsonView):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)

    def serialize_result(self, obj, to_field_name):
        return {**super().serialize_result(obj, to_field_name), 'text': label_perangkat(obj)}


class PilihanPerangkat(AutocompleteSelect):
    def get_url(self):
        return reverse(f'{self.admin_site.name}:device_mon_zabbixhost_pilihan_perangkat')


@admin.register(ZabbixHost)
class ZabbixHostAdmin(admin.ModelAdmin):
    list_display = ('nama', 'lokasi', 'device', 'instance', 'zabbix_hostid', 'state', 'severity',
                    'state_sejak', 'urutan', 'aktif', 'wa_alert', 'wa_min_severity')
    list_editable = ('lokasi', 'device', 'urutan', 'aktif', 'wa_alert', 'wa_min_severity')
    # Tiap baris mengirim 7 isian; jumlah baris dijaga supaya satu halaman
    # tetap di bawah DATA_UPLOAD_MAX_NUMBER_FIELDS (1000).
    list_per_page = 50
    list_max_show_all = 100
    list_display_links = ('nama',)
    list_filter = ('instance', 'state', 'aktif', 'lokasi', 'wa_alert', 'wa_min_severity')
    search_fields = ('nama', 'zabbix_host', 'zabbix_hostid', 'lokasi__nama')
    # autocomplete: dropdown search-as-you-type, bukan pilihan bebas - 'lokasi'
    # butuh SiteLocationAdmin.search_fields (sudah ada, lihat devices/admin.py).
    autocomplete_fields = ('device', 'lokasi')
    # 'groups' readonly: SELALU ditimpa ulang oleh sync_zabbix dari Host Group
    # di Zabbix, jadi edit manual di sini pasti hilang. Untuk mengelompokkan
    # tampilan dashboard, pakai Grup Host Zabbix (ZabbixGroup) yang manual.
    readonly_fields = ('groups', 'state', 'severity', 'problem_name',
                       'state_sejak', 'last_synced_at', 'log_blast', 'log_state')
    actions = ('aktifkan_blast', 'matikan_blast', 'kirim_uji_wa')

    fieldsets = (
        (None, {
            'fields': ('instance', 'zabbix_hostid', 'zabbix_host', 'nama', 'device', 'lokasi',
                       'groups', 'urutan', 'aktif'),
        }),
        ('Blast WhatsApp', {
            'fields': ('wa_alert', 'wa_min_severity', 'wa_chat_ids'),
            'description': (
                'Pilih host mana yang transisinya dikirim ke grup WhatsApp lewat WAHA. '
                'Butuh <code>WA_ALERT_ENABLED=True</code> di <code>.env</code>. '
                'Tujuan default diambil dari <code>WA_CHAT_IDS_ZABBIX</code>; isi '
                '"Grup WA Khusus" hanya kalau host ini perlu grup yang berbeda. '
                'Pakai action "Kirim pesan uji WA" di daftar host untuk mengetes tujuan '
                'tanpa menunggu problem betulan.'
            ),
        }),
        ('State terkini (otomatis)', {
            'fields': ('state', 'severity', 'problem_name', 'state_sejak', 'last_synced_at'),
        }),
        ('Riwayat', {'fields': ('log_blast', 'log_state')}),
    )

    @admin.display(description='Blast WA terakhir')
    def log_blast(self, obj):
        return tabel_log(obj.alerts, obj, ('created_at', 'jenis', 'terkirim', 'keterangan')) if obj.pk else '—'

    @admin.display(description='Log state terakhir')
    def log_state(self, obj):
        return tabel_log(obj.logs, obj, ('state', 'severity', 'problem_name', 'source', 'mulai',
                                         'selesai', 'durasi_menit')) if obj.pk else '—'

    def get_urls(self):
        view = PilihanPerangkatView.as_view(admin_site=self.admin_site)
        return [
            path('pilihan-perangkat/', self.admin_site.admin_view(view),
                 name='device_mon_zabbixhost_pilihan_perangkat'),
        ] + super().get_urls()

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name != 'device':
            return super().formfield_for_foreignkey(db_field, request, **kwargs)
        kwargs['widget'] = PilihanPerangkat(db_field, self.admin_site)
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        field.label_from_instance = label_perangkat
        return field

    def get_changelist_formset(self, request, **kwargs):
        # Ikon tambah/ubah/hapus di samping tiap pilihan hanya berguna di halaman
        # host; di daftar ia berulang di setiap baris.
        formset = super().get_changelist_formset(request, **kwargs)
        for nama in ('lokasi', 'device'):
            field = formset.form.base_fields.get(nama)
            if field and isinstance(field.widget, RelatedFieldWidgetWrapper):
                field.widget = field.widget.widget
        return formset

    @admin.action(description='Aktifkan blast WhatsApp')
    def aktifkan_blast(self, request, queryset):
        n = queryset.update(wa_alert=True)
        self.message_user(request, f'{n} host diaktifkan untuk blast WhatsApp.',
                          messages.SUCCESS)

    @admin.action(description='Matikan blast WhatsApp')
    def matikan_blast(self, request, queryset):
        n = queryset.update(wa_alert=False)
        self.message_user(request, f'{n} host dimatikan dari blast WhatsApp.',
                          messages.SUCCESS)

    @admin.action(description='Kirim pesan uji WA ke tujuan host terpilih')
    def kirim_uji_wa(self, request, queryset):
        from device_mon.notifications import kirim_wa, zbx_targets

        for host in queryset:
            chat_ids = zbx_targets(host)
            if not chat_ids:
                self.message_user(
                    request,
                    f'{host.nama}: tujuan WA kosong - isi WA_CHAT_IDS_ZABBIX di .env '
                    f'atau kolom "Grup WA Khusus".',
                    messages.WARNING,
                )
                continue

            now = timezone.localtime(timezone.now())
            pesan = (
                '\U0001F514 *Tes Blast Zabbix FASOP*\n'
                f'Perangkat : {host.nama}\n'
                f'Lokasi    : {host.lokasi.nama if host.lokasi else "-"}\n'
                f'Waktu     : {now:%d-%m-%Y %H:%M:%S}\n'
                '\n_Pesan uji - bukan gangguan._'
            )
            terkirim, total, ket = kirim_wa(pesan, chat_ids=chat_ids)
            if terkirim:
                self.message_user(request, f'{host.nama}: terkirim ke {terkirim}/{total} grup.',
                                  messages.SUCCESS)
            else:
                self.message_user(request, f'{host.nama}: gagal kirim (0/{total}). {ket}',
                                  messages.ERROR)


@admin.register(ZabbixAlertLog)
class ZabbixAlertLogAdmin(admin.ModelAdmin):
    list_display = ('host', 'jenis', 'terkirim', 'keterangan', 'created_at')
    list_filter = ('host__instance', 'jenis', 'terkirim', 'host')
    date_hierarchy = 'created_at'
    search_fields = ('host__nama', 'keterangan', 'pesan')
    readonly_fields = ('host', 'jenis', 'pesan', 'terkirim', 'keterangan', 'created_at')
    ordering = ('-created_at',)


@admin.register(ZabbixEventLog)
class ZabbixEventLogAdmin(admin.ModelAdmin):
    list_display = ('host', 'state', 'severity', 'source', 'mulai', 'selesai', 'durasi_menit')
    list_filter = ('host__instance', 'state', 'source', 'severity')
    date_hierarchy = 'mulai'
    search_fields = ('host__nama', 'problem_name', 'zabbix_eventid')
    readonly_fields = ('host', 'state', 'severity', 'problem_name', 'zabbix_eventid',
                       'source', 'mulai', 'selesai', 'durasi_menit')
    ordering = ('-mulai',)


@admin.register(ZabbixWebhookLog)
class ZabbixWebhookLogAdmin(admin.ModelAdmin):
    list_display = ('received_at', 'ok', 'instance', 'host', 'keterangan')
    list_filter = ('ok', 'instance')
    date_hierarchy = 'received_at'
    search_fields = ('keterangan', 'payload', 'host__nama')
    readonly_fields = ('received_at', 'ok', 'instance', 'host', 'keterangan', 'payload')
    ordering = ('-received_at',)


@admin.register(ZabbixGroup)
class ZabbixGroupAdmin(admin.ModelAdmin):
    list_display = ('nama', 'instance', 'jumlah_host', 'seksi_kesiapan', 'urutan', 'aktif')
    list_editable = ('seksi_kesiapan', 'urutan', 'aktif')
    list_display_links = ('nama',)
    list_filter = ('instance', 'aktif', 'seksi_kesiapan')
    search_fields = ('nama', 'keterangan')
    # Widget dua-kolom "available / chosen" dengan kotak pencarian — pola yang
    # sama dengan ULTGAdmin.lokasi di devices/admin.py.
    filter_horizontal = ('hosts',)

    def jumlah_host(self, obj):
        return obj.hosts.count()
    jumlah_host.short_description = 'Jumlah Host'

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        """
        Sembunyikan host yang sudah masuk grup LAIN dari daftar "Available",
        supaya satu host tidak tanpa sengaja terhitung di dua grup sekaligus.
        Host milik grup yang sedang dibuka tetap muncul (di kolom "Chosen"),
        jadi bisa dilepas kembali kalau perlu. Untuk grup yang sudah ada,
        daftar host juga dipersempit ke instansi Zabbix milik grup itu sendiri
        — grup "Zabbix Prosis" tidak perlu menampilkan host Telkom.

        Pola yang sama dengan ULTGAdmin.formfield_for_manytomany di
        devices/admin.py.
        """
        if db_field.name == 'hosts':
            obj_id = request.resolver_match.kwargs.get('object_id')
            milik_grup_lain = ZabbixGroup.objects.all()
            if obj_id:
                milik_grup_lain = milik_grup_lain.exclude(pk=obj_id)
            sudah_dipakai = milik_grup_lain.values_list('hosts__pk', flat=True)
            qs = ZabbixHost.objects.exclude(
                pk__in=[pk for pk in sudah_dipakai if pk is not None]
            )
            if obj_id:
                grp = ZabbixGroup.objects.filter(pk=obj_id).first()
                if grp:
                    qs = qs.filter(instance=grp.instance)
            kwargs['queryset'] = qs.order_by('urutan', 'nama')
        return super().formfield_for_manytomany(db_field, request, **kwargs)


@admin.register(SnapDcmon)
class SnapDcmonAdmin(admin.ModelAdmin):
    """Riwayat sys_dcmon — diisi cron collect_dcmon, lihat-saja."""
    list_display = ('waktu', 'titik', 'gi', 'rectifier', 'besaran', 'nilai')
    list_filter = ('besaran', 'rectifier')
    search_fields = ('titik', 'gi')
    date_hierarchy = 'waktu'
    show_full_result_count = False   # tabel besar: COUNT(*) penuh tiap halaman itu mahal

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AmbangDcmon)
class AmbangDcmonAdmin(admin.ModelAdmin):
    """
    Ambang batas gauge DC Monitoring. Perubahan terlihat di halaman paling
    lambat AmbangDcmon.TTL_CACHE detik + satu poll (DCMON_REFRESH_DETIK), tanpa restart.
    """
    list_display = ('besaran', 'label', 'satuan_efektif', 'tampil_gauge', 'gauge_polos', 'batas_min',
                    'aman_min', 'aman_maks', 'batas_maks', 'skala_min', 'skala_maks', 'urutan')
    list_editable = ('tampil_gauge', 'gauge_polos', 'batas_min', 'aman_min', 'aman_maks', 'batas_maks',
                     'skala_min', 'skala_maks', 'urutan')
    list_display_links = ('besaran', 'label')
    fieldsets = (
        (None, {'fields': ('besaran', 'label', 'satuan', 'tampil_gauge', 'gauge_polos', 'urutan')}),
        ('Ambang batas', {
            'fields': ('batas_min', 'aman_min', 'aman_maks', 'batas_maks'),
            'description': 'Mencapai batas minimum/maksimum = GANGGUAN (zona merah). '
                           'Di luar rentang aman = WARNING (kuning). Di dalamnya = NORMAL (hijau). '
                           'Kosongkan sisi yang tidak dibatasi.',
        }),
        ('Skala gauge', {'fields': ('skala_min', 'skala_maks')}),
    )

    @admin.display(description='Satuan')
    def satuan_efektif(self, obj):
        return obj.satuan_efektif
