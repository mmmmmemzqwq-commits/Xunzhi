"""Synthetic credentials and isolated local DB only; not default application accounts."""
from pathlib import Path
import hashlib
import tempfile
from ict_agent.local_store import LocalStore

PASSWORD='Synthetic testing passphrase 2026'
KEY=b'\x01'*32


class Clock:
    def __init__(self):self.now=10000.0
    def __call__(self):return self.now


def setup_local(test):
    temp=tempfile.TemporaryDirectory();test.addCleanup(temp.cleanup)
    root=Path(temp.name);clock=Clock()
    store=LocalStore.create(root,db_path=root/'ict.sqlite3',key_id=hashlib.sha256(KEY).hexdigest())
    return root,store,clock
