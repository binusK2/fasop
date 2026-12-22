from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q, Sum
from django.http import JsonResponse
from auditlog.utils import log_action as _audit
from datetime import date

from .models import AlatUji, Sparepart, MutasiSparepart


# ── Decorator helpers ────────────────────────────────────────────────────────

def can_manage(user):
    """Admin & asisten manager boleh kelola master data."""
    return user.is_superuser or (
        hasattr(user, 'profile') and user.profile.is_asisten_manager
    )


# ════════════════════════════════════════════════════════════════════════════
# ALAT UJI
# ════════════════════════════════════════════════════════════════════════════

@login_required
def alat_list(request):
    qs = AlatUji.objects.filter(is_deleted=False)

    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(nama__icontains=q) |
            Q(kategori__icontains=q) |
            Q(merk__icontains=q) |
            Q(nomor_seri__icontains=q)
        )

    kondisi = request.GET.get('kondisi', '').strip()
    if kondisi:
        qs = qs.filter(kondisi=kondisi)

    # Hitung summary
    total       = AlatUji.objects.filter(is_deleted=False).count()
    baik        = AlatUji.objects.filter(is_deleted=False, kondisi='baik').count()
    kalibrasi   = AlatUji.objects.filter(is_deleted=False, kondisi='kalibrasi').count()
    rusak       = AlatUji.objects.filter(is_deleted=False, kondisi__in=['rusak', 'perbaikan']).count()
    overdue     = [a for a in AlatUji.objects.filter(
        is_deleted=False,
        jadwal_kalibrasi_berikut__isnull=False,
        jadwal_kalibrasi_berikut__lt=date.today()
    )]

    return render(request, 'gudang/alat_list.html', {
        'alat_list':        qs,
        'q':                q,
        'kondisi_filter':   kondisi,
        'kondisi_choices':  AlatUji.KONDISI_CHOICES,
        'total':            total,
        'baik':             baik,
        'kalibrasi':        kalibrasi,
        'rusak':            rusak,
        'overdue_count':    len(overdue),
        'can_manage':       can_manage(request.user),
    })


@login_required
def alat_detail(request, pk):
    alat = get_object_or_404(AlatUji, pk=pk, is_deleted=False)
    return render(request, 'gudang/alat_detail.html', {
        'alat':       alat,
        'can_manage': can_manage(request.user),
    })


@login_required
def alat_create(request):
    if not can_manage(request.user):
        messages.error(request, 'Anda tidak memiliki akses untuk menambah alat.')
        return redirect('gudang:alat_list')

    if request.method == 'POST':
        try:
            alat = AlatUji(
                nama                     = request.POST.get('nama', '').strip(),
                kategori                 = request.POST.get('kategori', '').strip(),
                merk                     = request.POST.get('merk', '').strip(),
                model                    = request.POST.get('model', '').strip(),
                nomor_seri               = request.POST.get('nomor_seri', '').strip(),
                kondisi                  = request.POST.get('kondisi', 'baik'),
                lokasi_penyimpanan       = request.POST.get('lokasi_penyimpanan', '').strip(),
                tanggal_kalibrasi        = request.POST.get('tanggal_kalibrasi') or None,
                jadwal_kalibrasi_berikut = request.POST.get('jadwal_kalibrasi_berikut') or None,
                keterangan               = request.POST.get('keterangan', '').strip(),
                created_by               = request.user,
            )
            if request.FILES.get('foto'):
                alat.foto = request.FILES['foto']
            alat.save()
            messages.success(request, f'Alat "{alat.nama}" berhasil ditambahkan.')
            _audit(request, 'create', 'gudang', 'Alat Uji', alat.pk, alat.nama,
                   f'Kategori: {alat.kategori} | Kondisi: {alat.kondisi}')
            return redirect('gudang:alat_detail', pk=alat.pk)
        except Exception as e:
            messages.error(request, f'Gagal menyimpan: {e}')

    return render(request, 'gudang/alat_form.html', {
        'kondisi_choices': AlatUji.KONDISI_CHOICES,
        'mode': 'create',
    })


