PREFERENCE = ('azw3', 'kepub', 'mobi', 'azw', 'prc', 'fb2', 'lit', 'lrf', 'docx', 'odt', 'rtf', 'htmlz', 'html', 'txtz', 'txt', 'pdb', 'chm')

def choose(formats, supported):
    formats = {f.lower() for f in formats}
    supported = {f.lower() for f in supported}
    if 'epub' in formats:
        return 'epub', None
    candidates = (formats & supported) - {'pdf'}
    for fmt in PREFERENCE:
        if fmt in candidates:
            return 'epub', fmt
    if candidates:
        return 'epub', sorted(candidates)[0]
    if 'pdf' in formats:
        return 'pdf', None
    return None, None


def unexportable_reason(formats, supported):
    """Explain why a book with no EPUB/PDF export path cannot be sent."""
    formats = {str(fmt).lower() for fmt in formats}
    supported = {str(fmt).lower() for fmt in supported}
    if not formats:
        return 'In Calibre sind keine Buchdateien vorhanden.'
    unsupported = sorted(formats - supported - {'epub', 'pdf'})
    if unsupported:
        names = ', '.join(fmt.upper() for fmt in unsupported)
        return (f'Vorhandenes Format: {names}. Calibre kann daraus keine EPUB erzeugen; '
                'Smart Export benötigt EPUB oder PDF.')
    names = ', '.join(fmt.upper() for fmt in sorted(formats))
    return f'Vorhandene Formate: {names}. Smart Export benötigt EPUB oder PDF.'
