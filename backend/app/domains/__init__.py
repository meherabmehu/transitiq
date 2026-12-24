"""Domain extension points for Phase 2B.

Each domain module defines a service ``Protocol`` (and a repository / data-adapter
protocol where relevant), PROVISIONAL Pydantic contracts, and an ``Unavailable*``
implementation that raises ``ServiceNotImplementedError`` (HTTP 501 ``NOT_IMPLEMENTED``).
Phase 2B replaces the unavailable implementation in the service registry; routers do
not change.
"""
