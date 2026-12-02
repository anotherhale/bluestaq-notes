"""``/api/v1/decisioning`` — run a synthetic judgment and see what came back.

This is the demonstration surface for the judgment path. It exists so a reviewer
can watch a real provider answer real questions *and* see, in the same response,
exactly what state was disclosed to it.

Three properties are deliberate:

* **Every scenario is synthetic.** The facts live in
  :mod:`notes_service.application.use_cases.decisioning_demo`; no note, user or
  organisation record is read. Running a scenario cannot disclose tenant data.
* **Nothing here can grant authority.** The response carries an opinion, the
  confidence behind it, and the application's own reason for accepting or
  withholding it. There is no endpoint here that decides anything, and the
  approval workflow remains the only path to a decision.
* **It is authenticated and rate limited** like every other route, because a
  scenario spends vendor tokens when a real provider is configured.
"""

from __future__ import annotations

from fastapi import APIRouter

from notes_service.application.errors import ResourceNotFound
from notes_service.application.use_cases.decisioning_demo import DemoScenario
from notes_service.presentation.dependencies import ContainerDep, PrincipalDep, RateLimitDep
from notes_service.presentation.schemas import (
    DecisioningScenarioResponse,
    DecisioningStatusResponse,
)

router = APIRouter(prefix="/decisioning", tags=["decisioning"])


@router.get(
    "/status",
    response_model=DecisioningStatusResponse,
    summary="Which decision provider this process would ask, and with what threshold",
    dependencies=[RateLimitDep],
)
def get_decisioning_status(
    principal: PrincipalDep, container: ContainerDep
) -> DecisioningStatusResponse:
    """Report the configured provider without asking it anything.

    Public configuration only: the provider identifier, the model id, and the
    threshold. No credential, no endpoint, no key fingerprint — none of which a
    client needs and all of which would be a disclosure.
    """
    use_case = container.run_decisioning_scenario()
    return DecisioningStatusResponse(
        enabled=use_case.enabled,
        provider_name=use_case.provider_name,
        model=use_case.model,
        min_confidence=container.settings.decisioning_min_confidence,
        scenarios=[scenario.value for scenario in DemoScenario],
    )


@router.post(
    "/scenarios/{scenario}",
    response_model=DecisioningScenarioResponse,
    summary="Run a synthetic judgment scenario and return the advisory result",
    dependencies=[RateLimitDep],
)
def run_decisioning_scenario(
    scenario: str, principal: PrincipalDep, container: ContainerDep
) -> DecisioningScenarioResponse:
    """Ask the configured provider the scenario's questions.

    An unknown scenario is ``404``, not ``400``: the set is closed, and a caller
    has no business enumerating it by error code.
    """
    try:
        selected = DemoScenario(scenario)
    except ValueError:
        raise ResourceNotFound("unknown decisioning scenario") from None
    result = container.run_decisioning_scenario().run(principal, scenario=selected)
    return DecisioningScenarioResponse.from_domain(result)
