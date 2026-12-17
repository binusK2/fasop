"""HTML → PDF dengan WeasyPrint untuk dokumen formulir (LM SCADA, P2P).

Kalau WeasyPrint tidak bisa dipakai (paket belum terpasang, atau pustaka sistem
GTK/Pango tidak ada — keadaan di laptop Windows pengembang), halaman yang sama
dikirim sebagai HTML siap cetak dengan pita penjelasan: pengguna tetap bisa
mencetaknya dari browser (Ctrl+P → Simpan sebagai PDF), dan tampilannya bisa
diperiksa tanpa WeasyPrint. Pita itu disembunyikan saat dicetak.

Template dokumen dirender TANPA request (tidak ada context processor) dan
semua gambar dikirim sebagai data URI, supaya WeasyPrint tidak perlu mengambil
apa pun lewat HTTP dari server sendiri.
"""
import base64
import logging

from django.contrib.staticfiles import finders
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header

logger = logging.getLogger(__name__)

_PITA = (
    '<div class="pdf-pita" style="font-family:system-ui,sans-serif;background:#fef3c7;color:#78350f;'
    'border-bottom:1px solid #f59e0b;padding:10px 16px;font-size:13px;">'
    '<b>PDF belum bisa dibuat di server ini</b> (WeasyPrint/GTK tidak tersedia). Dokumen di bawah '
    'sudah berformat cetak — tekan <b>Ctrl+P</b> lalu pilih <b>Simpan sebagai PDF</b>. '
    '<button type="button" onclick="window.print()" style="margin-left:8px;">Cetak</button>'
    '</div><style>@media print { .pdf-pita { display: none !important; } }</style>'
)


def data_uri_static(path):
    """Berkas static (mis. logo) sebagai data URI; '' bila tidak ditemukan."""
    lokasi = finders.find(path)
    if not lokasi:
        return ''
    mime = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
            'webp': 'image/webp'}.get(path.rsplit('.', 1)[-1].lower(), 'application/octet-stream')
    with open(lokasi, 'rb') as f:
        return f'data:{mime};base64,{base64.b64encode(f.read()).decode()}'


def respons_pdf(template, ctx, nama_berkas):
    html = render_to_string(template, ctx)
    try:
        import weasyprint
        pdf = weasyprint.HTML(string=html).write_pdf()
    except (ImportError, OSError) as e:
        logger.warning('WeasyPrint tidak tersedia, %s dikirim sebagai HTML cetak: %s', nama_berkas, e)
        isi = html.replace('<body>', '<body>' + _PITA, 1) if '<body>' in html else _PITA + html
        resp = HttpResponse(isi, content_type='text/html; charset=utf-8')
        # str() polos: wsgiref menolak SafeString sebagai nilai header.
        resp['X-PDF-Cadangan'] = str(type(e).__name__)
        return resp
    resp = HttpResponse(pdf, content_type='application/pdf')
    resp['Content-Disposition'] = content_disposition_header(True, nama_berkas)
    return resp