@login_required
def alat_edit(request, pk):
    if not can_manage(request.user):
        messages.error(request, 'Anda tidak memiliki akses.')
        return redirect('gudang:alat_list')

    alat = get_object_or_404(AlatUji, pk=pk, is_deleted=False)

    if request.method == 'POST':
        try:
            alat.nama                     = request.POST.get('nama', '').strip()
            alat.kategori                 = request.POST.get('kategori', '').strip()
            alat.merk                     = request.POST.get('merk', '').strip()
            alat.model                    = request.POST.get('model', '').strip()
            alat.nomor_seri               = request.POST.get('nomor_seri', '').strip()
            alat.kondisi                  = request.POST.get('kondisi', 'baik')
            alat.lokasi_penyimpanan       = request.POST.get('lokasi_penyimpanan', '').strip()
            alat.tanggal_kalibrasi        = request.POST.get('tanggal_kalibrasi') or None
            alat.jadwal_kalibrasi_berikut = request.POST.get('jadwal_kalibrasi_berikut') or None
            alat.keterangan               = request.POST.get('keterangan', '').strip()
            if request.FILES.get('foto'):
                alat.foto = request.FILES['foto']
            alat.save()
            messages.success(request, f'Alat "{alat.nama}" berhasil diperbarui.')
            _audit(request, 'update', 'gudang', 'Alat Uji', alat.pk, alat.nama,
                   f'Kondisi: {alat.kondisi}')
            return redirect('gudang:alat_detail', pk=alat.pk)
        except Exception as e:
            messages.error(request, f'Gagal menyimpan: {e}')

    return render(request, 'gudang/alat_form.html', {
        'alat':            alat,
        'kondisi_choices': AlatUji.KONDISI_CHOICES,
        'mode':            'edit',
    })


@login_required
def alat_delete(request, pk):
    if not can_manage(request.user):
        return JsonResponse({'error': 'Akses ditolak.'}, status=403)
    alat = get_object_or_404(AlatUji, pk=pk, is_deleted=False)
    alat.is_deleted = True
    alat.save()
    messages.success(request, f'Alat "{alat.nama}" dihapus.')
    _audit(request, 'delete', 'gudang', 'Alat Uji', alat.pk, alat.nama, '')
    return redirect('gudang:alat_list')


# ════════════════════════════════════════════════════════════════════════════
# SPARE PART
# ════════════════════════════════════════════════════════════════════════════

@login_required
def sparepart_list(request):
    from devices.models import Branch
    qs = Sparepart.objects.filter(is_deleted=False).select_related('branch')

    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(
            Q(nama__icontains=q) |
            Q(kategori__icontains=q) |
            Q(merk__icontains=q) |
            Q(part_number__icontains=q)
        )

    filter_branch = request.GET.get('branch', '').strip()
    if filter_branch:
        qs = qs.filter(branch_id=filter_branch)

    filter_stok = request.GET.get('stok', '').strip()

    # Attach stok ke tiap item (untuk sorting/filter di template)
    items = []
    for sp in qs:
        stok = sp.stok_sekarang
        items.append({'obj': sp, 'stok': stok, 'kritis': stok <= sp.stok_minimum})

    if filter_stok == 'kritis':
        items = [i for i in items if i['kritis']]
    elif filter_stok == 'habis':
        items = [i for i in items if i['stok'] <= 0]

    total        = Sparepart.objects.filter(is_deleted=False).count()
    kritis_count = sum(1 for i in items if i['kritis'])

    return render(request, 'gudang/sparepart_list.html', {
        'items':          items,
        'q':              q,
        'filter_stok':    filter_stok,
        'filter_branch':  filter_branch,
        'branch_list':    Branch.objects.all(),
        'total':          total,
        'kritis_count':   kritis_count,
        'can_manage':     can_manage(request.user),
    })


@login_required
def sparepart_detail(request, pk):
    sp      = get_object_or_404(Sparepart, pk=pk, is_deleted=False)
    mutasi  = MutasiSparepart.objects.filter(sparepart=sp).select_related(
        'dilakukan_oleh', 'terkait_gangguan', 'terkait_maintenance'
    )
    return render(request, 'gudang/sparepart_detail.html', {
        'sp':         sp,
        'mutasi':     mutasi,
        'stok':       sp.stok_sekarang,
        'can_manage': can_manage(request.user),
    })


