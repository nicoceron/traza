"""Serving-path enforcement of platform capability decisions; it fails closed.

Every shared public capability is wrapped before any route can reach it, so an
operator quarantine, withdrawal or meaning rejection takes effect on the next call
in every API process. Retained case evidence and issued reports are not gated.
"""

from dataclasses import replace

from starlette.concurrency import run_in_threadpool

from cpdi_contracts import ContractViolation, DependencyUnavailable, ReadContext, TraceId

_CODES = {
    "quarantined": "CAPABILITY_QUARANTINED",
    "withdrawn": "CAPABILITY_WITHDRAWN",
    "blocked_by_meaning_review": "CAPABILITY_MEANING_BLOCKED",
}


class CapabilityGate:
    def __init__(self, application_state):
        self._state = application_state

    def state(self, capability_id):
        try:
            with self._state.read(ReadContext(trace_id=TraceId("capability-gate"))) as session:
                return session.source_operations.serving_state(capability_id)
        except ContractViolation:
            # An unreadable decision store cannot be treated as permission to serve.
            raise DependencyUnavailable(
                "Capability state is unavailable.", code="CAPABILITY_STATE_UNAVAILABLE"
            ) from None

    def require(self, capability_id) -> None:
        serving = self.state(capability_id)
        if serving.state != "active":
            raise DependencyUnavailable(
                "This capability is temporarily out of service.",
                code=_CODES[serving.state],
                details={
                    "capability_id": capability_id,
                    "customer_message": serving.customer_message,
                },
            )

    async def require_async(self, capability_id) -> None:
        await run_in_threadpool(self.require, capability_id)


class GatedProfileGeometry:
    """The DANE profile reads, including recipe context derived from ``build_profile``.

    Only these three methods are exposed; an unknown geometry method is an error
    rather than an ungated path to the same retained provider.
    """

    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    def _read(self, method, *args):
        self._gate.require("dane_profiles")
        result = getattr(self._delegate, method)(*args)
        # A decision taken while the artifact was being read still closes serving.
        self._gate.require("dane_profiles")
        return result

    def build_profile(self, geography_id, as_of, context):
        return self._read("build_profile", geography_id, as_of, context)

    def profile_catalog(self, geography_id, as_of, meanings, context):
        return self._read("profile_catalog", geography_id, as_of, meanings, context)

    def profile_snapshot(self, selector, groups, meanings, context):
        return self._read("profile_snapshot", selector, groups, meanings, context)


class GatedOrganizationReads:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    async def close(self):
        close_fn = getattr(self._delegate, "close", None)
        if callable(close_fn):
            await close_fn()

    async def lookup(self, kind, value):
        await self._gate.require_async("organization_lookup")
        return await self._delegate.lookup(kind, value)

    async def screening(self, name):
        await self._gate.require_async("organization_screening")
        return await self._delegate.screening(name)

    async def screening_sources(self, name, source_ids):
        await self._gate.require_async("organization_screening")
        return await self._delegate.screening_sources(name, source_ids)

    async def procurement(self, candidate, year):
        # SECOP II contracts and provider registry share the buyer source decision.
        await self._gate.require_async("buyer_discovery")
        value = await self._delegate.procurement(candidate, year)
        await self._gate.require_async("buyer_discovery")
        return value


class GatedCompanyDirectory:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    def discover(self, query, limit):
        self._gate.require("company_directory")
        value = self._delegate.discover(query, limit)
        self._gate.require("company_directory")
        return value

    def lookup_candidate(self, candidate_id):
        self._gate.require("company_directory")
        value = self._delegate.lookup_candidate(candidate_id)
        self._gate.require("company_directory")
        return value


