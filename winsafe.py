"""Safe ways to start Windows programs: absolute system paths, scripts verified before they run, and
programs opened without administrator rights even when the monitor has them.
"""
import ctypes
import hashlib
import os
import subprocess

WINDIR = os.environ.get("SystemRoot", r"C:\Windows")
SYSTEM32 = os.path.join(WINDIR, "System32")
POWERSHELL = os.path.join(SYSTEM32, r"WindowsPowerShell\v1.0\powershell.exe")
EXPLORER = os.path.join(WINDIR, "explorer.exe")
CREATE_NO_WINDOW = 0x08000000
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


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
    return "'" + str(text).replace("'", "''") + "'"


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


def start_app(exe):
    if is_admin():
        subprocess.Popen([EXPLORER, exe])
    else:
        subprocess.Popen([exe], creationflags=DETACHED, close_fds=True, cwd=os.path.dirname(exe))
