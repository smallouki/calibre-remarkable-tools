"""Virtual folder-only reMarkable driver for calibre 9.18+."""
from calibre.devices.usbms.driver import USBMS
from calibre.devices.interface import FAKE_DEVICE_SERIAL, ModelMetadata
from calibre.devices.errors import DeviceError

class RemarkablePaperProMove(USBMS):
    name = 'reMarkable Paper Pro Move (Folder)'
    gui_name = 'reMarkable Paper Pro Move'
    description = 'Export EPUB and PDF to a local folder; no physical USB access.'
    author = 'OpenAI'
    version = (0, 1, 0)
    minimum_calibre_version = (9, 18, 0)
    supported_platforms = ['osx', 'linux', 'windows']
    FORMATS = ['epub', 'pdf']
    VENDOR_ID = [0xffff]
    PRODUCT_ID = [2]
    BCD = [0]
    EBOOK_DIR_MAIN = ''
    SCAN_FROM_ROOT = True
    SUPPORTS_SUB_DIRS = False
    SUPPORTS_SUB_DIRS_DEFAULT = False
    USER_CAN_ADD_NEW_FORMATS = False
    SAVE_TEMPLATE = '{authors} - {title}'
    SCREEN_SIZE = (954, 1696)
    SCREEN_DPI = 264

    @classmethod
    def model_metadata(cls):
        return (ModelMetadata('reMarkable', 'Paper Pro Move', 0xffff, 2, 0, cls),)

    def can_handle(self, device_info, debug=False):
        return str(device_info[5] or '').startswith(FAKE_DEVICE_SERIAL)

    def open(self, connected_device, library_uuid):
        if not str(getattr(connected_device, 'serial', '') or '').startswith(FAKE_DEVICE_SERIAL):
            raise DeviceError('This driver only supports local export folders.')
        return super().open(connected_device, library_uuid)