class GatedOpportunityReads:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    async def close(self):
        close_fn = getattr(self._delegate, "close", None)
        if callable(close_fn):
            await close_fn()

    async def read(self, scope):
        await self._gate.require_async("buyer_discovery")
        value = await self._delegate.read(scope)
        # A concurrent source incident may have closed serving during acquisition.
        await self._gate.require_async("buyer_discovery")
        return value

    def resolve(self, snapshot_id):
        self._gate.require("buyer_discovery")
        value = self._delegate.resolve(snapshot_id)
        self._gate.require("buyer_discovery")
        return value

    async def revalidate_contract(self, identity):
        await self._gate.require_async("buyer_discovery")
        value = await self._delegate.revalidate_contract(identity)
        await self._gate.require_async("buyer_discovery")
        return value

    def resolve_contract(self, proof_id):
        self._gate.require("buyer_discovery")
        value = self._delegate.resolve_contract(proof_id)
        self._gate.require("buyer_discovery")
        return value


class GatedDecisionReads:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    async def close(self):
        close_fn = getattr(self._delegate, "close", None)
        if callable(close_fn):
            await close_fn()

    def catalog(self):
        self._gate.require("decision_reads")
        return self._delegate.catalog()

    async def read(self, recipe_id, department, year):
        await self._gate.require_async("decision_reads")
        return await self._delegate.read(recipe_id, department, year)

    def retained_snapshot(self, selector):
        self._gate.require("decision_reads")
        value = self._delegate.retained_snapshot(selector)
        self._gate.require("decision_reads")
        return value

    def rollup_status(self):
        self._gate.require("decision_reads")
        fn = getattr(self._delegate, "rollup_status", None)
        return fn() if callable(fn) else {}

    def read_rollup(self, recipe_id, **kwargs):
        self._gate.require("decision_reads")
        return self._delegate.read_rollup(recipe_id, **kwargs)


class GatedSurveyReads:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    def search(self, query, family, offset, limit):
        self._gate.require("survey_reads")
        return self._delegate.search(query, family, offset, limit)

    def get(self, study_id, query, offset, limit):
        self._gate.require("survey_reads")
        return self._delegate.get(study_id, query, offset, limit)

    def indicators(self, study_id, offset, limit, query=""):
        self._gate.require("survey_reads")
        return self._delegate.indicators(study_id, offset, limit, query)

    def published_catalog(self, query):
        self._gate.require("survey_reads")
        value = self._delegate.published_catalog(query)
        self._gate.require("survey_reads")
        return value

    def published_snapshot(self, request):
        self._gate.require("survey_reads")
        value = self._delegate.published_snapshot(request)
        self._gate.require("survey_reads")
        return value

    def consumer_snapshot(self, request):
        self._gate.require("survey_reads")
        value = self._delegate.consumer_snapshot(request)
        self._gate.require("survey_reads")
        return value


class GatedSurveyBriefs:
    def __init__(self, delegate, gate):
        self._delegate, self._gate = delegate, gate

    def build(self, query, family, limit):
        self._gate.require("survey_reads")
        return self._delegate.build(query, family, limit)


def apply_capability_gates(services):
    """Return services whose shared public capabilities honour operator decisions."""

    if getattr(services, "capability_gate", None) is not None:
        return services
    from cpdi_api.geo_capability_gate import GatedCityGeo
    from cpdi_api.repeated_work_execution import RepeatedWorkService

    gate = CapabilityGate(services.application_state)

    def wrap(value, wrapper):
        return None if value is None else wrapper(value, gate)

    organization_reads = wrap(services.organization_reads, GatedOrganizationReads)
    repeated_work = services.repeated_work
    if isinstance(repeated_work, RepeatedWorkService):
        repeated_work = repeated_work.gated(
            organization_reads, gate, wrap(services.company_directory, GatedCompanyDirectory)
        )
    return replace(
        services,
        organization_reads=organization_reads,
        company_directory=wrap(services.company_directory, GatedCompanyDirectory),
        opportunity_reads=wrap(services.opportunity_reads, GatedOpportunityReads),
        decision_reads=wrap(services.decision_reads, GatedDecisionReads),
        survey_reads=wrap(services.survey_reads, GatedSurveyReads),
        survey_briefs=wrap(services.survey_briefs, GatedSurveyBriefs),
        city_geo=wrap(services.city_geo, GatedCityGeo),
        geometry=wrap(services.geometry, GatedProfileGeometry),
        repeated_work=repeated_work,
        capability_gate=gate,
    )
