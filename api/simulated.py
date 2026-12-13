from datetime import datetime

from terracotta.contracts import ResponseModel

__all__ = ["SimulatedSend"]

try:
    from terracotta.contracts import SimulatedSend  # type: ignore[attr-defined]
except ImportError:

    class SimulatedSend(ResponseModel):  # type: ignore[no-redef]
        thread_id: str
        owner_id: str
        subject: str
        body: str
        sent_at: datetime