@login_required
def sparepart_create(request):
    if not can_manage(request.user):
        messages.error(request, 'Anda tidak memiliki akses.')
        return redirect('gudang:sparepart_list')

    if request.method == 'POST':
        try:
            sp = Sparepart(
                tipe_item          = request.POST.get('tipe_item', 'material'),
                nama               = request.POST.get('nama', '').strip(),
                jenis_perangkat_id = request.POST.get('jenis_perangkat_id') or None,
                kategori           = request.POST.get('kategori', '').strip(),
                branch_id          = request.POST.get('branch_id') or None,
                merk               = request.POST.get('merk', '').strip(),
                part_number        = request.POST.get('part_number', '').strip(),
                satuan             = request.POST.get('satuan', 'pcs'),
                lokasi_penyimpanan = request.POST.get('lokasi_penyimpanan', '').strip(),
                stok_minimum       = int(request.POST.get('stok_minimum', 0) or 0),
                keterangan         = request.POST.get('keterangan', '').strip(),
                created_by         = request.user,
            )
            if request.FILES.get('foto'):
                sp.foto = request.FILES['foto']
            sp.save()

            # Stok awal (opsional)
            stok_awal = int(request.POST.get('stok_awal', 0) or 0)
            if stok_awal > 0:
                MutasiSparepart.objects.create(
                    sparepart      = sp,
                    tipe           = 'masuk',
                    jumlah         = stok_awal,
                    keperluan      = 'Stok awal saat pendataan',
                    dilakukan_oleh = request.user,
                )

            messages.success(request, f'Spare part "{sp.nama}" berhasil ditambahkan.')
            _audit(request, 'create', 'gudang', 'Material/Spare Part',
                   sp.pk, sp.nama,
                   f'Tipe: {sp.tipe_item} | Branch: {sp.branch}')
            return redirect('gudang:sparepart_detail', pk=sp.pk)
        except Exception as e:
            messages.error(request, f'Gagal menyimpan: {e}')

    from devices.models import Branch, DeviceType
    return render(request, 'gudang/sparepart_form.html', {
        'satuan_choices':  Sparepart.SATUAN_CHOICES,
        'tipe_choices':    Sparepart.TIPE_CHOICES,
        'branch_list':     Branch.objects.all(),
        'device_types':    DeviceType.objects.all().order_by('name'),
        'mode': 'create',
    })


@login_required
def sparepart_edit(request, pk):
    if not can_manage(request.user):
        messages.error(request, 'Anda tidak memiliki akses.')
        return redirect('gudang:sparepart_list')

    sp = get_object_or_404(Sparepart, pk=pk, is_deleted=False)

    if request.method == 'POST':
        try:
            sp.tipe_item          = request.POST.get('tipe_item', 'material')
            sp.nama               = request.POST.get('nama', '').strip()
            sp.jenis_perangkat_id = request.POST.get('jenis_perangkat_id') or None
            sp.kategori           = request.POST.get('kategori', '').strip()
            sp.branch_id          = request.POST.get('branch_id') or None
            sp.merk               = request.POST.get('merk', '').strip()
            sp.part_number        = request.POST.get('part_number', '').strip()
            sp.satuan             = request.POST.get('satuan', 'pcs')
            sp.lokasi_penyimpanan = request.POST.get('lokasi_penyimpanan', '').strip()
            sp.stok_minimum       = int(request.POST.get('stok_minimum', 0) or 0)
            sp.keterangan         = request.POST.get('keterangan', '').strip()
            if request.FILES.get('foto'):
                sp.foto = request.FILES['foto']
            sp.save()
            messages.success(request, f'Spare part "{sp.nama}" berhasil diperbarui.')
            _audit(request, 'update', 'gudang', 'Material/Spare Part',
                   sp.pk, sp.nama,
                   f'Tipe: {sp.tipe_item} | Branch: {sp.branch}')
            return redirect('gudang:sparepart_detail', pk=sp.pk)
        except Exception as e:
            messages.error(request, f'Gagal menyimpan: {e}')

    from devices.models import Branch, DeviceType
    return render(request, 'gudang/sparepart_form.html', {
        'sp':              sp,
        'satuan_choices':  Sparepart.SATUAN_CHOICES,
        'tipe_choices':    Sparepart.TIPE_CHOICES,
        'branch_list':     Branch.objects.all(),
        'device_types':    DeviceType.objects.all().order_by('name'),
        'mode':            'edit',
    })


