from django.contrib import admin, messages

from .models import CorrectiveLM, LeadMeasure


def field_ttd(model):
    """TTD hanya lewat halaman formulirnya (gambar disalin dari Profil penanda tangan) — di sini
    dibaca saja. Slotnya berbeda per formulir (models.SLOT_TTD)."""
    return tuple(f for s, _, _ in model.SLOT_TTD for f in (f'ttd_{s}', f'ttd_{s}_nama', f'ttd_{s}_at'))


@admin.register(LeadMeasure)
class LeadMeasureAdmin(admin.ModelAdmin):
    list_display = ('nomor', 'nama_gi', 'area', 'tanggal', 'label_status_ttd', 'updated_by', 'updated_at',
                    'is_deleted')
    list_filter = ('is_deleted', 'area', 'tanggal')
    search_fields = ('nomor', 'nama_gi', 'lokasi__nama')
    raw_id_fields = LeadMeasure.field_user()
    readonly_fields = ('nomor', 'versi', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by',
                       *field_ttd(LeadMeasure))
    actions = ['pulihkan']

    @admin.action(description='Pulihkan LM BASIC yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} LM BASIC dipulihkan.', messages.SUCCESS)


@admin.register(CorrectiveLM)
class CorrectiveLMAdmin(admin.ModelAdmin):
    list_display = ('nomor', 'nama_gi', 'jenis_sinyal', 'bay', 'nama_sinyal', 'tanggal', 'label_status_ttd',
                    'updated_by', 'updated_at', 'is_deleted')
    list_filter = ('is_deleted', 'jenis_sinyal', 'area', 'tanggal')
    search_fields = ('nomor', 'nama_gi', 'lokasi__nama', 'bay', 'nama_sinyal', 'lm__nomor')
    raw_id_fields = ('lm', *CorrectiveLM.field_user())
    readonly_fields = ('nomor', 'versi', 'created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by',
                       *field_ttd(CorrectiveLM))
    actions = ['pulihkan']

    @admin.action(description='Pulihkan Corrective LM yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} Corrective LM dipulihkan.', messages.SUCCESS)
