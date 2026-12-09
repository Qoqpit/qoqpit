"""What a session is made of: its harness, its place and its model source. The source
and the model are chosen when the session is created, with the harness's defaults
(`session_defaults`), and used again when it is resumed; `kernel.modelSources.*` offers
the sources of a harness for a new session. The harness's own login gives a harness with a
model reader the models read on the session's computer and account (`harness_models`)."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from pydantic import Field

from qoqpit.kernel.api.table import INVALID_PARAMS, ApiModel, Namespace, RpcError
from qoqpit.kernel.harness_models import HarnessModels, ModelOffer
from qoqpit.kernel.harnesses import FILES, HARNESSES, Harness, SourceLaunch
from qoqpit.kernel.kinds import Contributions
from qoqpit.kernel.model_sources import MODEL_SOURCES, OWN_LOGIN, ModelSource, SourceCheck
from qoqpit.kernel.native_archives import NativeArchives
from qoqpit.kernel.place_lifecycle import OFFLINE, ManagedPlace, machine_state
from qoqpit.kernel.places import PLACES, Place, PlaceState, SecretPlace
from qoqpit.kernel.prices import PriceSource, Table
from qoqpit.kernel.session_defaults import SessionDefaults, Starting
from qoqpit.kernel.session_logins import CarryLogin, select_login
from qoqpit.kernel.session_records import NewSession, SessionRecord, refused
from qoqpit.kernel.settings import Setting, Settings

SOURCE = Setting(
    name="sessions.source",
    value_type=str,
    default=OWN_LOGIN,
    label="Model source",
    description="Where a new session's model comes from for a harness without defaults "
    "of its own; one whose harness this source does not serve uses the harness's own login.",
    order=20,
    listed=False,
)
MODEL = Setting(
    name="sessions.model",
    value_type=str,
    default="",
    label="Model",
    description="The model a new session of a harness without defaults of its own asks "
    "for when its source gives it; empty for the harness's own default.",
    order=21,
    listed=False,
)
CARRY_CREDENTIALS = Setting(
    name="carryCredentials",
    value_type=bool,
    default=True,
    label="Carry credentials to other computers",
    description="Allow remote sessions to use this computer's model keys or supported "
    "harness logins over a private connection.",
    order=22,
    section="Other",
)


def launch_folder(session: str) -> str:
    """The launch name of the folder a session's source files are written to."""
    return f"{session}-source"


def scrub(text: str, needs: SourceLaunch | None) -> str:
    """`text` without the values of the source's secrets."""
    for value in () if needs is None else needs.secrets.values():
        if value:
            text = text.replace(value, "***")
    return text


@dataclass(frozen=True)
class Choice:
    source: ModelSource
    model: str | None
    resolved: str | None = None
    """The model the replies name for `model`, when it differs."""
    efforts: Sequence[str] = ()
    """The efforts `model` takes, where the source says."""
    starting: Starting = field(default_factory=Starting)


