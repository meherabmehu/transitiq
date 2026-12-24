"""Channel-level read permissions for WebSocket subscriptions.

=================  =============================================  ===========================================
Channel            Who may subscribe                              Why
=================  =============================================  ===========================================
``traffic``        anyone (anonymous included)                    Same data as the public ``GET /traffic``.
``alerts``         anyone                                         Same as public ``GET /alerts``; alerts are
                                                                  meant for road users.
``routes``         anyone                                         Route updates for public route requests.
``closures``       anyone                                         Road users need closures; the payload is
                                                                  road id, closed flag, times (no actor).
``network_health`` anyone                                         Operational health summary, no secrets.
``incidents``      traffic_operator, emergency_operator, admin    Live operator stream: carries the acting
                                                                  operator's name, template ids and scheduled
                                                                  (future) incidents before they take effect.
                                                                  The public sees active effects through
                                                                  ``closures`` and the REST list.
``simulation``     traffic_operator, emergency_operator, admin    Digital-twin frames are counterfactual
                                                                  (what-if) states; streaming them publicly
                                                                  risks being mistaken for real conditions,
                                                                  and full-network frames every interval are
                                                                  the most bandwidth-heavy stream.
``emergency``      emergency_operator, admin                      Emergency vehicle requests (origin,
                                                                  hospital) are sensitive operational data.
=================  =============================================  ===========================================

``admin`` satisfies every requirement (``app.core.security.role_satisfies``).
"""

from __future__ import annotations

from app.core.config import Role
from app.core.security import Principal, role_satisfies
from app.realtime.events import Channel

PUBLIC: frozenset[Role] = frozenset()
OPERATORS: frozenset[Role] = frozenset({Role.TRAFFIC_OPERATOR, Role.EMERGENCY_OPERATOR})

CHANNEL_ROLES: dict[Channel, frozenset[Role]] = {
    Channel.TRAFFIC: PUBLIC,
    Channel.ALERTS: PUBLIC,
    Channel.ROUTES: PUBLIC,
    Channel.CLOSURES: PUBLIC,
    Channel.NETWORK_HEALTH: PUBLIC,
    Channel.INCIDENTS: OPERATORS,
    Channel.SIMULATION: OPERATORS,
    Channel.EMERGENCY: frozenset({Role.EMERGENCY_OPERATOR}),
}


def required_roles(channel: Channel) -> list[str]:
    """Role names that may read ``channel`` ([] = public). ``admin`` is always included."""
    roles = CHANNEL_ROLES[channel]
    if not roles:
        return []
    return sorted({r.value for r in roles} | {Role.ADMIN.value})


def can_read(principal: Principal, channel: Channel) -> bool:
    return role_satisfies(principal, CHANNEL_ROLES[channel])


def is_public(channel: Channel) -> bool:
    return not CHANNEL_ROLES[channel]


def permission_table() -> dict[str, list[str]]:
    return {c.value: required_roles(c) for c in Channel}