@login_required
def sparepart_delete(request, pk):
    if not can_manage(request.user):
        return JsonResponse({'error': 'Akses ditolak.'}, status=403)
    sp = get_object_or_404(Sparepart, pk=pk, is_deleted=False)
    sp.is_deleted = True
    sp.save()
    messages.success(request, f'Spare part "{sp.nama}" dihapus.')
    _audit(request, 'delete', 'gudang', 'Material/Spare Part', sp.pk, sp.nama, '')
    return redirect('gudang:sparepart_list')


# ════════════════════════════════════════════════════════════════════════════
# MUTASI SPARE PART
# ════════════════════════════════════════════════════════════════════════════

@login_required
def mutasi_create(request, pk):
    """Semua role (termasuk teknisi) boleh catat mutasi."""
    sp = get_object_or_404(Sparepart, pk=pk, is_deleted=False)

    if request.method == 'POST':
        tipe    = request.POST.get('tipe', '')
        jumlah  = int(request.POST.get('jumlah', 0) or 0)
        keperluan = request.POST.get('keperluan', '').strip()

        if tipe not in ('masuk', 'keluar'):
            messages.error(request, 'Tipe mutasi tidak valid.')
            return redirect('gudang:sparepart_detail', pk=pk)

        if jumlah <= 0:
            messages.error(request, 'Jumlah harus lebih dari 0.')
            return redirect('gudang:sparepart_detail', pk=pk)

        if tipe == 'keluar' and jumlah > sp.stok_sekarang:
            messages.error(request, f'Stok tidak cukup. Stok saat ini: {sp.stok_sekarang} {sp.satuan}.')
            return redirect('gudang:sparepart_detail', pk=pk)

        gangguan_id    = request.POST.get('terkait_gangguan') or None
        maintenance_id = request.POST.get('terkait_maintenance') or None

        MutasiSparepart.objects.create(
            sparepart           = sp,
            tipe                = tipe,
            jumlah              = jumlah,
            keperluan           = keperluan,
            terkait_gangguan_id = gangguan_id,
            terkait_maintenance_id = maintenance_id,
            dilakukan_oleh      = request.user,
        )

        label = 'masuk' if tipe == 'masuk' else 'keluar'
        messages.success(request, f'Mutasi {label} {jumlah} {sp.satuan} berhasil dicatat.')
        _audit(request, 'mutasi', 'gudang', 'Mutasi Spare Part',
               sp.pk, sp.nama,
               f'{tipe.title()} {jumlah} {sp.satuan} — {keperluan}')
        return redirect('gudang:sparepart_detail', pk=pk)

    # GET — ambil data untuk dropdown gangguan & maintenance
    from gangguan.models import Gangguan
    from maintenance.models import Maintenance
    gangguan_list    = Gangguan.objects.filter(status__in=['open', 'in_progress']).order_by('-tanggal_gangguan')
    maintenance_list = Maintenance.objects.exclude(status='Done').order_by('-date')

    return render(request, 'gudang/mutasi_form.html', {
        'sp':               sp,
        'stok':             sp.stok_sekarang,
        'gangguan_list':    gangguan_list,
        'maintenance_list': maintenance_list,
    })


# ════════════════════════════════════════════════════════════════════════════
# PERALATAN / KOMPONEN BONGKAR
# ════════════════════════════════════════════════════════════════════════════

@login_required
def bongkar_list(request):
    """Daftar semua item (perangkat/komponen) yang telah dibongkar."""
    from devices.models import ItemBongkar
    from devices.models import Branch

    qs = ItemBongkar.objects.select_related(
        'device_asal', 'device_asal__jenis', 'branch',
        'komponen_terkait', 'created_by', 'event_bongkar', 'event_pasang'
    ).order_by('-tanggal_bongkar', '-created_at')

    # Filter
    status_filter = request.GET.get('status', '')
    tipe_filter   = request.GET.get('tipe', '')
    branch_filter = request.GET.get('branch', '')
    q             = request.GET.get('q', '').strip()

    if status_filter:
        qs = qs.filter(status=status_filter)
    if tipe_filter:
        qs = qs.filter(tipe=tipe_filter)
    if branch_filter:
        qs = qs.filter(branch_id=branch_filter)
    if q:
        qs = qs.filter(
            Q(nama__icontains=q) | Q(merk__icontains=q) |
            Q(serial_number__icontains=q) | Q(device_asal__nama__icontains=q)
        )

    # Stats
    total       = qs.count()
    di_gudang   = qs.filter(status='di_gudang').count()
    dipasang    = qs.filter(status='dipasang_kembali').count()
    dibuang     = qs.filter(status='dibuang').count()

    all_branches = Branch.objects.all().order_by('nama')

    # Lokasi list untuk dropdown pasang kembali
    from devices.context_processors import lokasi_list as _lokasi_fn
    master_lokasi = _lokasi_fn(request).get('master_lokasi_list', [])

    return render(request, 'gudang/bongkar_list.html', {
        'item_list':          qs,
        'total':              total,
        'di_gudang':          di_gudang,
        'dipasang':           dipasang,
        'dibuang':            dibuang,
        'all_branches':       all_branches,
        'status_filter':      status_filter,
        'tipe_filter':        tipe_filter,
        'branch_filter':      branch_filter,
        'q':                  q,
        'master_lokasi_list': master_lokasi,
    })


