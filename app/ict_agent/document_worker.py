"""Explicit bounded coordinator. Durable work remains in DocumentJobService."""
from concurrent.futures import ThreadPoolExecutor
import threading
from .document_jobs import DocumentJobService


class DocumentWorker:
    def __init__(self,jobs):
        if not isinstance(jobs,DocumentJobService):raise ValueError('document_worker_context_mismatch')
        self.jobs=jobs
        self._executor=ThreadPoolExecutor(max_workers=2,thread_name_prefix='ict-document')
        self._lock=threading.Lock();self._pending={};self._closed=False
        self._stop=threading.Event();self._thread=None

    def submit(self,job_id):
        with self._lock:
            if self._closed:return None
            if job_id in self._pending:return self._pending[job_id]
            if len(self._pending)>=16:return None
            future=self._executor.submit(self.jobs.process,job_id)
            self._pending[job_id]=future
        def done(completed):
            with self._lock:
                if self._pending.get(job_id) is completed:self._pending.pop(job_id,None)
        future.add_done_callback(done)
        return future

    def start(self):
        with self._lock:
            if self._closed:raise ValueError('document_worker_closed')
            if self._thread is not None:return
            self._thread=threading.Thread(target=self._pump,name='ict-document-recovery',daemon=True)
            self._thread.start()

    def _pump(self):
        while not self._stop.is_set():
            try:
                self.jobs.reconcile_pending()
                for job_id in self.jobs.recoverable():
                    if self._stop.is_set():break
                    self.submit(job_id)
            except Exception:
                # Storage outage does not become fabricated completed/failed
                # work. The same durable queue is retried on the next wake.
                pass
            self._stop.wait(1)

    def close(self):
        with self._lock:
            if self._closed:return
            self._closed=True;thread=self._thread
        self._stop.set()
        if thread is not None and thread.is_alive():thread.join(5)
        self._executor.shutdown(wait=True,cancel_futures=True)
