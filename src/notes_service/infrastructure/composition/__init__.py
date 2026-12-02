"""The composition adapters.

:mod:`.composition_wire` defines what a legal composition is;
:mod:`.http_composer` is the transport that carries one over HTTPS. Kept apart
for the same reason the decisioning package separates its wire from its
transports: a second vendor should reuse the contract, not the client.
"""
