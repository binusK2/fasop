from django.contrib import admin, messages

from .models import CorrectiveLM, LeadMeasure


class KorektifInline(admin.TabularInline):
    model = CorrectiveLM
    fields = ('jenis_sinyal', 'bay', 'nama_sinyal', 'tanggal', 'versi', 'updated_by', 'updated_at', 'is_deleted')
    readonly_fields = ('versi', 'updated_by', 'updated_at')
    extra = 0
    show_change_link = True


@admin.register(LeadMeasure)
class LeadMeasureAdmin(admin.ModelAdmin):
    list_display = ('nomor', 'nama_gi', 'area', 'tanggal', 'label_status_ttd', 'updated_by', 'updated_at',
                    'is_deleted')
    list_filter = ('is_deleted', 'area', 'tanggal')
    search_fields = ('nomor', 'nama_gi', 'lokasi__nama')
    # TTD hanya lewat halaman LM (gambar disalin dari Profil penanda tangan) — di sini dibaca saja.
    readonly_fields = ('nomor', 'versi', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by',
                       'ttd_engineer', 'ttd_engineer_nama', 'ttd_engineer_at', 'ttd_am', 'ttd_am_nama', 'ttd_am_at')
    inlines = [KorektifInline]
    actions = ['pulihkan']

    @admin.action(description='Pulihkan Lead Measure yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} Lead Measure dipulihkan.', messages.SUCCESS)


@admin.register(CorrectiveLM)
class CorrectiveLMAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'jenis_sinyal', 'bay', 'nama_sinyal', 'versi', 'updated_by', 'updated_at', 'is_deleted')
    list_filter = ('is_deleted', 'jenis_sinyal')
    search_fields = ('lm__nomor', 'lm__nama_gi', 'bay', 'nama_sinyal')
    readonly_fields = ('versi', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by')
    actions = ['pulihkan']

    @admin.action(description='Pulihkan corrective LM yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} corrective LM dipulihkan.', messages.SUCCESS)