@dataclass
class SessionSources:
    """What a session is made of, found among the contributions: its harness, its place
    and its model source."""

    contributions: Contributions
    settings: Settings
    place_states: dict[str, tuple[PlaceState, datetime]] = field(default_factory=dict)
    models: HarnessModels = field(default_factory=HarnessModels)

    changing: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.histories = NativeArchives(self.settings.data, self.contributions)
        self.default_source = self.settings.declare("kernel", SOURCE)
        self.default_model = self.settings.declare("kernel", MODEL)
        self.carry_credentials = self.settings.declare("kernel", CARRY_CREDENTIALS)
        self.defaults = SessionDefaults(self.settings, self.default_source, self.default_model)

    async def login_for(
        self, record: SessionRecord, harness: Harness, place: Place
    ) -> CarryLogin | None:
        if record.run_in_proot or record.source != OWN_LOGIN or not harness.capabilities.terminal:
            return None
        return await select_login(
            harness, place, record.folder, enabled=self.settings.value(self.carry_credentials)
        )

    def place(self, id: str) -> Place:
        contribution = self.contributions.of(PLACES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown place", {"place": id})
        return contribution.implementation

    def require_place_running(self, id: str) -> None:
        if id in self.changing:
            raise refused("a lifecycle operation is in progress", place=id)
        machine = machine_state(self.contributions, id)
        if machine is not None and machine.phase != "running":
            raise refused(f"the machine is {machine.phase}", place=id)

    def offline(self, place: Place) -> bool:
        return isinstance(place, ManagedPlace) and place.machine.phase in OFFLINE

    def available(self, record: SessionRecord) -> tuple[Harness, Place] | str:
        """The session's harness and place, or why one of them is not available."""
        harness = self.contributions.of(HARNESSES).get(record.harness)
        place = self.contributions.of(PLACES).get(record.place)
        if harness is None:
            return f"the harness {record.harness} is not available"
        if place is None:
            return f"the place {record.place} is not available"
        return harness.implementation, place.implementation

    def harness(self, id: str) -> Harness:
        contribution = self.contributions.of(HARNESSES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown harness", {"harness": id})
        return contribution.implementation

    def source(self, id: str) -> ModelSource:
        contribution = self.contributions.of(MODEL_SOURCES).get(id)
        if contribution is None:
            raise RpcError(INVALID_PARAMS, "Unknown model source", {"source": id})
        return contribution.implementation

    def prices(self, source: str, harness: str) -> PriceSource | None:
        """The prices a model source gives for a harness's models, when it is available."""
        contribution = self.contributions.of(MODEL_SOURCES).get(source)
        if contribution is None or not contribution.implementation.serves(harness):
            return None
        return Table(contribution.implementation.prices(harness), f"model source {source}")

    async def for_creation(
        self, params: NewSession, kind_harness: str | None
    ) -> tuple[Harness, Place, Choice]:
        harness_id = params.harness or kind_harness
        if harness_id is None:
            raise RpcError(INVALID_PARAMS, "No harness: name one, or a kind that names one")
        harness, place = self.harness(harness_id), self.place(params.place)
        self.require_place_running(place.id)
        defaults = self.defaults.of(harness.id)
        model = defaults.model if params.use_defaults else None
        choice = await self.choose(
            harness,
            place.id,
            (params.source, params.model),
            proot=params.run_in_proot,
            default=(defaults.source, model),
        )
        starting = self.defaults.starting(params, harness, choice.efforts)
        return harness, place, replace(choice, starting=starting)

    async def offered(
        self, source: ModelSource, harness: Harness, place: str, *, proot: bool, fresh: bool
    ) -> ModelOffer:
        """The models the source gives a new session of the harness in the place."""
        if source.id == OWN_LOGIN and harness.capabilities.model_reader is not None:
            return await self.models.offer(harness, self.place(place), proot=proot, fresh=fresh)
        return ModelOffer(tuple(await source.models(harness)))

    async def choose(
        self,
        harness: Harness,
        place: str,
        named: tuple[str | None, str | None],
        *,
        proot: bool = False,
        default: tuple[str | None, str | None] = (None, None),
    ) -> Choice:
        """The source and model of a new session, as `named` or else the `default` source
        and model; refused when the source cannot be used now."""
        source, model = named
        if source is None:
            chosen = self.default(harness, default[0])
        else:
            chosen = self.source(source)
            if not chosen.serves(harness.id):
                data = {"source": source, "harness": harness.id}
                raise RpcError(INVALID_PARAMS, "The model source does not serve the harness", data)
        await self.usable(chosen, harness.id, place)
        offer = await self.offered(chosen, harness, place, proot=proot, fresh=False)
        offered = {offered.id: offered for offered in offer.models}
        if model is None:
            model = default[1]
            if model not in offered:
                return Choice(chosen, None)
        elif model not in offered:
            data = {"model": model, "source": chosen.id}
            if offer.reason is not None:
                data["reason"] = offer.reason
            raise RpcError(INVALID_PARAMS, "The model source gives no such model", data)
        return Choice(chosen, model, offered[model].resolved, tuple(offered[model].efforts))

    def default(self, harness: Harness, id: str | None = None) -> ModelSource:
        """The source named, else the setting's, or the harness's own login where that
        source does not serve the harness."""
        id = id or self.settings.value(self.default_source)
        contribution = self.contributions.of(MODEL_SOURCES).get(id)
        if contribution is None:
            raise refused(f"the default model source {id} is not available")
        if not contribution.implementation.serves(harness.id):
            return self.source(OWN_LOGIN)
        return contribution.implementation

    async def resumed(self, record: SessionRecord) -> Choice:
        """The source and model a session was created with; `ValueError` with the reason
        when the source cannot be used now."""
        contribution = self.contributions.of(MODEL_SOURCES).get(record.source)
        if contribution is None or not contribution.implementation.serves(record.harness):
            raise ValueError(f"the model source {record.source} is not available")
        source = contribution.implementation
        check = await self.check(source, record.harness, record.place)
        if not check.usable:
            raise ValueError(f"{source.name} cannot be used: {check.reason}")
        return Choice(source, record.model)

    async def usable(self, source: ModelSource, harness: str, place: str) -> None:
        check = await self.check(source, harness, place)
        if not check.usable:
            raise refused(f"{source.name} cannot be used: {check.reason}", source=source.id)

    async def check(self, source: ModelSource, harness: str, place: str) -> SourceCheck:
        check = await source.check(harness, place)
        if not check.usable or not check.private_environment:
            return check
        contribution = self.contributions.of(PLACES).get(place)
        reason = self.secret_refusal(contribution.implementation if contribution else None)
        return SourceCheck(reason is None, reason, private_environment=True)

    def secret_refusal(self, place: Place | None) -> str | None:
        scope = place.credential_scope if isinstance(place, SecretPlace) else None
        if scope == "local":
            return None
        if scope != "remote":
            return "the place cannot pass secrets only to the harness process"
        if not self.settings.value(self.carry_credentials):
            return f"the {self.carry_credentials.label} setting is off"
        return None

    def allow_secrets(self, place: Place) -> None:
        if (reason := self.secret_refusal(place)) is not None:
            raise ValueError(reason)

    async def needs(
        self, choice: Choice, harness: str, place: Place, session: str
    ) -> SourceLaunch | None:
        """What the source adds to the session's launch, its files written in the place."""
        needs = await choice.source.launch(harness, choice.model)
        if needs is not None and needs.secrets:
            self.allow_secrets(place)
        if needs is None or not needs.files:
            return needs
        folder = await place.prepare(launch_folder(session), needs.files)

        def placed(text: str) -> str:
            return text.replace(FILES, folder)

        return SourceLaunch(
            {name: placed(value) for name, value in needs.environment.items()},
            {name: placed(value) for name, value in needs.secrets.items()},
            [placed(option) for option in needs.options],
            needs.files,
        )


class SourcesQuery(ApiModel):
    harness: str
    place: str
    run_in_proot: bool = False
    """For a session in PRoot, whose own login's models are its isolated account's."""
    fresh: bool = False
    """Read the models of the harness's own login again rather than take those kept."""


class SourceModel(ApiModel):
    id: str
    name: str
    efforts: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)
    """The reasoning efforts it takes, lowest first; absent where the harness gives none."""


class SourceInfo(ApiModel):
    id: str
    name: str
    plugin: str
    usable: bool
    reason: str | None
    """Why it cannot be chosen now."""
    models: list[SourceModel]
    models_reason: str | None = Field(default=None, exclude_if=lambda value: value is None)
    """Why its models could not be read; only its default model can be chosen."""


class SourceList(ApiModel):
    sources: list[SourceInfo]
    default: str
    """The source a new session of the harness uses when none is chosen."""


def declare(kernel: Namespace, sources: SessionSources) -> None:
    @kernel.method("modelSources.list")
    async def list_sources(params: SourcesQuery) -> SourceList:
        """The model sources that serve a harness, for a new session of it in a place.

        A source that cannot be used now is listed with the reason, and a session cannot
        be created with it. The harness's own login lists the models the harness itself
        offers on that computer and account, for a harness that reads them there: kept,
        and read again when `fresh` or old, which the answer waits for; when they cannot
        be read, `modelsReason` says why.
        """
        harness = sources.harness(params.harness)
        listed = []
        for id, contribution in sorted(sources.contributions.of(MODEL_SOURCES).items()):
            source = contribution.implementation
            if not source.serves(harness.id):
                continue
            check = await sources.check(source, harness.id, params.place)
            offer = await sources.offered(
                source, harness, params.place, proot=params.run_in_proot, fresh=params.fresh
            )
            listed.append(
                SourceInfo(
                    id=id,
                    name=source.name,
                    plugin=contribution.plugin,
                    usable=check.usable,
                    reason=check.reason,
                    models=[
                        SourceModel(id=m.id, name=m.name, efforts=list(m.efforts))
                        for m in offer.models
                    ],
                    models_reason=offer.reason,
                )
            )
        named = sources.defaults.of(harness.id).source
        try:
            default = sources.default(harness, named).id
        except RpcError:
            default = named or sources.settings.value(sources.default_source)
        return SourceList(sources=listed, default=default)
