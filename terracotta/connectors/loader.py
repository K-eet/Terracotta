from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from os import environ
from pathlib import Path

import httpx

from terracotta.connectors.base import (
    ConfigurationError,
    MailboxAccount,
    MailboxConnector,
    SkippedMessage,
)
from terracotta.connectors.gmail import (
    GMAIL_READONLY_SCOPES,
    GmailMailboxConnector,
)
from terracotta.connectors.graph import (
    GRAPH_READONLY_SCOPES,
    GraphMailboxConnector,
)
from terracotta.connectors.http import (
    AccessToken,
    OAuthTokenProvider,
    ReadOnlyHttpClient,
    StaticTokenProvider,
    TokenProvider,
)
from terracotta.dataset import (
    CRMExport,
    Dataset,
    Lender,
    Mailbox,
    MailboxExport,
    SignalExport,
    Team,
    TeamMember,
    load_dataset,
    read_export,
)

GMAIL_TOKEN_URL = "https://oauth2.googleapis.com/token"
_PUBLIC_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "icloud.com",
        "yahoo.com",
        "proton.me",
        "protonmail.com",
    }
)


def _graph_token_url(tenant_id: str) -> str:
    return f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"


def _parse_since(raw: str | None) -> datetime | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        if len(cleaned) == 10:
            day = date.fromisoformat(cleaned)
            return datetime(day.year, day.month, day.day, tzinfo=UTC)
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        raise ConfigurationError(
            "TERRACOTTA_SYNC_SINCE must be an ISO-8601 date or datetime"
        ) from None
    return (
        parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    )


def _build_token_provider(
    *,
    prefix: str,
    token_url: str,
    scopes: tuple[str, ...],
    env: Mapping[str, str],
    client: httpx.Client | None,
    require_client_secret: bool = False,
) -> TokenProvider:
    access_token = (env.get(f"{prefix}_ACCESS_TOKEN") or "").strip()
    refresh_token = (env.get(f"{prefix}_REFRESH_TOKEN") or "").strip()
    client_id = (env.get(f"{prefix}_CLIENT_ID") or "").strip()
    client_secret = (env.get(f"{prefix}_CLIENT_SECRET") or "").strip() or None

    if refresh_token or client_id:
        if not refresh_token or not client_id:
            raise ConfigurationError(
                f"Both {prefix}_CLIENT_ID and {prefix}_REFRESH_TOKEN are required "
                "for OAuth token refresh"
            )
        if require_client_secret and not client_secret:
            raise ConfigurationError(
                f"{prefix}_CLIENT_SECRET is required for OAuth token refresh"
            )
        return OAuthTokenProvider(
            token_url=token_url,
            client_id=client_id,
            refresh_token=refresh_token,
            client_secret=client_secret,
            scopes=scopes,
            initial_token=AccessToken(access_token) if access_token else None,
            client=client,
        )

    if access_token:
        return StaticTokenProvider(access_token)

    refresh_fields = [f"{prefix}_CLIENT_ID", f"{prefix}_REFRESH_TOKEN"]
    if require_client_secret:
        refresh_fields.append(f"{prefix}_CLIENT_SECRET")
    raise ConfigurationError(
        f"Set {prefix}_ACCESS_TOKEN or ({' and '.join(refresh_fields)})"
    )


def _account_from_env(env: Mapping[str, str]) -> MailboxAccount:
    email = (env.get("TERRACOTTA_OWNER_EMAIL") or "").strip()
    local, sep, domain = email.rpartition("@")
    if not sep or not local or not domain:
        raise ConfigurationError(
            "TERRACOTTA_OWNER_EMAIL must be set to a valid email address for live sync"
        )
    user_id = (env.get("TERRACOTTA_OWNER_ID") or "live_owner").strip() or "live_owner"
    display_name = (env.get("TERRACOTTA_OWNER_NAME") or local).strip() or local
    return MailboxAccount(user_id=user_id, email=email, display_name=display_name)


