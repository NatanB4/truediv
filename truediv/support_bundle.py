"""Relatório de problema local (W4): um .zip que o jogador gera, confere e decide se manda.

Allowlist: só entra o que está listado aqui, e a prévia mostra exatamente isso antes de salvar.
- `info.json`: versões, catálogo, sessão e último mapa (números e códigos), configurações da lista, nomes e
  tamanhos dos modelos, se o leitor de únicos ligou e as contagens da semente (`data/.seed-state.json`);
- `capture_log.jsonl`: as tentativas de leitura dos últimos 2 dias (o log já troca caminhos por `<path>`);
- `truediv.log`: o fim do log do motor, com caminhos e segredos mascarados;
- `engine.log`: no app instalado, o fim do stderr do motor (quedas, tracebacks, "saiu com código N"), que o
  Electron grava em `logs/engine.log`; também mascarado;
- `recortes/`: os recortes (uma célula, nunca o print inteiro) das células não lidas da sessão.

Nunca entram: o banco de dados, as capturas inteiras da tela, o id de instalação, tokens, o nome
de usuário do Windows. Nada é enviado: o arquivo fica onde o jogador salvar.
"""

from datetime import UTC, datetime, timedelta
import io
import json
from pathlib import Path
import platform
import re
import sys
import zipfile

from truediv.atomic_file import write_atomic
from truediv.sessions import OPEN_SETTING

LOG_TAIL_BYTES = 200_000
CAPTURE_LOG_DAYS = 2
MAX_CROPS = 20
# Os nomes das configurações no banco. `inventory_key` só existe depois de confirmada: é a letra do atalho do jogo.
SETTINGS_ALLOWED = ("pause_hideout", "price_source", "label_upload", OPEN_SETTING, "session_open_recent_min",
                    "capture_retention_days", "capture_protect", "inventory_key", "league", "league_chosen_by")
# O nome do usuário vai até a barra seguinte ou o fim da linha (ou da string JSON): ele pode ter espaço e apóstrofo. Sem
# barra depois, é melhor mascarar texto a mais do que deixar um sobrenome.
_USER_PATH = re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/:*?\"<>|\r\n]+")
_SECRET = re.compile(r"(?i)\b(token|secret|password|passwd|apikey|api_key|install_id)(\s*[:=]\s*|\"\s*:\s*\")[^\s\",&]+")
# Cabeçalho de autorização: o esquema (Bearer/Basic) e o valor, até o fim da linha ou da string JSON.
_AUTH = re.compile(r"(?i)\b(authorization)(\s*[:=]\s*|\"\s*:\s*\")[^\r\n\"]*")
# Segredo em query string: ?token=…, &key=…
_QUERY = re.compile(r"(?i)([?&](?:token|key|api_key|apikey|secret|access_token)=)[^&\s\"']+")


def mask(text: str) -> str:
    """Caminhos de usuário viram `<user>` e valores de segredo viram `<oculto>`."""
    text = _USER_PATH.sub(lambda m: m[1] + "<user>", text)
    home = str(Path.home())
    if len(home) > 3:
        text = text.replace(home, "<home>").replace(home.replace("\\", "/"), "<home>")
    text = _AUTH.sub(lambda m: f"{m[1]}{m[2]}<oculto>", text)
    text = _QUERY.sub(lambda m: f"{m[1]}<oculto>", text)
    return _SECRET.sub(lambda m: f"{m[1]}{m[2]}<oculto>", text)


def _tail(path: Path, limit: int) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    data = data[-limit:]
    text = data.decode("utf-8", errors="replace")
    return text.split("\n", 1)[1] if len(data) == limit and "\n" in text else text


def _recent_capture_log(path: Path, now: datetime) -> str:
    since = now - timedelta(days=CAPTURE_LOG_DAYS)
    lines = []
    for file in (path.with_name(path.name + ".1"), path):
        try:
            content = file.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in content.splitlines():
            try:
                record = json.loads(line)
                at = datetime.fromisoformat(record.get("at") or record.get("logged_at"))
            except (ValueError, TypeError, AttributeError):
                continue
            if (at if at.tzinfo else at.replace(tzinfo=UTC)) >= since:
                lines.append(mask(line))
    return "\n".join(lines) + ("\n" if lines else "")


