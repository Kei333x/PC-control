"""Estrae l'icona di un eseguibile e la converte in PNG."""
import ctypes
import io
from ctypes import wintypes

from PIL import Image

_user32 = ctypes.WinDLL("user32")
_gdi32 = ctypes.WinDLL("gdi32")
_shell32 = ctypes.WinDLL("shell32")

_user32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                         wintypes.UINT, wintypes.UINT]
_user32.PrivateExtractIconsW.restype = wintypes.UINT
_user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int, ctypes.c_int,
                               wintypes.UINT, wintypes.HBRUSH, wintypes.UINT]
_user32.DestroyIcon.argtypes = [wintypes.HICON]
_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                    wintypes.HANDLE, wintypes.DWORD]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]

DI_MASK, DI_IMAGE, DI_NORMAL = 1, 2, 3


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _render(hicon, size, flags):
    bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    dc = _gdi32.CreateCompatibleDC(None)
    bmp = _gdi32.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    old = _gdi32.SelectObject(dc, bmp)
    ctypes.memset(bits, 0, size * size * 4)
    _user32.DrawIconEx(dc, 0, 0, hicon, size, size, 0, None, flags)
    data = ctypes.string_at(bits, size * size * 4)
    _gdi32.SelectObject(dc, old)
    _gdi32.DeleteObject(bmp)
    _gdi32.DeleteDC(dc)
    return Image.frombuffer("RGBA", (size, size), data, "raw", "BGRA", 0, 1)


def extract_png(path, size=32):
    """Ritorna i byte PNG dell'icona principale dell'eseguibile, o None se non ne ha."""
    hicon, iid = wintypes.HICON(), wintypes.UINT()
    n = _user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
    if n == 0 or n == 0xFFFFFFFF or not hicon.value:
        return None
    try:
        img = _render(hicon, size, DI_NORMAL)
        if img.getchannel("A").getextrema()[1] == 0:
            # Icona vecchio stile senza canale alfa: ricava la trasparenza dalla maschera
            mask = _render(hicon, size, DI_MASK).convert("L")
            alpha = mask.point(lambda v: 0 if v > 128 else 255)
            img = _render(hicon, size, DI_IMAGE)
            img.putalpha(alpha)
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()
    finally:
        _user32.DestroyIcon(hicon)
