"""Mapa feito sem liga escolhida: a regra única, sem dependências (o selo, as taxas e o banco a usam)."""

from datetime import UTC, datetime

# Desde quando há mapas gravados sem liga escolhida (PC novo). Um mapa de antes disso e sem liga é o de antes do
# registro da liga (W7): dele não se sabe, e a marca não é inventada.
SETTING_OPEN_SINCE = "league_open_since"


def instant(value: object) -> datetime | None:
    """Data gravada, com fuso (sem fuso é a hora do PC); None se ausente ou ilegível."""
    try:
        at = datetime.fromisoformat(value)
        return (at if at.tzinfo else at.astimezone()).astimezone(UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def made_without_league(league: object, started_at: str, open_since: object, recorded: bool) -> bool:
    """`open_since`: a data gravada em `SETTING_OPEN_SINCE` (texto) ou já lida. `recorded`: todo o loot gravado do mapa, com
    o "não foi drop", tem a procedência por inteiro (`quotes.fully_recorded`); é prova que basta, sem data nenhuma."""
    if league:
        return False
    since = open_since if isinstance(open_since, datetime) else instant(open_since)
    started = instant(started_at)
    return recorded or (since is not None and started is not None and started >= since)
