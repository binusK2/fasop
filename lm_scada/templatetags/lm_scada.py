from django import template

register = template.Library()


@register.filter
def lm_kelas(nilai, awalan='lm-v-'):
    """Kelas warna isian (pewarnaan bersyarat draft Excel): Sesuai/Tidak/N/A, OK/NOK/N/A."""
    if not nilai:
        return ''
    return awalan + ('NA' if nilai == 'N/A' else nilai)