def build_connector_from_env(
    env: Mapping[str, str] | None = None,
    *,
    client: httpx.Client | None = None,
) -> MailboxConnector:
    source_env = environ if env is None else env
    source = (source_env.get("TERRACOTTA_MAILBOX_SOURCE") or "").strip().lower()
    if source not in {"graph", "gmail"}:
        raise ConfigurationError(
            f"Unsupported live mailbox source '{source}'; expected 'graph' or 'gmail'"
        )

    account = _account_from_env(source_env)
    if source == "graph":
        tenant = (
            source_env.get("TERRACOTTA_GRAPH_TENANT_ID") or "common"
        ).strip() or "common"
        tokens = _build_token_provider(
            prefix="TERRACOTTA_GRAPH",
            token_url=_graph_token_url(tenant),
            scopes=GRAPH_READONLY_SCOPES,
            env=source_env,
            client=client,
        )
        return GraphMailboxConnector(account, ReadOnlyHttpClient(tokens, client=client))

    tokens = _build_token_provider(
        prefix="TERRACOTTA_GMAIL",
        token_url=GMAIL_TOKEN_URL,
        scopes=GMAIL_READONLY_SCOPES,
        env=source_env,
        client=client,
        require_client_secret=True,
    )
    return GmailMailboxConnector(account, ReadOnlyHttpClient(tokens, client=client))


def _default_team(
    mailboxes: Sequence[Mailbox],
    *,
    as_of: date,
    lender_name: str,
    bank_holidays: tuple[date, ...],
) -> Team:
    first_email = mailboxes[0].userPrincipalName if mailboxes else ""
    inferred_domain = first_email.rpartition("@")[2].strip().lower()
    if not inferred_domain or inferred_domain in _PUBLIC_EMAIL_DOMAINS:
        domain = "localhost.invalid"
    else:
        domain = inferred_domain
    users = [
        TeamMember(
            user_id=box.user_id,
            name=box.displayName,
            email=box.userPrincipalName,
            title="",
            office="",
            phone="",
            sectors=[],
            signature="",
            knows_vc_partners=[],
        )
        for box in mailboxes
    ]
    return Team(
        lender=Lender(
            name=lender_name,
            domain=domain,
            today=as_of,
            bank_holidays=bank_holidays,
        ),
        users=users,
        vc_firms=[],
    )


def load_live_dataset(
    connectors: Sequence[MailboxConnector],
    *,
    since: datetime | None = None,
    as_of: date | None = None,
    crm: CRMExport | None = None,
    signals: SignalExport | None = None,
    team: Team | None = None,
    lender_name: str = "Live Inbox",
    bank_holidays: tuple[date, ...] = (),
) -> tuple[Dataset, tuple[SkippedMessage, ...]]:
    now = datetime.now(UTC)
    effective_as_of = as_of or now.date()
    mailboxes: list[Mailbox] = []
    skipped: list[SkippedMessage] = []

    for connector in connectors:
        result = connector.fetch_mailbox(since=since)
        mailboxes.append(result.mailbox)
        skipped.extend(result.skipped)

    dataset = Dataset(
        mailbox=MailboxExport(exported_at=now, mailboxes=mailboxes),
        crm=crm or CRMExport(exported_at=now, source="none", companies=[]),
        signals=signals or SignalExport(as_of=effective_as_of, signals=[]),
        team=team
        or _default_team(
            mailboxes,
            as_of=effective_as_of,
            lender_name=lender_name,
            bank_holidays=bank_holidays,
        ),
    )
    return dataset, tuple(skipped)


def load_dataset_from_env(
    env: Mapping[str, str] | None = None,
    *,
    client: httpx.Client | None = None,
) -> Dataset:
    source_env = environ if env is None else env
    source = (
        (source_env.get("TERRACOTTA_MAILBOX_SOURCE") or "synthetic").strip().lower()
    )
    if source in {"", "synthetic"}:
        return load_dataset()
    if source not in {"graph", "gmail"}:
        raise ConfigurationError(
            "TERRACOTTA_MAILBOX_SOURCE must be 'synthetic', 'graph', or 'gmail'"
        )

    connector = build_connector_from_env(source_env, client=client)
    since = _parse_since(source_env.get("TERRACOTTA_SYNC_SINCE"))

    crm: CRMExport | None = None
    signals: SignalExport | None = None
    data_dir_raw = (source_env.get("TERRACOTTA_DATA_DIR") or "").strip()
    if data_dir_raw:
        data_dir = Path(data_dir_raw)
        if not data_dir.is_dir():
            raise ConfigurationError(
                "TERRACOTTA_DATA_DIR does not exist or is not a directory"
            )
        if (data_dir / "crm_export.json").exists():
            crm = read_export(data_dir, "crm_export.json", CRMExport)
        if (data_dir / "signals.json").exists():
            signals = read_export(data_dir, "signals.json", SignalExport)

    dataset, _ = load_live_dataset(
        [connector],
        since=since,
        crm=crm,
        signals=signals,
    )
    return dataset
