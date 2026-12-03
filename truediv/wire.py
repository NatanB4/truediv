"""Mensagem do motor para a tela: uma linha JSON sempre válida (C2 do QA de 28/11).

O `json.dumps` padrão escreve `Infinity` e `NaN`, que o `JSON.parse` do Electron recusa. A linha some, e a tela
fica em "Motor sem resposta" com números velhos. Aqui, um valor não finito vira `null`, o caminho dele vai para o
log (uma vez para cada conjunto de caminhos, porque o estado sai a cada segundo) e a linha sai válida.
"""

import json
import logging
import math

_LOG = logging.getLogger(__name__)
_SEEN: set[tuple[str, ...]] = set()


def _finite(value, path: str, found: list[str]):
    if isinstance(value, float) and not math.isfinite(value):
        found.append(path or "$")
        return None
    if isinstance(value, dict):
        return {key: _finite(item, f"{path}.{key}", found) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_finite(item, f"{path}[{index}]", found) for index, item in enumerate(value)]
    return value


def dumps(message) -> str:
    """`message` em JSON numa linha, sem `Infinity` nem `NaN`."""
    try:
        return json.dumps(message, ensure_ascii=False, allow_nan=False)
    except ValueError as error:
        if "Out of range float" not in str(error):
            raise  # outro defeito (referência circular): não é caso de trocar por null
    found: list[str] = []
    clean = _finite(message, "", found)
    key = tuple(found[:20])
    if key not in _SEEN:
        _SEEN.add(key)
        kind = message.get("type") if isinstance(message, dict) else type(message).__name__
        _LOG.warning("Mensagem %s com valor não finito trocado por null: %s%s", kind, ", ".join(found[:20]),
                     f" (+{len(found) - 20})" if len(found) > 20 else "")
    return json.dumps(clean, ensure_ascii=False, allow_nan=False)
