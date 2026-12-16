"""Windows private media handles. Fail closed on an unsupported host.

Path checks alone do not protect the interval before an open. Pin every
directory (including ancestors) without write/delete sharing, open reparse
points themselves rather than following them, and check the opened object.
No external dependency and no path-based deletion of an allocator temp file.
"""
from contextlib import contextmanager
import ctypes,os,stat
from ctypes import wintypes as W


def _kernel():
 if os.name!='nt':raise OSError('scan_private_handles_require_windows')
 k=ctypes.WinDLL('kernel32',use_last_error=True)
 k.CreateFileW.argtypes=[W.LPCWSTR,W.DWORD,W.DWORD,ctypes.c_void_p,W.DWORD,W.DWORD,W.HANDLE];k.CreateFileW.restype=W.HANDLE
 k.GetFileInformationByHandle.argtypes=[W.HANDLE,ctypes.c_void_p];k.GetFileInformationByHandle.restype=W.BOOL
 k.SetFileInformationByHandle.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD];k.SetFileInformationByHandle.restype=W.BOOL
 k.CloseHandle.argtypes=[W.HANDLE];k.CloseHandle.restype=W.BOOL
 return k


class _Info(ctypes.Structure):
 _fields_=[('attributes',W.DWORD),('created',W.FILETIME),('accessed',W.FILETIME),('written',W.FILETIME),
           ('volume',W.DWORD),('size_high',W.DWORD),('size_low',W.DWORD),('links',W.DWORD),('index_high',W.DWORD),('index_low',W.DWORD)]


def _open(k,path,access,share,disposition,*,directory=False):
 h=k.CreateFileW(str(path),access,share,None,disposition,0x00200000|0x02000000,None) # OPEN_REPARSE_POINT, BACKUP_SEMANTICS
 if h==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
 try:
  info=_Info()
  if not k.GetFileInformationByHandle(h,ctypes.byref(info)):raise ctypes.WinError(ctypes.get_last_error())
  if info.attributes&0x400 or bool(info.attributes&0x10)!=directory:raise ValueError('scan_file_linked_or_wrong_type')
  return h
 except BaseException:k.CloseHandle(h);raise


@contextmanager
def pinned_parent(path,*,create=False):
 """Deny ancestor rename/reparse mutation until the entire I/O is finished."""
 k=_kernel();handles=[]
 try:
  for parent in reversed((path.parent,*path.parent.parents)):
   if create and not parent.exists():parent.mkdir() # Its parent is already pinned.
   handles.append(_open(k,parent,0x80,1,3,directory=True)) # READ_ATTRIBUTES, SHARE_READ, OPEN_EXISTING
  yield
 finally:
  for h in reversed(handles):k.CloseHandle(h)


@contextmanager
def private_reader(path):
 import msvcrt
 k=_kernel();h=_open(k,path,0x80000000,1|4,3) # READ; no write sharing
 try:fd=msvcrt.open_osfhandle(h,os.O_RDONLY|os.O_BINARY)
 except BaseException:k.CloseHandle(h);raise
 with os.fdopen(fd,'rb') as f:
  if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise ValueError('scan_file_not_regular')
  yield f


@contextmanager
def private_temp(path):
 import msvcrt
 k=_kernel();h=_open(k,path,0x40000000|0x10000,1,1) # WRITE + DELETE, CREATE_NEW
 try:fd=msvcrt.open_osfhandle(h,os.O_WRONLY|os.O_BINARY)
 except BaseException:k.CloseHandle(h);raise
 with os.fdopen(fd,'wb') as f:
  try:yield f
  finally:
   # Delete the temp *link opened by this handle*, never a replacement path.
   delete=W.BOOL(True)
   if not k.SetFileInformationByHandle(h,4,ctypes.byref(delete),ctypes.sizeof(delete)):raise ctypes.WinError(ctypes.get_last_error())


def private_delete(path):
 """Remove only the regular (non-reparse) file opened by this handle."""
 k=_kernel();h=_open(k,path,0x10000,1,3)
 try:
  delete=W.BOOL(True)
  if not k.SetFileInformationByHandle(h,4,ctypes.byref(delete),ctypes.sizeof(delete)):raise ctypes.WinError(ctypes.get_last_error())
 finally:k.CloseHandle(h)
