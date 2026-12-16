"""Safe ways to start Windows programs: absolute system paths, scripts verified before they run, and
programs opened without administrator rights even when the monitor has them.
"""
import ctypes
import hashlib
import os
import re
import subprocess
import threading
from contextlib import contextmanager
from ctypes import wintypes


def _system_directory():
    buf = ctypes.create_unicode_buffer(260)  # from Windows, not from %SystemRoot%, which the user's settings can change
    return buf.value if ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260) else r"C:\Windows\System32"


SYSTEM32 = _system_directory()
WINDIR = os.path.dirname(SYSTEM32)
POWERSHELL = os.path.join(SYSTEM32, r"WindowsPowerShell\v1.0\powershell.exe")
EXPLORER = os.path.join(WINDIR, "explorer.exe")
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _program_files():
    buf = ctypes.create_unicode_buffer(260)
    return buf.value if ctypes.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, buf) == 0 else os.path.join(WINDIR[:3], "Program Files")


# Working folders of the elevated scripts: in Program Files nobody else can create, replace or redirect anything
WORK = os.path.join(_program_files(), "PC-control-work")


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


# Temporary folder for an elevated script: in the user's one, any program could replace what the script is about to use
# (Add-Type, for example, compiles there). Without administrator rights nothing changes.
PS_WORK_OPEN = r"""
$mpWork = $null
if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  $mpBase = [IO.Path]::Combine([Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles), 'PC-control-work')
  $mpWork = [IO.Path]::Combine($mpBase, [Guid]::NewGuid().ToString('N'))
  $mpAcl = New-Object Security.AccessControl.DirectorySecurity
  $mpAcl.SetSecurityDescriptorSddlForm('O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)')
  [void][IO.Directory]::CreateDirectory($mpWork, $mpAcl)
  $env:TEMP = $mpWork; $env:TMP = $mpWork; $env:LIB = $null
}
"""
PS_WORK_CLOSE = "if ($mpWork) { Remove-Item -LiteralPath $mpWork -Recurse -Force -ErrorAction SilentlyContinue }"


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


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_advapi32.ImpersonateLoggedOnUser.argtypes = [wintypes.HANDLE]
_user32.GetShellWindow.restype = wintypes.HWND
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_identity = threading.local()


def _shell_token():
    """Identity of File Explorer: the user of the desktop, without administrator rights."""
    pid, token = wintypes.DWORD(), wintypes.HANDLE()
    _user32.GetWindowThreadProcessId(_user32.GetShellWindow(), ctypes.byref(pid))
    process = _kernel32.OpenProcess(0x1000, False, pid.value) if pid.value else None  # PROCESS_QUERY_LIMITED_INFORMATION
    if not process:
        raise PermissionError("File Explorer is not running: the files of the user cannot be changed safely")
    try:
        if not _advapi32.OpenProcessToken(process, 0x2 | 0x8, ctypes.byref(token)):  # TOKEN_DUPLICATE | TOKEN_QUERY
            raise PermissionError(f"Identity of the user not available (error {ctypes.get_last_error()})")
    finally:
        _kernel32.CloseHandle(process)
    return token


@contextmanager
def as_user():
    """File operations of this thread run without administrator rights, even when the monitor has them.

    For every file in folders that normal programs can write to: whoever replaces a folder or a file with a link obtains
    only what the user could already do. Programs started inside the block are NOT limited."""
    if getattr(_identity, "active", False) or not is_admin():
        yield
        return
    token = _shell_token()
    try:
        if not _advapi32.ImpersonateLoggedOnUser(token):
            raise PermissionError(f"Identity of the user not available (error {ctypes.get_last_error()})")
        _identity.active = True
        try:
            yield
        finally:
            _identity.active = False
            if not _advapi32.RevertToSelf():
                os._exit(1)  # the thread must not go on with the wrong identity
    finally:
        _kernel32.CloseHandle(token)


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