def _masked_log(path: Path, rotated: Path) -> str:
    """Fim do log (e um pedaço do rotacionado antes), com caminhos e segredos mascarados."""
    return mask(_tail(rotated, LOG_TAIL_BYTES // 4) + _tail(path, LOG_TAIL_BYTES))


def build(info: dict, log_path: Path, capture_log: Path, crops: list[Path], now: datetime,
          engine_log: Path | None = None) -> dict[str, bytes]:
    """Conteúdo do relatório: nome no zip → bytes. É o que a prévia lista e o que vai no arquivo."""
    files = {"info.json": (json.dumps(info, ensure_ascii=False, indent=2) + "\n").encode("utf-8")}
    captured = _recent_capture_log(capture_log, now)
    if captured:
        files["capture_log.jsonl"] = captured.encode("utf-8")
    log = _masked_log(log_path, log_path.with_suffix(".log.1"))
    if log:
        files["truediv.log"] = log.encode("utf-8")
    stderr = _masked_log(engine_log, engine_log.with_name(engine_log.name + ".1")) if engine_log else ""
    if stderr:
        files["engine.log"] = stderr.encode("utf-8")
    for index, crop in enumerate(crops[:MAX_CROPS], start=1):
        try:
            files[f"recortes/celula_{index:02d}.png"] = crop.read_bytes()
        except OSError:
            continue
    return files


DESCRIPTIONS = {
    "info.json": "Versões, catálogo, sessão e último mapa (números e códigos), configurações sem segredos",
    "capture_log.jsonl": "Tentativas de leitura do inventário dos últimos 2 dias",
    "truediv.log": "Fim do log do motor, com caminhos e segredos mascarados",
    "engine.log": "Fim das mensagens de erro do motor (quedas e tracebacks), com caminhos e segredos mascarados",
}


def preview(files: dict[str, bytes]) -> list[dict]:
    rows = []
    crops = [name for name in files if name.startswith("recortes/")]
    for name, data in files.items():
        if name.startswith("recortes/"):
            continue
        rows.append({"name": name, "bytes": len(data), "description": DESCRIPTIONS.get(name, "")})
    if crops:
        rows.append({"name": f"recortes/ ({len(crops)})", "bytes": sum(len(files[n]) for n in crops),
                     "description": "Recortes das células não lidas desta sessão (uma célula cada, nunca a tela inteira)"})
    return rows


def write(target: Path, files: dict[str, bytes]) -> int:
    """Grava o .zip e devolve o tamanho em bytes."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    write_atomic(target, content.getvalue())  # inteiro ou nada: nunca um .zip pela metade
    return target.stat().st_size


def system_info(app_version: str | None) -> dict:
    return {"app": app_version, "python": sys.version.split()[0], "os": f"{platform.system()} {platform.release()}",
            "generated_at": datetime.now(UTC).isoformat()}


def settings_info(get) -> dict:
    """Só as configurações da lista; `get(key)` lê do SQLite."""
    return {key: get(key) for key in SETTINGS_ALLOWED}


def models_info(folder: Path, unique_reader_on: bool) -> dict:
    """Se o leitor de únicos ligou e o nome e o tamanho de cada modelo (sem caminho)."""
    files = []
    if folder.is_dir():
        for path in sorted(folder.iterdir()):
            if path.is_file():
                files.append({"name": path.name, "bytes": path.stat().st_size})
    return {"unique_reader": unique_reader_on, "files": files}


def seed_info(state_path: Path) -> dict | None:
    """Contagens do carimbo da semente do app instalado (tools/packaging/seed_sync.py); None sem carimbo."""
    try:
        stamps = json.loads(state_path.read_text(encoding="utf-8")).get("files")
        modified = datetime.fromtimestamp(state_path.stat().st_mtime, UTC).isoformat()
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(stamps, dict):
        return None
    values = [stamp for stamp in stamps.values() if isinstance(stamp, dict)]
    return {"files": len(values), "unverified": sum(1 for s in values if not s.get("verified", False)),
            "engine_owned": sum(1 for s in values if s.get("owner") == "engine"), "modified_at": modified}