@login_required
def bongkar_pasang_kembali(request, pk):
    """Pasang kembali item bongkar — update device + ItemBongkar status."""
    import copy
    from devices.device_audit import log_edit
    from devices.models import ItemBongkar, DeviceEvent
    from devices.status_operasi import OPERASI, tutup_bongkaran
    item = get_object_or_404(ItemBongkar, pk=pk, status='di_gudang')

    if request.method == 'POST':
        lokasi_baru = request.POST.get('lokasi_baru', '').strip()
        nama_baru   = request.POST.get('nama_baru', '').strip()
        ip_baru     = request.POST.get('ip_baru', '').strip() or None
        tanggal     = request.POST.get('tanggal', '') or str(date.today())
        catatan     = request.POST.get('catatan', '').strip()

        device = item.device_asal
        sebelum = copy.copy(device)

        # Update device
        update_fields = []
        if item.tipe == 'perangkat':
            # Komponen yang dipasang kembali tidak mengubah status perangkat induknya.
            device.status_operasi = OPERASI
            update_fields.append('status_operasi')
        if lokasi_baru:
            device.lokasi = lokasi_baru
            update_fields.append('lokasi')
        if nama_baru and nama_baru != device.nama:
            device.nama = nama_baru
            update_fields.append('nama')
        if ip_baru is not None:
            device.ip_address = ip_baru or None
            update_fields.append('ip_address')
        if update_fields:
            device.save(update_fields=update_fields)
            log_edit(sebelum, device, request.user)

        # Buat DeviceEvent pemasangan kembali
        event = DeviceEvent.objects.create(
            device           = device,
            tipe             = 'pemasangan',
            tanggal          = tanggal,
            lokasi_asal      = item.lokasi_penyimpanan or (item.branch.nama if item.branch else ''),
            lokasi_tujuan    = lokasi_baru,
            catatan          = catatan or f'Dipasang kembali dari gudang bongkar',
            dilakukan_oleh   = request.user,
            item_bongkar_ref = item,
        )

        # Update ItemBongkar
        item.status      = 'dipasang_kembali'
        item.event_pasang = event
        item.save(update_fields=['status', 'event_pasang'])
        if item.tipe == 'perangkat':
            tutup_bongkaran(device, event)

        # Update komponen terkait jika ada
        if item.komponen_terkait:
            from django.utils import timezone as _tz
            item.komponen_terkait.status       = 'terpasang'
            item.komponen_terkait.tanggal_pasang = _tz.localdate()
            item.komponen_terkait.save(update_fields=['status', 'tanggal_pasang', 'updated_at'])

        messages.success(request, f'"{item.nama}" berhasil dipasang kembali di {lokasi_baru}.')
        return redirect('gudang:bongkar_list')

    # GET — tampilkan modal via context (redirect back with ?modal=pk)
    return redirect('gudang:bongkar_list')


@login_required
def bongkar_update_status(request, pk):
    """Update status item bongkar: dibuang atau reset ke di_gudang."""
    from devices.models import ItemBongkar
    item = get_object_or_404(ItemBongkar, pk=pk)
    if request.method == 'POST':
        new_status = request.POST.get('status', '')
        if new_status in ('dibuang', 'di_gudang'):
            item.status = new_status
            item.save(update_fields=['status'])
            messages.success(request, f'Status item "{item.nama}" diperbarui ke {item.get_status_display()}.')
    return redirect('gudang:bongkar_list')
