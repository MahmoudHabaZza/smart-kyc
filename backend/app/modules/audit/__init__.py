"""Feature module: tamper-evident audit log.

``audit.record(...)`` is the reusable service used by endpoints and domain
services; ``record_request(...)`` is the HTTP-helper variant that fills the IP
and user-agent from a FastAPI ``Request``.
"""

from app.modules.audit.service import record, record_request

__all__ = ["record", "record_request"]
