from calibre.customize import InterfaceActionBase

class RemarkableSmartExport(InterfaceActionBase):
    name = 'reMarkable Smart Export'
    description = 'Prefer EPUB, convert non-PDF sources when necessary, preserve PDF-only books.'
    supported_platforms = ['windows', 'osx', 'linux']
    author = 'OpenAI'
    version = (0, 1, 33)
    minimum_calibre_version = (9, 18, 0)
    actual_plugin = 'calibre_plugins.remarkable_smart_export.action:SmartExportAction'

    def is_customizable(self):
        return True

    def config_widget(self):
        from calibre_plugins.remarkable_smart_export.config import ConfigWidget
        return ConfigWidget()

    def save_settings(self, config_widget):
        config_widget.save_settings()
