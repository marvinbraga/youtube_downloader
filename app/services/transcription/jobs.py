"""Registro em memória das transcrições enfileiradas ou em execução.

O status no banco não basta para saber se um worker ainda pode escrever: uma
retranscrição cancelada volta para "ended", e um item cancelado pode ser
reenviado enquanto o worker antigo ainda roda. Cada envio recebe um
``TranscriptionJob`` próprio; o worker só escreve segurando ``job.lock`` e com
``job.cancelled`` falso.
"""

import asyncio
import threading
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

JobKey = Tuple[str, str]  # (media_type, media_id)

_LOCK_POLL_SECONDS = 0.01


@dataclass(eq=False)
class TranscriptionJob:
    key: JobKey
    # Seção crítica do worker: checar cancelamento + gravar arquivo/status.
    lock: threading.Lock = field(default_factory=threading.Lock)
    cancelled: bool = False
    finished: bool = False


class TranscriptionJobRegistry:
    """No máximo um job ativo por mídia."""

    def __init__(self) -> None:
        self._jobs: Dict[JobKey, TranscriptionJob] = {}
        self._guard = threading.Lock()

    def claim(self, key: JobKey) -> Optional[TranscriptionJob]:
        """Reserva a mídia; ``None`` se já houver um job ativo para ela."""
        with self._guard:
            current = self._jobs.get(key)
            if current is not None and not current.finished:
                return None
            job = TranscriptionJob(key)
            self._jobs[key] = job
            return job

    def release(self, job: TranscriptionJob) -> None:
        """Libera a mídia, sem afetar um job mais novo da mesma mídia."""
        with self._guard:
            if self._jobs.get(job.key) is job:
                del self._jobs[job.key]

    async def cancel(self, key: JobKey) -> bool:
        """Cancela o job ativo. Ao retornar, o worker não escreve mais nada.

        Espera (sem bloquear o event loop) o worker sair da seção crítica.
        Retorna ``False`` se não havia job ou se ele acabou de concluir.
        """
        with self._guard:
            job = self._jobs.get(key)
        if job is None:
            return False
        while not job.lock.acquire(blocking=False):
            await asyncio.sleep(_LOCK_POLL_SECONDS)
        try:
            if job.finished:
                return False
            job.cancelled = True
        finally:
            job.lock.release()
        self.release(job)
        return True

    def clear(self) -> None:
        """Esquece todos os jobs (usado pelos testes)."""
        with self._guard:
            self._jobs.clear()
