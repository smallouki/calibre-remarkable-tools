from calibre.customize import InterfaceActionBase

class RemarkableSmartExport(InterfaceActionBase):
    name = 'reMarkable Smart Export'
    description = 'Prefer EPUB, convert non-PDF sources when necessary, preserve PDF-only books.'
    supported_platforms = ['windows', 'osx', 'linux']
    author = 'OpenAI'
    version = (0, 1, 0)
    minimum_calibre_version = (9, 18, 0)
    actual_plugin = 'calibre_plugins.remarkable_smart_export.action:SmartExportAction'
