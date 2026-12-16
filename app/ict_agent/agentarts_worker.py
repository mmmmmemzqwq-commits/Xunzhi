"""Explicit server-owned queue pump; no provider adapter is created here."""
import threading

from .agentarts_runs import AgentArtsRunService
from .store import StoreError


class AgentArtsDispatchWorker:
    def __init__(self,runs):
        if type(runs) is not AgentArtsRunService:
            raise ValueError('explicit_agentarts_installation_required')
        runs._policy_document()
        self.runs=runs
        self._stop=threading.Event()
        self._lock=threading.Lock()
        self._thread=None
        self.failure_code=None

    @property
    def alive(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._lock:
            if self._stop.is_set():
                raise RuntimeError('agentarts_worker_closed')
            if self._thread is not None:
                return
            self._thread=threading.Thread(target=self._pump,name='ict-agentarts-dispatch',daemon=True)
            self._thread.start()

    def _pump(self):
        while not self._stop.is_set():
            try:
                dispatched=self.runs.dispatch_next()
            except StoreError:
                # Queue journals are authoritative. A transient unavailable
                # store neither refunds the reservation nor creates a retry.
                self._stop.wait(1)
                continue
            except Exception:
                self.failure_code='agentarts_worker_stopped'
                return
            if dispatched is None:
                self._stop.wait(.25)

    def close(self):
        with self._lock:
            self._stop.set()
            thread=self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1)
        # A concurrent send may still be in flight after close. The durable
        # pre-send marker controls reconciliation; shutdown is not a receipt.
        return not self.alive
