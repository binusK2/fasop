from django.contrib import admin, messages

from .models import Panel


@admin.register(Panel)
class PanelAdmin(admin.ModelAdmin):
    list_display = ('untuk_peralatan', 'lokasi', 'merk', 'tipe', 'asset_id', 'updated_at', 'is_deleted')
    list_filter = ('is_deleted', 'lokasi')
    list_select_related = ('lokasi',)
    search_fields = ('untuk_peralatan', 'merk', 'tipe', 'asset_id', 'lokasi__nama')
    autocomplete_fields = ('lokasi',)
    readonly_fields = ('created_by', 'created_at', 'updated_by', 'updated_at', 'deleted_by')
    actions = ['pulihkan']

    @admin.action(description='Pulihkan Panel yang terhapus')
    def pulihkan(self, request, queryset):
        n = queryset.filter(is_deleted=True).update(is_deleted=False, deleted_by=None)
        self.message_user(request, f'{n} Panel dipulihkan.', messages.SUCCESS)
