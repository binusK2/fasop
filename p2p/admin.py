from django.contrib import admin, messages

from .models import LembarP2P, P2P


class LembarInline(admin.TabularInline):
    model = LembarP2P
    fields = ('jenis', 'nama_bay', 'tanggal', 'versi', 'updated_by', 'updated_at', 'is_deleted')
    readonly_fields = ('versi', 'updated_by', 'updated_at')
    extra = 0
    show_change_link = True


@admin.register(P2P)
class P2PAdmin(admin.ModelAdmin):
    list_display = ('nomor', 'nama_gi', 'tanggal', 'pekerjaan', 'ttd_pengawas_nama', 'updated_by', 'updated_at',
                    'is_deleted')
    list_filter = ('is_deleted', 'tanggal')
    search_fields = ('nomor', 'nama_gi', 'pekerjaan', 'lokasi__nama')
    # TTD hanya lewat halaman P2P (gambar disalin dari Profil penanda tangan) — di sini dibaca saja.
    readonly_fields = ('nomor', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by',
                       'ttd_pengawas', 'ttd_pengawas_nama', 'ttd_pengawas_at')
    inlines = [LembarInline]
    actions = ['pulihkan']

    @admin.action(description='Pulihkan P2P yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} P2P dipulihkan.', messages.SUCCESS)


@admin.register(LembarP2P)
class LembarP2PAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'jenis', 'nama_bay', 'versi', 'updated_by', 'updated_at', 'is_deleted')
    list_filter = ('is_deleted', 'jenis')
    search_fields = ('p2p__nomor', 'p2p__nama_gi', 'nama_bay')
    readonly_fields = ('versi', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by')
    actions = ['pulihkan']

    @admin.action(description='Pulihkan lembar yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} lembar dipulihkan.', messages.SUCCESS)
