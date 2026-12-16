"""Current-Windows-user DPAPI key storage; never returns the key via a public API."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import secrets
from .store import _safe_path,StoreError


class KeyVaultError(ValueError):pass


class _Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data,protect):
    if os.name!='nt':raise KeyVaultError('windows_key_vault_required')
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    raw=ctypes.create_string_buffer(data);source=_Blob(len(data),ctypes.cast(raw,ctypes.POINTER(ctypes.c_ubyte)))
    out=_Blob();function=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    function.argtypes=[ctypes.POINTER(_Blob),wintypes.LPCWSTR if protect else ctypes.c_void_p,
                       ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(_Blob)]
    function.restype=wintypes.BOOL
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    if not function(ctypes.byref(source),'Xunzhi ICT local key' if protect else None,
                    None,None,None,1,ctypes.byref(out)):
        raise KeyVaultError('os_key_protection_failed')
    try:return ctypes.string_at(out.data,out.size)
    finally:kernel.LocalFree(ctypes.cast(out.data,ctypes.c_void_p))


def load_or_create_key(workspace,*,create=False):
    try:_,path=_safe_path(workspace,Path(workspace)/'server-key.dpapi')
    except (OSError,StoreError):raise KeyVaultError('invalid_key_workspace') from None
    if not path.exists():
        if not create:raise KeyVaultError('local_key_missing')
        protected=_dpapi(secrets.token_bytes(32),True)
        try:
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'wb') as f:f.write(protected)
        except FileExistsError:pass
        except OSError:raise KeyVaultError('key_storage_failed') from None
    try:
        blob=path.read_bytes()
        if not 1<=len(blob)<=8192:raise KeyVaultError('invalid_local_key')
        key=_dpapi(blob,False)
        if len(key)!=32:raise KeyVaultError('invalid_local_key')
        return key
    except OSError:raise KeyVaultError('key_read_failed') from None
