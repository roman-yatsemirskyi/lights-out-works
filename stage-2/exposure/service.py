"""The request pipeline and the endpoints of the service.

``Service.handle`` is the one place where the specification's order of checks lives:
route, token, permission, ids in the path, body (with the Idempotency-Key header),
repeated key, stale day, then the state the request needs, then the change itself.

The service is deterministic: it never reads a clock, and it is not thread-safe on its
own; the HTTP adapter calls ``handle`` under one lock.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import unquote

from . import dashboard, exposures, planner, schema, store
from .errors import ApiError, conflict, forbidden, not_found, unauthenticated
from .state import (Advisory, Deployment, FEED, OPS, Running, SCANNER, State, StoredResponse,
                    TEAM_PREFIX, team_caller)

TEAM = "team"
_AUTH_RE = re.compile(r"([!-~]+)[ \t]+(.*?)[ \t]*", re.DOTALL)


@dataclass(frozen=True)
class Request:
    """One HTTP request as the pipeline sees it."""
    method: str
    path: str                              # the target without its query string
    authorization: tuple[str, ...]         # every Authorization header value
    idempotency_key: tuple[str, ...]       # every Idempotency-Key header value
    body: bytes
    query: str = ""                        # the raw query string, without the "?"


NOT_STORED = ""
JOURNAL = "journal"       # the request changed the state: append it to the journal
SNAPSHOT = "snapshot"     # the request replaced the state: write it as a new snapshot


@dataclass(frozen=True)
class Response:
    """An answer: the status, the JSON object to send (None: no body), and how the change
    that came with it must be made durable before the answer leaves (``persist``).  The
    dashboard answers with a ``page`` (HTML text) and its ``headers`` instead of a JSON body."""
    status: int
    body: Optional[dict]
    persist: str = NOT_STORED
    # What the journal keeps besides the request, so that replay need not compute it again:
    # the plan of an accepted POST /plans (ADR-6).
    result: Optional[dict] = None
    page: Optional[str] = None
    headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Endpoint:
    method: str
    pattern: tuple[Optional[str], ...]     # literal segments; None stands for one id
    callers: Optional[frozenset[str]]      # allowed caller kinds; None: no token needed
    resolve: Callable[[str, tuple[str, ...]], Any]
    apply: Callable[[str, Any, Any], Response]
    validate: Optional[Callable[[Any], Any]] = None          # JSON body -> command
    validate_query: Optional[Callable[[str], Any]] = None    # query string -> command
    validate_form: Optional[Callable[[bytes], Any]] = None   # urlencoded form body -> command
    keyed: bool = False


def _split_path(path: str) -> list[str]:
    """The percent-decoded segments of a path (each decoded once, after splitting)."""
    return [unquote(segment, errors="replace") for segment in path[1:].split("/")]


def _kind(caller: str) -> str:
    return TEAM if caller.startswith(TEAM_PREFIX) else caller


class Service:
    """The whole service: state plus the pipeline."""

    def __init__(self) -> None:
        self.state = State()
        self._routes = self._build_routes()
        # The summary reads every open exposure; it is kept until the next change of state
        # (ADR-10).  Only requests that persist something change the state.
        self._summary_cache: Optional[dict] = None
        self._installed_plan: Optional[dict] = None     # set only while ``replay`` runs

    def replay(self, req: Request, result: Optional[dict]) -> Response:
        """Apply a journalled request again at start.

        ``result`` is what the journal kept with it: the plan an accepted ``POST /plans``
        answered.  That plan is installed as it was answered, not computed again, so the
        restart takes no longer than the requests that were cheap the first time, and a
        replay yields the answer that was sent whatever the planner has become since.
        """
        self._installed_plan = result
        try:
            return self.handle(req)
        finally:
            self._installed_plan = None

    # ------------------------------------------------------------ pipeline ----
    def handle(self, req: Request) -> Response:
        """Answer one request; every refusal is a Response with the error shape."""
        try:
            response = self._handle(req)
        except ApiError as err:
            return Response(err.status, err.body())
        except Exception:                      # a defect half-way through a change: forget the cache
            self._summary_cache = None
            raise
        if response.persist:
            self._summary_cache = None
        return response

    def _handle(self, req: Request) -> Response:
        segments = _split_path(req.path) if req.path.startswith("/") else None
        match = self._route(req.method, segments) if segments is not None else None
        if match is None:
            raise not_found("no such endpoint")
        endpoint, ids = match
        caller = self._authorise(endpoint, req)
        entity = endpoint.resolve(caller, ids)
        parsed = cmd = key = None
        if endpoint.validate is not None:
            parsed = schema.parse_json(req.body)
            cmd = endpoint.validate(parsed)
        elif endpoint.validate_query is not None:
            cmd = endpoint.validate_query(req.query)
        elif endpoint.validate_form is not None:
            cmd = endpoint.validate_form(req.body)
        if endpoint.keyed:
            key = schema.validate_idempotency_key(req.idempotency_key)
            request_id = "%s /%s" % (req.method, "/".join(segments))
            repeated = self._repeat(caller, key, request_id, parsed)
            if repeated is not None:
                return repeated
        if not endpoint.keyed:
            return endpoint.apply(caller, entity, cmd)
        state = self.state
        try:
            if cmd.day < state.highest_day:
                raise conflict("stale_time", "day is lower than the highest accepted day")
            response = endpoint.apply(caller, entity, cmd)
        except ApiError as err:
            response = Response(err.status, err.body())
        state.stored[(caller, key)] = StoredResponse(
            request_id, schema.canonical(parsed), response.status, response.body)
        if response.status in (200, 201):
            state.raise_day(cmd.day)
        return Response(response.status, response.body, JOURNAL, response.result)

    def _route(self, method: str, segments: list[str]) -> Optional[tuple[Endpoint, tuple[str, ...]]]:
        for endpoint in self._routes:
            if endpoint.method != method or len(endpoint.pattern) != len(segments):
                continue
            if all(p is None or p == s for p, s in zip(endpoint.pattern, segments)):
                return endpoint, tuple(s for p, s in zip(endpoint.pattern, segments) if p is None)
        return None

    def _authorise(self, endpoint: Endpoint, req: Request) -> str:
        """The caller id of the request; 401 without a known token, 403 if it may not call."""
        if endpoint.callers is None:
            return ""
        if len(req.authorization) != 1:
            raise unauthenticated()
        match = _AUTH_RE.fullmatch(req.authorization[0])
        if match is None or match.group(1).lower() != "bearer":
            raise unauthenticated()
        caller = self.state.token_owner.get(match.group(2))
        if caller is None:
            raise unauthenticated()
        if _kind(caller) not in endpoint.callers:
            raise forbidden()
        return caller

    def _repeat(self, caller: str, key: str, request_id: str, parsed: Any) -> Optional[Response]:
        """The stored answer of a repeated request; 409 for the same key on another request."""
        stored = self.state.stored.get((caller, key))
        if stored is None:
            return None
        if stored.request_id != request_id or stored.body != schema.canonical(parsed):
            raise conflict("idempotency_key_reuse", "this Idempotency-Key was used for another request")
        return Response(stored.status, stored.payload)

    # ----------------------------------------------------------- resolvers ----
    @staticmethod
    def _no_path_ids(_caller: str, _ids: tuple[str, ...]) -> None:
        return None

    def _resolve_advisory(self, _caller: str, ids: tuple[str, ...]) -> Advisory:
        advisory = self.state.advisories.get(ids[0])
        if advisory is None:
            raise not_found("no such advisory")
        return advisory

    def _resolve_deployment(self, caller: str, ids: tuple[str, ...]) -> Deployment:
        deployment = self.state.deployments.get(ids[0])
        if deployment is None or (
                _kind(caller) == TEAM and team_caller(deployment.team_id) != caller):
            raise not_found("no such deployment")
        return deployment

    # ----------------------------------------------------------- endpoints ----
    def _build_routes(self) -> list[Endpoint]:
        none = self._no_path_ids
        return [
            Endpoint("GET", ("health",), None, none, self._health),
            Endpoint("POST", ("_test", "reset"), None, none, self._reset, validate=schema.reset_body),
            Endpoint("GET", ("_test", "export"), None, none, self._export),
            Endpoint("POST", ("_test", "import"), None, none, self._import,
                     validate=store.parse_document),
            Endpoint("POST", ("tokens",), frozenset({OPS}), none, self._give_token,
                     validate=schema.token_body, keyed=True),
            Endpoint("POST", ("releases",), frozenset({FEED}), none, self._release,
                     validate=schema.release_body, keyed=True),
            Endpoint("POST", ("yanks",), frozenset({FEED}), none, self._yank,
                     validate=schema.yank_body, keyed=True),
            Endpoint("POST", ("freezes",), frozenset({TEAM, OPS}), none, self._freeze,
                     validate=schema.freeze_body, keyed=True),
            Endpoint("POST", ("advisories",), frozenset({FEED}), none, self._publish_advisory,
                     validate=schema.advisory_body, keyed=True),
            Endpoint("POST", ("advisories", None, "exploited"), frozenset({FEED}),
                     self._resolve_advisory, self._flag_exploited,
                     validate=schema.exploited_body, keyed=True),
            Endpoint("GET", ("advisories", None), frozenset({OPS}), self._resolve_advisory,
                     self._read_advisory),
            Endpoint("GET", ("deployments", None), frozenset({TEAM, OPS}), self._resolve_deployment,
                     self._read_deployment),
            Endpoint("POST", ("deployments", None, "scans"), frozenset({SCANNER}),
                     self._resolve_deployment, self._scan, validate=schema.scan_body, keyed=True),
            Endpoint("POST", ("deployments", None, "changes"), frozenset({OPS}),
                     self._resolve_deployment, self._change, validate=schema.change_body, keyed=True),
            Endpoint("POST", ("plans",), frozenset({OPS}), none, self._plan,
                     validate=schema.plan_body, keyed=True),
            Endpoint("GET", ("exposures",), frozenset({TEAM, OPS}), none, self._list_exposures,
                     validate_query=schema.exposure_query),
            Endpoint("GET", ("summary",), frozenset({OPS}), none, self._summary),
            Endpoint("GET", ("dashboard",), None, none, self._dashboard_page),
            Endpoint("POST", ("dashboard",), None, none, self._dashboard,
                     validate_form=schema.dashboard_form),
        ]

    @staticmethod
    def _health(_caller: str, _entity: Any, _cmd: Any) -> Response:
        return Response(200, {"status": "ok"})

    def _reset(self, _caller: str, _entity: Any, cmd: schema.ResetCmd) -> Response:
        self.state = State.from_reset(cmd)
        return Response(204, None, SNAPSHOT)

    def _export(self, _caller: str, _entity: Any, _cmd: Any) -> Response:
        return Response(200, store.document(self.state))

    def _import(self, _caller: str, _entity: Any, state: State) -> Response:
        self.state = state
        return Response(204, None, SNAPSHOT)

    def _give_token(self, _caller: str, _entity: Any, cmd: schema.TokenCmd) -> Response:
        state = self.state
        if cmd.team_id is not None and cmd.team_id not in state.teams:
            raise not_found("no such team")
        if cmd.token in state.tokens_ever:
            raise conflict("token_taken", "that token is held or was held by a caller")
        if cmd.team_id is not None:
            state.set_token(team_caller(cmd.team_id), cmd.token)
            return Response(200, {"token": {"team_id": cmd.team_id, "day": cmd.day}})
        state.set_token(cmd.role, cmd.token)
        return Response(200, {"token": {"role": cmd.role, "day": cmd.day}})

    def _release(self, _caller: str, _entity: Any, cmd: schema.ReleaseCmd) -> Response:
        if not self.state.add_release((cmd.ecosystem, cmd.package), cmd.version, cmd.version_key, cmd.day):
            raise conflict("already_released", "that package and version are already released")
        return Response(201, {"release": {"ecosystem": cmd.ecosystem, "package": cmd.package,
                                          "version": cmd.version, "day": cmd.day}})

    def _yank(self, _caller: str, _entity: Any, cmd: schema.YankCmd) -> Response:
        package = (cmd.ecosystem, cmd.package)
        release = self.state.releases.get(package, {}).get(cmd.version_key)
        if release is None:
            raise conflict("unknown_release", "that package and version have not been released")
        if release.yanked_day is not None:
            raise conflict("already_yanked", "that release is already yanked")
        release.yanked_day = cmd.day
        return Response(200, {"yank": {"ecosystem": cmd.ecosystem, "package": cmd.package,
                                       "version": release.text, "day": cmd.day}})

    def _freeze(self, caller: str, _entity: Any, cmd: schema.FreezeCmd) -> Response:
        deployment = self.state.deployments.get(cmd.deployment_id)
        if deployment is None or (
                _kind(caller) == TEAM and team_caller(deployment.team_id) != caller):
            raise not_found("no such deployment")
        self.state.freezes.setdefault(cmd.deployment_id, []).append((cmd.start, cmd.until, cmd.day))
        return Response(201, {"freeze": {"deployment_id": cmd.deployment_id, "from": cmd.start,
                                         "until": cmd.until, "day": cmd.day}})

    def _publish_advisory(self, _caller: str, _entity: Any, cmd: schema.AdvisoryCmd) -> Response:
        advisories = self.state.advisories
        if cmd.advisory_id in advisories:
            raise conflict("already_exists", "an advisory with that id exists")
        advisory = Advisory.from_command(cmd)
        self.state.add_advisory(advisory)
        exposures.open_for_advisory(self.state, advisory)
        return Response(201, {"advisory": advisory.record()})

    @staticmethod
    def _flag_exploited(_caller: str, advisory: Advisory, cmd: schema.ExploitedCmd) -> Response:
        if advisory.exploited_day is not None:
            raise conflict("already_exploited", "that advisory is already flagged exploited")
        advisory.exploited_day = cmd.day
        return Response(200, {"advisory": advisory.record()})

    @staticmethod
    def _read_advisory(_caller: str, advisory: Advisory, _cmd: Any) -> Response:
        return Response(200, {"advisory": advisory.record()})

    @staticmethod
    def _read_deployment(_caller: str, deployment: Deployment, _cmd: Any) -> Response:
        return Response(200, {"deployment": deployment.record()})

    def _scan(self, _caller: str, deployment: Deployment, cmd: schema.ScanCmd) -> Response:
        state = self.state
        if any(not state.is_released(package, key) for package, _text, key in cmd.packages):
            raise conflict("unknown_release", "a listed package and version have not been released")
        running = {package: Running(text, key) for package, text, key in cmd.packages}
        state.set_running(deployment, running, cmd.day)
        exposures.sync_deployment(state, deployment, cmd.day)
        return Response(200, {"deployment": deployment.record()})

    @staticmethod
    def _change(_caller: str, deployment: Deployment, cmd: schema.ChangeCmd) -> Response:
        if cmd.criticality is not None:
            deployment.criticality = cmd.criticality
        if cmd.windows is not None:
            deployment.windows = list(cmd.windows)
        return Response(200, {"deployment": deployment.record()})

    def _plan(self, _caller: str, _entity: Any, cmd: schema.PlanCmd) -> Response:
        if cmd.day in self.state.plans:
            raise conflict("already_planned", "a plan for that day exists")
        plan = self._installed_plan
        if plan is None or plan.get("day") != cmd.day or plan.get("slots") != cmd.slots:
            plan = {"day": cmd.day, "slots": cmd.slots,
                    "upgrades": planner.ACTIVE(self.state, cmd.day, cmd.slots)}
        self.state.plans[cmd.day] = plan
        return Response(201, {"plan": plan}, NOT_STORED, plan)

    def _list_exposures(self, caller: str, _entity: Any, query: schema.ExposureQuery) -> Response:
        state = self.state
        team = caller[len(TEAM_PREFIX):] if _kind(caller) == TEAM else None
        if query.deployment_id is not None:
            deployment = state.deployments.get(query.deployment_id)
            if deployment is None or (team is not None and deployment.team_id != team):
                raise not_found("no such deployment")
            deployment_ids = [query.deployment_id]
        else:
            deployment_ids = [d for d in state.sorted_deployment_ids
                              if team is None or state.deployments[d].team_id == team]
        page, has_more = exposures.listing(state, deployment_ids, query.limit, query.after, query.ecosystem)
        return Response(200, {"exposures": page, "has_more": has_more})

    def _summary(self, _caller: str, _entity: Any, _cmd: Any) -> Response:
        return Response(200, self._summary_now())

    def _summary_now(self) -> dict:
        """The summary of the fleet, kept until the next change of state (ADR-10)."""
        if self._summary_cache is None:
            self._summary_cache = exposures.summary(self.state)
        return self._summary_cache

    @staticmethod
    def _html(page: str) -> Response:
        return Response(200, None, page=page, headers=dashboard.HEADERS)

    def _dashboard_page(self, _caller: str, _entity: Any, _cmd: Any) -> Response:
        """GET /dashboard: the closed page, for anyone (ADR-17)."""
        return self._html(dashboard.closed_page())

    def _dashboard(self, _caller: str, _entity: Any, cmd: schema.DashboardCmd) -> Response:
        """POST /dashboard: the page the form asks for.  The fleet is read only when the token
        read for this request is the ops token."""
        state = self.state
        ops = state.caller_token.get(OPS)
        outcome = dashboard.decide(cmd, lambda token: ops is not None and token == ops)
        fleet = None
        if outcome.show == dashboard.FLEET:
            rows, more = exposures.listing(state, state.sorted_deployment_ids, dashboard.MAX_ROWS, None,
                                           cmd.ecosystem or None)
            fleet = (self._summary_now(), rows, more)
        return self._html(dashboard.render(cmd.token, cmd.ecosystem, outcome, fleet))
