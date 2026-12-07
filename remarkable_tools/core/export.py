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
