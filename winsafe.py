"""Safe ways to start Windows programs: absolute system paths, scripts verified before they run, and
programs opened without administrator rights even when the monitor has them.
"""
import ctypes
import hashlib
import os
import re
import subprocess
import threading


def _system_directory():
    buf = ctypes.create_unicode_buffer(260)  # from Windows, not from %SystemRoot%, which the user's settings can change
    return buf.value if ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260) else r"C:\Windows\System32"


SYSTEM32 = _system_directory()
WINDIR = os.path.dirname(SYSTEM32)
POWERSHELL = os.path.join(SYSTEM32, r"WindowsPowerShell\v1.0\powershell.exe")
EXPLORER = os.path.join(WINDIR, "explorer.exe")
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


# First lines of every PowerShell script: only folders that need administrator rights to be changed. By default Windows
# PowerShell loads commands from Documents\\WindowsPowerShell\\Modules first, where any program can replace them.
PS_SAFE_ENV = r"""
$mpSys = [Environment]::SystemDirectory; $mpWin = [IO.Path]::GetDirectoryName($mpSys)
$env:SystemRoot = $mpWin; $env:windir = $mpWin
$env:ProgramData = [Environment]::GetFolderPath([Environment+SpecialFolder]::CommonApplicationData)
$env:PSModulePath = "$PSHOME\Modules"
$env:Path = "$mpSys;$mpWin;$mpSys\Wbem;$mpSys\WindowsPowerShell\v1.0"
[Environment]::CurrentDirectory = $mpSys
"""


def system_exe(name):
    """Full path of a System32 program: a bare name would be searched in the current folder and in PATH too."""
    return os.path.join(SYSTEM32, name)


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def is_link(path):
    """True for junctions and symbolic links."""
    try:
        return bool(os.lstat(path).st_file_attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return False


def ps_quote(text):
    # PowerShell also closes a string at the typographic quotes
    return "'" + re.sub("(['\u2018\u2019\u201a\u201b])", r"\1\1", str(text)) + "'"


_confirm_lock = threading.Lock()


def confirm(text):
    """Question in a Windows dialog. When the monitor is elevated, Windows does not let normal programs press its buttons."""
    if not _confirm_lock.acquire(blocking=False):
        return False  # one question at a time
    try:
        flags = 0x4 | 0x30 | 0x100 | 0x1000 | 0x10000 | 0x40000  # Yes/No, warning, default No, system modal, foreground, topmost
        return ctypes.windll.user32.MessageBoxW(None, text, "PC-control (administrator)", flags) == 6
    finally:
        _confirm_lock.release()


def verified_script(path, content, call=""):
    """powershell.exe arguments that run the script only if its bytes are still `content`.

    The UAC prompt can stay open for minutes while the file sits in a folder the user can write to. The fingerprint
    travels in the command line, and the script runs from the same bytes that were checked.
    `call`: parameters in PowerShell syntax, with every value already quoted by ps_quote.
    Dot-sourced so that $script: variables work as they do in a script file."""
    digest = hashlib.sha256(content).hexdigest().upper()
    command = (f"$mpBytes=[IO.File]::ReadAllBytes({ps_quote(path)});"
               "$mpHash=[BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($mpBytes)).Replace('-','');"
               f"if($mpHash -ne '{digest}'){{exit 87}};"
               f". ([scriptblock]::Create([Text.Encoding]::UTF8.GetString($mpBytes).TrimStart([char]0xFEFF))) {call}")
    return ["-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-Command", command]


def open_as_user(target):
    """Opens an address, or starts a program, without administrator rights.

    When the monitor is elevated, its child processes would be too: File Explorer, which is not, starts them instead."""
    if is_admin():
        subprocess.Popen([EXPLORER, target])
    else:
        os.startfile(target)


def open_folder(path):
    """Through explorer.exe: opening by type would use associations that the user's programs can change."""
    subprocess.Popen([EXPLORER, path])


def start_app(exe):
    if is_admin():
        subprocess.Popen([EXPLORER, exe])
    else:
        subprocess.Popen([exe], creationflags=DETACHED, close_fds=True, cwd=os.path.dirname(exe))
