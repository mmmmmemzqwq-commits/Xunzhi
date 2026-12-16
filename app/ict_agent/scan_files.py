"""Generated private names, no public paths, no overwrites or recursive deletion."""
import hashlib,os,re,stat,uuid
from pathlib import Path
from .scan_native import pinned_parent,private_reader,private_temp,private_delete

class ScanFiles:
 def __init__(self,workspace,*,base=None):
  self.workspace=Path(workspace).resolve();self.base=Path(base).absolute() if base else self.workspace/'scan-files'
 def _check(self,p):
  for a in (p,*p.parents):
   if a.is_symlink() or a.is_junction():raise ValueError('scan_file_linked')
  if not p.resolve().is_relative_to(self.workspace) or not self.base.resolve().is_relative_to(self.workspace):raise ValueError('scan_file_outside_workspace')
 def _path(self,owner,scan,name):
  if any(not isinstance(v,str) or not re.fullmatch('[a-f0-9]{32}',v) for v in (owner,scan)):raise ValueError('scan_file_name')
  if not isinstance(name,str) or not re.fullmatch('[A-Za-z0-9_.-]{1,180}',name) or name in ('.','..'):raise ValueError('scan_file_name')
  p=self.base/owner/scan/name;self._check(p);return p
 def _bytes(self,root):
  if not root.exists():return 0
  stack=[root];total=count=0
  while stack:
   directory=stack.pop();self._check(directory)
   for p in directory.iterdir():
    self._check(p);count+=1
    if count>100000:raise ValueError('scan_disk_budget')
    if p.is_dir():stack.append(p)
    elif p.is_file():total+=p.stat().st_size
    else:raise ValueError('scan_file_not_regular')
  return total
 def write(self,owner,scan,name,raw):
  if not isinstance(raw,bytes) or not 0<len(raw)<=8*1024*1024:raise ValueError('scan_file_size')
  p=self._path(owner,scan,name);sha=hashlib.sha256(raw).hexdigest()
  with pinned_parent(p,create=True):
   if p.exists():self.read(owner,scan,name,len(raw),sha);return name
   if self._bytes(self.base)+len(raw)>1024*1024*1024 or self._bytes(self.base/owner)+len(raw)>512*1024*1024:raise ValueError('scan_disk_budget')
   self._check(p)
   temp=p.with_name('.tmp-'+uuid.uuid4().hex);self._check(temp)
   with private_temp(temp) as f:
    f.write(raw);f.flush();os.fsync(f.fileno());self._check(p)
    try:os.link(temp,p)
    except FileExistsError:pass # The existing immutable object is verified below.
   self.read(owner,scan,name,len(raw),sha);return name
 def read(self,owner,scan,name,size,sha):
  p=self._path(owner,scan,name)
  if not 0<size<=8*1024*1024:raise ValueError('scan_file_changed')
  with pinned_parent(p),private_reader(p) as f:
   if os.fstat(f.fileno()).st_size!=size:raise ValueError('scan_file_changed')
   raw=f.read(size+1);self._check(p)
   if len(raw)!=size or hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('scan_file_changed')
   return raw
 def discard(self,owner,scan,name):
  p=self._path(owner,scan,name)
  try:
   with pinned_parent(p):private_delete(p)
  except FileNotFoundError:pass
