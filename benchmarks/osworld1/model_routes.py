"""The model routes a placed participant may use. One catalogue version serves every route here.

A route fixes the model ID and the exact native Messages request shape the host route accepts. A run selects it
with the version's route option (OSD_ROUTE), never through the assistance profile, so raw and assisted runs on one
route always use the same model and request shape. The real provider and its credential stay with the
operator's Nullius relay: the participant only ever holds the placeholder.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType

PLACEHOLDER = "nullius-relay"
MAX_OUTPUT = 8192
DEFAULT_ROUTE = "haiku-direct"


@dataclass(frozen=True)
class Route:
    name: str
    model: str
    beta: str | None  # the exact anthropic-beta header the shipping client sends, or None for no header
    thinking: dict | None = field(default=None, hash=False)  # the exact thinking field, or None for absent


ROUTES = MappingProxyType({
    # Direct Anthropic Claude Haiku 5.5: the authorized small-test route. Unchanged request shape.
    "haiku-direct": Route("haiku-direct", "claude-haiku-5-5", "thinking-binding-controls-2026-08-01",
                          MappingProxyType({"type": "adaptive",
                                            "block_binding": MappingProxyType({"prefix_mismatch_behavior": "drop_block"})})),
    # Meta Muse Ember 1.1 through OpenRouter's Messages endpoint behind the relay. Offline-qualified only:
    # the shipping native client sends no thinking field and no beta header for this model.
    "ember-openrouter": Route("ember-openrouter", "meta/muse-ember-1.1", None, None),
})


def plain(value):
    """A JSON-comparable copy of a route field (mapping proxies become dicts)."""
    if isinstance(value, MappingProxyType) or isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    return value


def route(name: str | None) -> Route:
    """The selected route for OSD_ROUTE; an absent value is the original direct Haiku route."""
    selected = DEFAULT_ROUTE if name is None else name
    if selected not in ROUTES:
        raise ValueError("unknown model route")
    return ROUTES[selected]


def check_identity(env) -> Route:
    """The participant's model identity must match its selected route exactly."""
    selected = route(env.get("OSD_ROUTE"))
    if env.get("OSD_MODEL") != selected.model or env.get("OSD_KEY") != PLACEHOLDER or env.get("OSD_API") != "messages":
        raise ValueError("unexpected participant model identity")
    return selected
