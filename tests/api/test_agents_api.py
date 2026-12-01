"""HTTP tests for the agent identity, delegation, token, and approval surface.

These run end to end through the real app, real persistence, and the real demo
authentication, so they pin the *edge* behaviour of the agent context — the part
a domain test cannot see:

* a non-owner receives **404, not 403** for an agent or delegation, because an
  agent's existence is itself private and must not be probeable;
* a request that exceeds the agent's ceiling or asks for a policy-only
  capability receives **403** — the caller knows the agent exists, so hiding it
  would be a lie;
* the raw token secret is returned **exactly once** at issuance, and no read
  path ever echoes it back;
* a token is bound to its **audience**, so a tool-gateway token is refused by
  the Notes API;
* **revocation is immediate** — revoking a delegation or an agent kills derived
  tokens on the very next request, not at expiry;
* no owner or delegator is ever read from a request body.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from tests.conftest import ALICE, BOB, CAROL, auth_headers

READ = "read_note"
SEARCH = "search_notes"
UPDATE = "update_note"
DELETE = "delete_note"
ORG_SEARCH = "org_search"
NOTES_API = "notes-api"
TOOL_GATEWAY = "tool-gateway"


def register_agent(
    client: TestClient,
    owner: str = ALICE,
    *,
    capabilities: list[str] | None = None,
    runtime_identity: str = "svc-summarizer",
    display_name: str = "Summarizer",
    max_token_ttl_seconds: int | None = None,
) -> dict:
    body: dict[str, object] = {
        "display_name": display_name,
        "runtime_identity": runtime_identity,
        "capabilities": capabilities if capabilities is not None else [READ, UPDATE],
    }
    if max_token_ttl_seconds is not None:
        body["max_token_ttl_seconds"] = max_token_ttl_seconds
    response = client.post("/api/v1/agents", headers=auth_headers(owner), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def grant(client: TestClient, agent_id: str, capabilities: list[str], actor: str = ALICE) -> dict:
    response = client.post(
        f"/api/v1/agents/{agent_id}/delegations",
        headers=auth_headers(actor),
        json={"capabilities": capabilities},
    )
    assert response.status_code == 201, response.text
    return response.json()


def issue_token(
    client: TestClient,
    delegation_id: str,
    *,
    capabilities: list[str],
    audience: str = NOTES_API,
    ttl_seconds: int = 300,
    actor: str = ALICE,
) -> dict:
    response = client.post(
        f"/api/v1/agents/delegations/{delegation_id}/tokens",
        headers=auth_headers(actor),
        json={
            "capabilities": capabilities,
            "audience": audience,
            "ttl_seconds": ttl_seconds,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def resolve(client: TestClient, secret: str, audience: str = NOTES_API) -> object:
    return client.post(
        "/api/v1/agents/tokens/resolve",
        headers=auth_headers(ALICE),
        json={"secret": secret, "audience": audience},
    )


class TestAgentRegistrationHttp:
    def test_registration_returns_the_agent_without_an_owner_field(
        self, client: TestClient
    ) -> None:
        agent = register_agent(client)

        assert agent["display_name"] == "Summarizer"
        assert agent["status"] == "active"
        assert sorted(agent["capabilities"]) == [READ, UPDATE]
        assert "owner_user_id" not in agent
        assert "owner" not in agent

    def test_an_owner_cannot_be_supplied_in_the_body(self, client: TestClient) -> None:
        # ``AgentRegisterRequest`` is strict, so an extra owner field is a 422,
        # not a silently-ignored field. This is the edge-level proof that no
        # owner is ever taken from the body.
        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "Sneaky",
                "runtime_identity": "svc-sneaky",
                "capabilities": [READ],
                "owner_user_id": BOB,
            },
        )

        assert response.status_code == 422, response.text

    def test_registering_org_search_is_refused(self, client: TestClient) -> None:
        # org_search is service-agent-policy only; a user cannot register it.
        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "TooWide",
                "runtime_identity": "svc-toowide",
                "capabilities": [ORG_SEARCH],
            },
        )

        assert response.status_code == 403, response.text

    def test_an_unknown_capability_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "Bogus",
                "runtime_identity": "svc-bogus",
                "capabilities": ["teleport"],
            },
        )

        assert response.status_code == 422, response.text

    def test_an_empty_capability_list_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "Empty",
                "runtime_identity": "svc-empty",
                "capabilities": [],
            },
        )

        assert response.status_code == 422, response.text

    def test_a_duplicate_runtime_identity_is_rejected(self, client: TestClient) -> None:
        register_agent(client, runtime_identity="svc-dup")

        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "Dup",
                "runtime_identity": "svc-dup",
                "capabilities": [READ],
            },
        )

        assert response.status_code == 422, response.text

    def test_a_duplicate_runtime_identity_in_another_case_is_rejected(
        self, client: TestClient
    ) -> None:
        register_agent(client, runtime_identity="svc-case")

        response = client.post(
            "/api/v1/agents",
            headers=auth_headers(ALICE),
            json={
                "display_name": "Case",
                "runtime_identity": "SVC-CASE",
                "capabilities": [READ],
            },
        )

        assert response.status_code == 422, response.text


class TestAgentListingHttp:
    def test_list_returns_only_the_callers_agents(self, client: TestClient) -> None:
        register_agent(client, ALICE, runtime_identity="svc-alice")
        register_agent(client, BOB, runtime_identity="svc-bob")

        listing = client.get("/api/v1/agents", headers=auth_headers(ALICE))

        assert listing.status_code == 200
        body = listing.json()
        assert [item["runtime_identity"] for item in body["items"]] == ["svc-alice"]
        assert body["meta"]["total"] == 1

    def test_total_is_the_set_size_not_the_page_size(self, client: TestClient) -> None:
        for index in range(3):
            register_agent(client, ALICE, runtime_identity=f"svc-alice-{index}")

        page = client.get("/api/v1/agents?limit=1&offset=0", headers=auth_headers(ALICE)).json()

        assert len(page["items"]) == 1
        # A page-derived total would read "1" and hide that two more exist, so an
        # owner could not tell a complete listing from a truncated one.
        assert page["meta"]["total"] == 3
        assert page["meta"]["limit"] == 1
        assert page["meta"]["offset"] == 0

    def test_offset_walks_the_set_without_repeating_a_row(self, client: TestClient) -> None:
        # Agents registered in the same request burst share created_at to the
        # microsecond; an order that is not total would let the window shift so a
        # row repeats while another is skipped. The adapter adds an id tiebreak
        # for that case. This pins the observable contract — pages are disjoint
        # and together cover the set — rather than the tiebreak itself.
        for index in range(3):
            register_agent(client, ALICE, runtime_identity=f"svc-alice-{index}")

        first = client.get("/api/v1/agents?limit=2&offset=0", headers=auth_headers(ALICE)).json()[
            "items"
        ]
        second = client.get("/api/v1/agents?limit=2&offset=2", headers=auth_headers(ALICE)).json()[
            "items"
        ]

        first_ids = {item["id"] for item in first}
        second_ids = {item["id"] for item in second}
        assert first_ids.isdisjoint(second_ids)
        assert len(first_ids | second_ids) == 3

        replay = client.get("/api/v1/agents?limit=2&offset=0", headers=auth_headers(ALICE)).json()[
            "items"
        ]
        assert [item["id"] for item in replay] == [item["id"] for item in first]

    def test_total_counts_only_the_callers_agents(self, client: TestClient) -> None:
        register_agent(client, ALICE, runtime_identity="svc-alice")
        for index in range(3):
            register_agent(client, BOB, runtime_identity=f"svc-bob-{index}")

        page = client.get("/api/v1/agents?limit=1&offset=0", headers=auth_headers(ALICE)).json()

        # An unscoped count would report 4 and leak how many agents others hold.
        assert page["meta"]["total"] == 1

    def test_a_page_beyond_the_set_is_empty_not_an_error(self, client: TestClient) -> None:
        register_agent(client, ALICE, runtime_identity="svc-alice")

        page = client.get("/api/v1/agents?limit=10&offset=5", headers=auth_headers(ALICE))

        assert page.status_code == 200
        assert page.json()["items"] == []
        # The total still describes the set, so an empty page past the end is
        # distinguishable from an empty account.
        assert page.json()["meta"]["total"] == 1

    def test_a_page_size_beyond_the_cap_is_rejected(self, client: TestClient) -> None:
        response = client.get("/api/v1/agents?limit=201", headers=auth_headers(ALICE))

        assert response.status_code == 422, response.text

    def test_a_non_owner_gets_404_not_403_on_get(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE)

        response = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers(BOB))

        assert response.status_code == 404, response.text
        assert "not found" in response.json()["error"]["message"].lower()

    def test_the_owner_can_get_their_own_agent(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE)

        response = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))

        assert response.status_code == 200
        assert response.json()["id"] == agent["id"]

    def test_a_malformed_agent_id_is_rejected(self, client: TestClient) -> None:
        response = client.get("/api/v1/agents/not-a-uuid", headers=auth_headers(ALICE))

        assert response.status_code == 422, response.text


class TestDelegationHttp:
    def test_granting_within_the_ceiling_narrows_the_set(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE, SEARCH])

        delegation = grant(client, agent["id"], [READ])

        assert delegation["agent_id"] == agent["id"]
        assert delegation["capabilities"] == [READ]
        assert delegation["status"] == "active"

    def test_granting_above_the_ceiling_is_forbidden(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])

        response = client.post(
            f"/api/v1/agents/{agent['id']}/delegations",
            headers=auth_headers(ALICE),
            json={"capabilities": [READ, DELETE]},
        )

        assert response.status_code == 403, response.text

    def test_granting_org_search_is_forbidden(self, client: TestClient) -> None:
        # Even an agent that held org_search could not have it delegated.
        agent = register_agent(client, capabilities=[READ])

        response = client.post(
            f"/api/v1/agents/{agent['id']}/delegations",
            headers=auth_headers(ALICE),
            json={"capabilities": [ORG_SEARCH]},
        )

        assert response.status_code == 403, response.text

    def test_a_non_owner_cannot_delegate_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])

        response = client.post(
            f"/api/v1/agents/{agent['id']}/delegations",
            headers=auth_headers(BOB),
            json={"capabilities": [READ]},
        )

        assert response.status_code == 404, response.text

    def test_a_revoked_agent_cannot_be_delegated_to(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])
        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))

        response = client.post(
            f"/api/v1/agents/{agent['id']}/delegations",
            headers=auth_headers(ALICE),
            json={"capabilities": [READ]},
        )

        assert response.status_code == 403, response.text

    def test_a_non_owner_cannot_revoke_a_delegation_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])

        response = client.delete(
            f"/api/v1/agents/delegations/{delegation['id']}", headers=auth_headers(BOB)
        )

        assert response.status_code == 404, response.text

    def test_the_owner_can_revoke_a_delegation(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])

        response = client.delete(
            f"/api/v1/agents/delegations/{delegation['id']}", headers=auth_headers(ALICE)
        )

        assert response.status_code == 204, response.text


class TestDelegationListingHttp:
    """The read path that makes *narrow* revocation usable.

    A delegation id used to exist only in the ``POST`` response that created it.
    A delegator who lost that response could not name the grant to withdraw it, so
    the only reachable remedy was ``RevokeAgent`` — which also kills every other
    grant, every token, and the agent itself. These pin the listing that fixes
    that, including the ownership boundary and the total's meaning.
    """

    def test_listing_recovers_the_id_needed_to_revoke_one_grant(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE])
        grant(client, agent["id"], [READ])
        second = grant(client, agent["id"], [UPDATE])

        listing = client.get(
            f"/api/v1/agents/{agent['id']}/delegations", headers=auth_headers(ALICE)
        )

        assert listing.status_code == 200, listing.text
        ids = [item["id"] for item in listing.json()["items"]]
        assert second["id"] in ids

        # The id read back is enough to withdraw exactly this grant...
        revoke = client.delete(
            f"/api/v1/agents/delegations/{second['id']}", headers=auth_headers(ALICE)
        )
        assert revoke.status_code == 204, revoke.text

        # ...and the other grant survives, which is the whole point: the narrow
        # remedy is reachable without the emergency stop that kills the agent.
        after = client.get(
            f"/api/v1/agents/{agent['id']}/delegations", headers=auth_headers(ALICE)
        ).json()
        statuses = {item["id"]: item["status"] for item in after["items"]}
        assert statuses[second["id"]] == "revoked"
        assert "active" in statuses.values()

    def test_a_non_owner_gets_404_not_403(self, client: TestClient) -> None:
        # An agent's existence is private, so the listing must not confirm it.
        agent = register_agent(client, ALICE, capabilities=[READ])
        grant(client, agent["id"], [READ])

        response = client.get(
            f"/api/v1/agents/{agent['id']}/delegations", headers=auth_headers(BOB)
        )

        assert response.status_code == 404, response.text

    def test_an_unknown_agent_is_404(self, client: TestClient) -> None:
        response = client.get(
            "/api/v1/agents/00000000-0000-0000-0000-000000000000/delegations",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 404, response.text

    def test_the_status_filter_narrows_to_active_or_revoked(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE])
        kept = grant(client, agent["id"], [READ])
        gone = grant(client, agent["id"], [UPDATE])
        client.delete(f"/api/v1/agents/delegations/{gone['id']}", headers=auth_headers(ALICE))

        active = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?status=active",
            headers=auth_headers(ALICE),
        ).json()
        revoked = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?status=revoked",
            headers=auth_headers(ALICE),
        ).json()

        assert [item["id"] for item in active["items"]] == [kept["id"]]
        assert [item["id"] for item in revoked["items"]] == [gone["id"]]
        # The default listing keeps both, so a withdrawn grant does not vanish.
        everything = client.get(
            f"/api/v1/agents/{agent['id']}/delegations", headers=auth_headers(ALICE)
        ).json()
        assert everything["meta"]["total"] == 2

    def test_an_unknown_status_is_rejected_as_a_client_error(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        grant(client, agent["id"], [READ])

        response = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?status=banana",
            headers=auth_headers(ALICE),
        )

        # 422 from query validation, never a 500 from an unhandled ValueError.
        assert response.status_code == 422, response.text

    def test_total_is_the_set_size_not_the_page_size(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        for _ in range(3):
            grant(client, agent["id"], [READ])

        page = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?limit=1&offset=0",
            headers=auth_headers(ALICE),
        ).json()

        assert len(page["items"]) == 1
        # A page-derived total would read "1" and hide that two more exist.
        assert page["meta"]["total"] == 3
        assert page["meta"]["limit"] == 1
        assert page["meta"]["offset"] == 0

    def test_offset_walks_the_set_without_repeating_a_row(self, client: TestClient) -> None:
        # Delegations granted in the same request burst share created_at to the
        # microsecond, and an unstable tie order would shift the window so a row
        # repeats while another is skipped. The adapter adds an id tiebreak for
        # that case; SQLite happens to return insertion order for ties, so this
        # pins the observable contract (pages are disjoint and together cover the
        # set) rather than the tiebreak itself.
        agent = register_agent(client, capabilities=[READ])
        for _ in range(3):
            grant(client, agent["id"], [READ])

        first = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?limit=2&offset=0",
            headers=auth_headers(ALICE),
        ).json()["items"]
        second = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?limit=2&offset=2",
            headers=auth_headers(ALICE),
        ).json()["items"]

        first_ids = {item["id"] for item in first}
        second_ids = {item["id"] for item in second}
        assert first_ids.isdisjoint(second_ids)
        assert len(first_ids | second_ids) == 3

        # Repeating the same page must return the same rows: a window that moves
        # between identical requests is the failure mode paging depends on not
        # happening.
        replay = client.get(
            f"/api/v1/agents/{agent['id']}/delegations?limit=2&offset=0",
            headers=auth_headers(ALICE),
        ).json()["items"]
        assert [item["id"] for item in replay] == [item["id"] for item in first]


class TestTokenIssuanceHttp:
    def test_issuing_returns_the_secret_once_and_no_hash(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE])
        delegation = grant(client, agent["id"], [READ, UPDATE])

        token = issue_token(client, delegation["id"], capabilities=[READ])

        assert token["secret"]
        assert token["capabilities"] == [READ]
        assert token["audience"] == NOTES_API
        # The stored hash must never be exposed on any response.
        assert "token_hash" not in token

    def test_two_issuances_yield_different_secrets(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])

        first = issue_token(client, delegation["id"], capabilities=[READ])
        second = issue_token(client, delegation["id"], capabilities=[READ])

        assert first["secret"] != second["secret"]

    def test_issuing_above_the_delegation_is_forbidden(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE])
        delegation = grant(client, agent["id"], [READ])

        response = client.post(
            f"/api/v1/agents/delegations/{delegation['id']}/tokens",
            headers=auth_headers(ALICE),
            json={"capabilities": [READ, UPDATE], "audience": NOTES_API, "ttl_seconds": 60},
        )

        assert response.status_code == 403, response.text

    def test_issuing_beyond_the_agent_maximum_ttl_is_rejected(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ], max_token_ttl_seconds=60)
        delegation = grant(client, agent["id"], [READ])

        response = client.post(
            f"/api/v1/agents/delegations/{delegation['id']}/tokens",
            headers=auth_headers(ALICE),
            json={"capabilities": [READ], "audience": NOTES_API, "ttl_seconds": 61},
        )

        assert response.status_code == 422, response.text

    def test_a_non_owner_cannot_issue_a_token_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])

        response = client.post(
            f"/api/v1/agents/delegations/{delegation['id']}/tokens",
            headers=auth_headers(BOB),
            json={"capabilities": [READ], "audience": NOTES_API, "ttl_seconds": 60},
        )

        assert response.status_code == 404, response.text

    def test_a_revoked_delegation_cannot_mint_a_token(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        client.delete(f"/api/v1/agents/delegations/{delegation['id']}", headers=auth_headers(ALICE))

        response = client.post(
            f"/api/v1/agents/delegations/{delegation['id']}/tokens",
            headers=auth_headers(ALICE),
            json={"capabilities": [READ], "audience": NOTES_API, "ttl_seconds": 60},
        )

        assert response.status_code == 403, response.text


class TestTokenResolutionHttp:
    def test_a_valid_token_resolves_to_its_agent(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ, UPDATE])
        delegation = grant(client, agent["id"], [READ, UPDATE])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        response = resolve(client, token["secret"])

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["agent"]["id"] == agent["id"]
        assert body["delegation_id"] == delegation["id"]
        assert body["capabilities"] == [READ]
        assert body["audience"] == NOTES_API

    def test_resolution_never_echoes_the_secret(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        response = resolve(client, token["secret"])

        assert token["secret"] not in response.text

    def test_an_unknown_secret_is_rejected(self, client: TestClient) -> None:
        response = resolve(client, "not-a-real-token")

        assert response.status_code == 403, response.text

    def test_a_token_is_refused_by_the_wrong_audience(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ], audience=TOOL_GATEWAY)

        response = resolve(client, token["secret"], audience=NOTES_API)

        assert response.status_code == 403, response.text

    def test_a_token_is_accepted_by_its_own_audience(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ], audience=TOOL_GATEWAY)

        response = resolve(client, token["secret"], audience=TOOL_GATEWAY)

        assert response.status_code == 200, response.text

    def test_introspection_is_refused_without_an_authenticated_caller(
        self, client: TestClient
    ) -> None:
        # Holding the secret is not sufficient: introspection is a privileged
        # operation, so an agent cannot use it to inspect its own token.
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        response = client.post(
            "/api/v1/agents/tokens/resolve",
            json={"secret": token["secret"], "audience": NOTES_API},
        )

        assert response.status_code == 401, response.text

    def test_introspection_never_discloses_the_agents_capability_ceiling(
        self, client: TestClient
    ) -> None:
        # The agent may hold UPDATE while this token carries only READ. The
        # ceiling is owner-only: returning it here would tell a token holder
        # which capabilities exist to escalate towards.
        agent = register_agent(client, capabilities=[READ, UPDATE])
        delegation = grant(client, agent["id"], [READ, UPDATE])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        body = resolve(client, token["secret"]).json()

        assert body["capabilities"] == [READ]
        assert "capabilities" not in body["agent"], body["agent"]
        assert UPDATE not in json.dumps(body)


class TestRevocationIsImmediate:
    def test_revoking_a_delegation_kills_a_derived_token_on_the_next_request(
        self, client: TestClient
    ) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        # Live now.
        assert resolve(client, token["secret"]).status_code == 200

        client.delete(f"/api/v1/agents/delegations/{delegation['id']}", headers=auth_headers(ALICE))

        # Dead immediately, well before the token's own expiry.
        assert resolve(client, token["secret"]).status_code == 403

    def test_revoking_an_agent_kills_its_tokens_on_the_next_request(
        self, client: TestClient
    ) -> None:
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        assert resolve(client, token["secret"]).status_code == 200

        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))

        assert resolve(client, token["secret"]).status_code == 403

    def test_revoking_an_agent_marks_it_revoked(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])

        client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))

        fetched = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))
        assert fetched.status_code == 200
        assert fetched.json()["status"] == "revoked"
        assert fetched.json()["revoked_at"] is not None

    def test_revocation_is_enforced_at_two_independent_layers(self, client: TestClient) -> None:
        # Revocation is covered twice: the revoke path bulk-revokes derived
        # tokens, *and* resolution re-checks the delegation. Either alone kills a
        # token, so removing one leaves the other working. This test pins the
        # observable outcome — a derived token dies on the next request — so a
        # refactor that drops *both* layers is caught even though dropping one is
        # invisible here. Mutation testing confirmed that removing both fails
        # this test while removing either alone does not.
        agent = register_agent(client, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ])
        token = issue_token(client, delegation["id"], capabilities=[READ])

        client.delete(f"/api/v1/agents/delegations/{delegation['id']}", headers=auth_headers(ALICE))

        assert resolve(client, token["secret"]).status_code == 403

    def test_a_non_owner_cannot_revoke_an_agent_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[READ])

        response = client.delete(f"/api/v1/agents/{agent['id']}", headers=auth_headers(BOB))

        assert response.status_code == 404, response.text
        # And it is genuinely untouched.
        still_active = client.get(f"/api/v1/agents/{agent['id']}", headers=auth_headers(ALICE))
        assert still_active.json()["status"] == "active"


class TestDelegatorTenantAccess:
    """An agent's authority is its delegator's authority, and no more.

    ``_actor_principal`` makes every tool call act *as the delegator*, so an
    agent must not outlive the delegator's entitlement to the tenant. The human
    paths already enforce this (NEX-006: OIDC callback, session resolution,
    bearer provider all call ``ensure_tenant_access``), but token resolution is
    a fourth way to establish an identity and it did not. A suspended or
    deprovisioned delegator therefore kept a fully working agent: the offboarding
    gap NEX-006 closed for people, reopened one layer up for their agents.
    """

    def _suspended_delegator_token(self, client: TestClient) -> tuple[dict, str, str]:
        """Bob's agent token, with Bob's only membership suspended.

        Bob delegates (he owns the agent) but Alice introspects, because the
        resolution endpoint needs *an* authenticated human, not the delegator.
        Bob cannot call it himself once suspended — his own requests are 401 at
        the human boundary — which is exactly why the check has to exist on the
        resolution path: nothing else looks at the delegator.
        """
        org = client.post(
            "/api/v1/organizations",
            headers=auth_headers(ALICE),
            json={"name": "Acme", "slug": "acme"},
        )
        assert org.status_code == 201, org.text
        org_id = org.json()["id"]

        invited = client.post(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers(ALICE),
            json={"user_id": BOB, "role": "org_member"},
        )
        assert invited.status_code == 201, invited.text
        bob_membership_id = invited.json()["id"]

        agent = register_agent(client, BOB, capabilities=[READ])
        delegation = grant(client, agent["id"], [READ], actor=BOB)
        token = issue_token(client, delegation["id"], capabilities=[READ], actor=BOB)

        # Live while Bob still belongs to a tenant.
        assert resolve(client, token["secret"]).status_code == 200

        suspended = client.post(
            f"/api/v1/organizations/{org_id}/members/{bob_membership_id}/suspend",
            headers=auth_headers(ALICE),
        )
        assert suspended.status_code == 200, suspended.text
        return token, org_id, bob_membership_id

    def test_a_suspended_delegators_agent_token_is_refused(self, client: TestClient) -> None:
        token, _org_id, _membership_id = self._suspended_delegator_token(client)

        # Bob has no standing in any tenant, so the agent he delegated to must
        # stop working on the very next request.
        assert resolve(client, token["secret"]).status_code == 403

    def test_reactivating_the_delegator_restores_the_agent(self, client: TestClient) -> None:
        token, org_id, membership_id = self._suspended_delegator_token(client)
        assert resolve(client, token["secret"]).status_code == 403

        restored = client.post(
            f"/api/v1/organizations/{org_id}/members/{membership_id}/reactivate",
            headers=auth_headers(ALICE),
        )
        assert restored.status_code == 200, restored.text

        # Suspension is a reversible pause, so the refusal must lift with it —
        # otherwise the check would be indistinguishable from a broken token.
        assert resolve(client, token["secret"]).status_code == 200


class TestApprovalHttp:
    def test_a_sensitive_action_opens_a_pending_request(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])

        response = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        )

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["status"] == "pending"
        assert body["capability"] == DELETE
        assert body["decided_by_user_id"] is None

    def test_a_non_sensitive_action_needs_no_approval(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[READ])

        response = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": READ, "resource_ref": "note-42"},
        )

        assert response.status_code == 422, response.text

    def test_a_human_owner_approves_and_is_recorded(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()

        response = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(ALICE),
            json={"approve": True, "reason": "verified"},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "approved"
        assert body["decided_by_user_id"] == ALICE
        assert body["reason"] == "verified"

    def test_a_non_owner_cannot_decide_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()

        response = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(BOB),
            json={"approve": True},
        )

        assert response.status_code == 404, response.text

    def test_a_request_cannot_be_decided_twice(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()
        client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(ALICE),
            json={"approve": True},
        )

        second = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(ALICE),
            json={"approve": False},
        )

        assert second.status_code == 403, second.text

    def test_pending_approvals_are_listed_for_the_owner(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        )

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals", headers=auth_headers(ALICE)
        )

        assert response.status_code == 200
        body = response.json()
        assert len(body["items"]) == 1
        assert body["items"][0]["status"] == "pending"

    def test_a_non_owner_cannot_list_approvals_and_gets_404(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[DELETE])

        response = client.get(f"/api/v1/agents/{agent['id']}/approvals", headers=auth_headers(BOB))

        assert response.status_code == 404, response.text


class TestDecidedApprovalsRemainReadable:
    """A decision must not erase the record from the API.

    The listing used to return pending requests only, so the moment a human
    approved or denied, the request vanished from the only read path. An approver
    could not confirm what they had approved and an auditor had no API view of the
    grant at all — the audit trail held the only copy. These pin both read paths
    that fix it: a status filter on the listing, and a direct read by id.
    """

    @staticmethod
    def _decided(client: TestClient, *, approve: bool, owner: str = ALICE) -> tuple[dict, dict]:
        agent = register_agent(client, owner, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(owner),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()
        decided = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(owner),
            json={"approve": approve, "reason": "checked"},
        )
        assert decided.status_code == 200, decided.text
        return agent, decided.json()

    def test_the_default_listing_is_still_the_pending_queue(self, client: TestClient) -> None:
        agent, _ = self._decided(client, approve=True)

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals", headers=auth_headers(ALICE)
        )

        assert response.status_code == 200, response.text
        assert response.json()["items"] == []

    def test_an_approved_request_is_listed_by_status(self, client: TestClient) -> None:
        agent, decided = self._decided(client, approve=True)

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?status=approved",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert [item["id"] for item in items] == [decided["id"]]
        assert items[0]["decided_by_user_id"] == ALICE
        assert items[0]["reason"] == "checked"

    def test_a_denied_request_is_listed_by_status(self, client: TestClient) -> None:
        agent, decided = self._decided(client, approve=False)

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?status=denied",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 200, response.text
        assert [item["id"] for item in response.json()["items"]] == [decided["id"]]

    def test_a_revoked_request_is_listed_by_status(self, client: TestClient) -> None:
        agent, approved = self._decided(client, approve=True)
        revoked = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "no longer needed"},
        )
        assert revoked.status_code == 200, revoked.text

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?status=revoked",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 200, response.text
        assert [item["id"] for item in response.json()["items"]] == [approved["id"]]

    def test_a_decided_request_is_readable_by_id(self, client: TestClient) -> None:
        _, decided = self._decided(client, approve=True)

        response = client.get(
            f"/api/v1/agents/approvals/{decided['id']}", headers=auth_headers(ALICE)
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == decided["id"]
        assert body["status"] == "approved"
        assert body["decided_by_user_id"] == ALICE

    def test_reading_another_users_approval_gets_404(self, client: TestClient) -> None:
        _, decided = self._decided(client, approve=True, owner=ALICE)

        response = client.get(
            f"/api/v1/agents/approvals/{decided['id']}", headers=auth_headers(BOB)
        )

        assert response.status_code == 404, response.text

    def test_reading_an_unknown_approval_gets_404(self, client: TestClient) -> None:
        response = client.get(
            "/api/v1/agents/approvals/99999999-9999-4999-8999-999999999999",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 404, response.text

    def test_an_unknown_status_is_rejected(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?status=not-a-state",
            headers=auth_headers(ALICE),
        )

        assert response.status_code == 422, response.text


class TestApprovalRevocationHttp:
    """Withdrawing a grant over HTTP, before the agent can spend it."""

    @staticmethod
    def _approved(client: TestClient, owner: str = ALICE) -> dict:
        agent = register_agent(client, owner, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(owner),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()
        approved = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/decision",
            headers=auth_headers(owner),
            json={"approve": True, "reason": "verified with the customer"},
        )
        assert approved.status_code == 200, approved.text
        return approved.json()

    def test_the_owner_can_withdraw_an_unspent_grant(self, client: TestClient) -> None:
        approved = self._approved(client)

        response = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "customer changed their mind"},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "revoked"
        assert body["revoked_by_user_id"] == ALICE
        assert body["revoked_at"] is not None
        assert body["revoke_reason"] == "customer changed their mind"

    def test_withdrawal_keeps_the_approvers_original_reason(self, client: TestClient) -> None:
        """Both halves of the audit story must survive the round trip."""
        approved = self._approved(client)

        response = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "customer changed their mind"},
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["reason"] == "verified with the customer"
        assert body["revoke_reason"] == "customer changed their mind"
        assert body["decided_by_user_id"] == ALICE

    def test_a_non_owner_cannot_withdraw_and_gets_404(self, client: TestClient) -> None:
        approved = self._approved(client, ALICE)

        response = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(BOB),
            json={"reason": "not mine"},
        )

        assert response.status_code == 404, response.text

    def test_a_pending_request_is_not_revocable(self, client: TestClient) -> None:
        """Pending is answered with a decision, not withdrawn."""
        agent = register_agent(client, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(ALICE),
            json={"capability": DELETE, "resource_ref": "note-42"},
        ).json()

        response = client.post(
            f"/api/v1/agents/approvals/{opened['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "too early"},
        )

        assert response.status_code == 403, response.text

    def test_a_grant_cannot_be_withdrawn_twice(self, client: TestClient) -> None:
        approved = self._approved(client)
        first = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "first"},
        )
        assert first.status_code == 200, first.text

        second = client.post(
            f"/api/v1/agents/approvals/{approved['id']}/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "again"},
        )

        assert second.status_code == 403, second.text

    def test_an_unknown_approval_is_not_found(self, client: TestClient) -> None:
        response = client.post(
            "/api/v1/agents/approvals/00000000-0000-0000-0000-000000000000/revoke",
            headers=auth_headers(ALICE),
            json={"reason": "nothing here"},
        )

        assert response.status_code == 404, response.text


class TestApprovalListingIsPaged:
    """An approval history is never pruned, so its read must be a window.

    The listing used to read every approval the agent ever opened and report
    ``total = len(items)``, which is a bounded-looking response that is actually
    unbounded: the body grew with the agent's whole history and the meta could not
    tell a complete set from the first page of thousands. These pin the window and,
    more importantly, that ``meta.total`` counts the *status*, not the page —
    a total equal to the page size is the same lie as no paging at all.
    """

    @staticmethod
    def _open(
        client: TestClient, agent_id: str, refs: list[str], *, owner: str = ALICE
    ) -> list[dict]:
        opened = []
        for ref in refs:
            response = client.post(
                f"/api/v1/agents/{agent_id}/approvals",
                headers=auth_headers(owner),
                json={"capability": DELETE, "resource_ref": ref},
            )
            assert response.status_code == 201, response.text
            opened.append(response.json())
        return opened

    def test_the_default_page_is_capped_and_the_total_is_the_whole_set(
        self, client: TestClient
    ) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        self._open(client, agent["id"], ["note-1", "note-2", "note-3"])

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=2", headers=auth_headers(ALICE)
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["items"]) == 2
        assert body["meta"] == {"total": 3, "limit": 2, "offset": 0}

    def test_every_page_draws_from_the_same_total(self, client: TestClient) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        opened = self._open(client, agent["id"], ["note-1", "note-2", "note-3"])

        first = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=1&offset=0",
            headers=auth_headers(ALICE),
        ).json()
        second = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=1&offset=1",
            headers=auth_headers(ALICE),
        ).json()

        assert first["meta"] == {"total": 3, "limit": 1, "offset": 0}
        assert second["meta"] == {"total": 3, "limit": 1, "offset": 1}
        assert len(first["items"]) == len(second["items"]) == 1
        assert first["items"][0]["id"] != second["items"][0]["id"]
        assert {first["items"][0]["id"], second["items"][0]["id"]} <= {
            item["id"] for item in opened
        }

    def test_an_offset_past_the_end_is_empty_but_still_counts_the_set(
        self, client: TestClient
    ) -> None:
        agent = register_agent(client, capabilities=[DELETE])
        self._open(client, agent["id"], ["note-1", "note-2"])

        body = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=10&offset=5",
            headers=auth_headers(ALICE),
        ).json()

        assert body["items"] == []
        assert body["meta"]["total"] == 2

    def test_total_counts_the_requested_status_not_the_pending_queue(
        self, client: TestClient
    ) -> None:
        """The store must filter, not the caller: a status total is that status only."""
        agent = register_agent(client, capabilities=[DELETE])
        opened = self._open(client, agent["id"], ["note-1", "note-2", "note-3"])
        decided = client.post(
            f"/api/v1/agents/approvals/{opened[0]['id']}/decision",
            headers=auth_headers(ALICE),
            json={"approve": False, "reason": "not this one"},
        )
        assert decided.status_code == 200, decided.text

        body = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?status=denied",
            headers=auth_headers(ALICE),
        ).json()

        assert [item["id"] for item in body["items"]] == [opened[0]["id"]]
        assert body["meta"]["total"] == 1

        pending = client.get(
            f"/api/v1/agents/{agent['id']}/approvals", headers=auth_headers(ALICE)
        ).json()
        assert pending["meta"]["total"] == 2
        assert opened[0]["id"] not in [item["id"] for item in pending["items"]]

    def test_the_window_cannot_be_disabled(self, client: TestClient) -> None:
        """``limit=0`` or an oversized limit must not reopen the unbounded read."""
        agent = register_agent(client, capabilities=[DELETE])

        zero = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=0", headers=auth_headers(ALICE)
        )
        huge = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=201", headers=auth_headers(ALICE)
        )

        assert zero.status_code == 422, zero.text
        assert huge.status_code == 422, huge.text

    def test_paging_does_not_bypass_ownership(self, client: TestClient) -> None:
        agent = register_agent(client, ALICE, capabilities=[DELETE])
        self._open(client, agent["id"], ["note-1", "note-2", "note-3"])

        response = client.get(
            f"/api/v1/agents/{agent['id']}/approvals?limit=1&offset=0&status=denied",
            headers=auth_headers(BOB),
        )

        assert response.status_code == 404, response.text


class TestCoSignableApprovalsHttp:
    """The co-signature inbox route must exist, be ordered, and stay bounded (NEX-130).

    Two things can only be checked at the HTTP layer:

    * **Route ordering.** ``/agents/approvals/co-signable`` is a literal path that
      must be matched before ``/agents/approvals/{approval_id}``. If registration
      order were wrong, Starlette would capture ``co-signable`` as an
      ``approval_id`` and 422 on the UUID parse — a silent, easy-to-reintroduce
      bug, so it is pinned here rather than trusted.
    * **The real tenant authority.** A tenant approver reaching another owner's
      half-signed request end-to-end, through the demo identity and the real
      authorization stack, not a use-case harness.
    """

    @staticmethod
    def _tenant_with(client: TestClient, *, approver_role: str) -> str:
        """An organization CAROL creates (and thus owns) where BOB has ``approver_role``.

        CAROL is the creator, so she is already the org owner — the agent owner and
        the approver therefore share this tenant, which is the precondition for a
        co-signature. Only BOB has to be added.
        """
        org = client.post(
            "/api/v1/organizations",
            headers=auth_headers(CAROL),
            json={"name": "Acme", "slug": "acme-cosign"},
        )
        assert org.status_code == 201, org.text
        org_id = org.json()["id"]

        added = client.post(
            f"/api/v1/organizations/{org_id}/members",
            headers=auth_headers(CAROL),
            json={"user_id": BOB, "role": approver_role},
        )
        assert added.status_code == 201, added.text
        return org_id

    @staticmethod
    def _half_signed(
        client: TestClient, session_factory: sessionmaker[Session], *, owner: str = CAROL
    ) -> str:
        """Open a request for ``owner``, make it two-person, and have ``owner`` sign once."""
        agent = register_agent(client, owner, capabilities=[DELETE])
        opened = client.post(
            f"/api/v1/agents/{agent['id']}/approvals",
            headers=auth_headers(owner),
            json={"capability": DELETE, "resource_ref": "note:all"},
        )
        assert opened.status_code == 201, opened.text
        approval_id = opened.json()["id"]

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            stored = uow.approvals.get(opened.json()["id"])
            assert stored is not None
            stored.required_approvals = 2
            uow.approvals.save(stored)
            uow.commit()

        signed = client.post(
            f"/api/v1/agents/approvals/{approval_id}/decision",
            headers=auth_headers(owner),
            json={"approve": True, "reason": "first"},
        )
        assert signed.status_code == 200, signed.text
        assert signed.json()["status"] == "pending"
        return approval_id

    def test_the_literal_path_is_not_captured_as_an_approval_id(self, client: TestClient) -> None:
        """A wrong route order would 422 here, not 200."""
        response = client.get("/api/v1/agents/approvals/co-signable", headers=auth_headers(BOB))
        assert response.status_code == 200, response.text

    def test_a_tenant_approver_sees_and_can_complete_a_half_signed_request(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        self._tenant_with(client, approver_role="org_admin")
        approval_id = self._half_signed(client, session_factory)

        inbox = client.get("/api/v1/agents/approvals/co-signable", headers=auth_headers(BOB))
        assert inbox.status_code == 200, inbox.text
        body = inbox.json()
        assert [item["id"] for item in body["items"]] == [approval_id]
        assert body["meta"]["total"] == 1

        completed = client.post(
            f"/api/v1/agents/approvals/{approval_id}/decision",
            headers=auth_headers(BOB),
            json={"approve": True, "reason": "second"},
        )
        assert completed.status_code == 200, completed.text
        assert completed.json()["status"] == "approved"

    def test_a_caller_without_authority_gets_an_empty_page_not_403(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """Discovery must not reveal work to someone who cannot act on it."""
        self._tenant_with(client, approver_role="org_member")
        self._half_signed(client, session_factory)

        response = client.get("/api/v1/agents/approvals/co-signable", headers=auth_headers(BOB))
        assert response.status_code == 200, response.text
        assert response.json()["items"] == []
        assert response.json()["meta"]["total"] == 0

    def test_the_window_cannot_be_disabled(self, client: TestClient) -> None:
        zero = client.get("/api/v1/agents/approvals/co-signable?limit=0", headers=auth_headers(BOB))
        huge = client.get(
            "/api/v1/agents/approvals/co-signable?limit=201", headers=auth_headers(BOB)
        )
        assert zero.status_code == 422, zero.text
        assert huge.status_code == 422, huge.text
