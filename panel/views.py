"""Panel — daftar pelengkap, bukan aset dan tanpa pemeliharaan (lihat models.py).

Akses: lihat = semua yang login; tambah/ubah = can_edit (Teknisi, AM,
superuser); hapus = can_soft_delete (Teknisi, superuser), dipulihkan dari Admin.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from auditlog.models import AuditLog
from auditlog.utils import log_action
from devices.models import SiteLocation
from devices.permissions import (can_edit, can_soft_delete, require_can_edit,
                                 require_can_soft_delete)
from fasop.hashids_helper import decode

from .forms import PanelForm
from .models import Panel


def _panel(pk):
    return get_object_or_404(Panel.objects.select_related('lokasi'), pk=pk, is_deleted=False)


def _log(request, aksi, panel, detail=''):
    log_action(request, aksi, 'panel', 'Panel', panel.pk, str(panel), detail)


@login_required
def panel_list(request):
    q = request.GET.get('q', '').strip()
    lokasi = decode(request.GET.get('lokasi', ''))
    qs = Panel.objects.filter(is_deleted=False).select_related('lokasi')
    if lokasi:
        qs = qs.filter(lokasi_id=lokasi)
    if q:
        qs = qs.filter(Q(untuk_peralatan__icontains=q) | Q(merk__icontains=q) |
                       Q(tipe__icontains=q) | Q(asset_id__icontains=q) |
                       Q(posisi__icontains=q) | Q(keterangan__icontains=q) |
                       Q(lokasi__nama__icontains=q))
    return render(request, 'panel/list.html', {
        'halaman': Paginator(qs, 50).get_page(request.GET.get('hal')),
        'q': q,
        'lokasi': lokasi,
        'lokasi_list': SiteLocation.objects.filter(panel_set__is_deleted=False)
                                           .distinct().order_by('nama'),
        'bisa_ubah': can_edit(request.user),
        'bisa_hapus': can_soft_delete(request.user),
    })


@login_required
@require_can_edit
def panel_tambah(request):
    form = PanelForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        panel = form.save(commit=False)
        panel.created_by = panel.updated_by = request.user
        panel.save()
        _log(request, AuditLog.CREATE, panel)
        messages.success(request, f'{panel} ditambahkan.')
        return redirect('panel_list')
    return render(request, 'panel/form.html', {'form': form, 'judul': 'Tambah Panel'})


@login_required
@require_can_edit
def panel_ubah(request, pk):
    panel = _panel(pk)
    form = PanelForm(request.POST or None, instance=panel)
    if request.method == 'POST' and form.is_valid():
        if form.has_changed():
            panel = form.save(commit=False)
            panel.updated_by = request.user
            panel.save()
            _log(request, AuditLog.UPDATE, panel,
                 'Diubah: ' + ', '.join(str(form.fields[f].label) for f in form.changed_data))
        messages.success(request, f'{panel} disimpan.')
        return redirect('panel_list')
    return render(request, 'panel/form.html', {'form': form, 'judul': 'Ubah Panel'})


@login_required
@require_can_soft_delete
@require_POST
def panel_hapus(request, pk):
    panel = _panel(pk)
    panel.is_deleted = True
    panel.deleted_by = request.user
    panel.save(update_fields=['is_deleted', 'deleted_by', 'updated_at'])
    _log(request, AuditLog.DELETE, panel, 'Soft delete — bisa dipulihkan dari Admin')
    messages.success(request, f'{panel} dihapus. Administrator bisa memulihkannya dari Admin → Panel.')
    return redirect('panel_list')
