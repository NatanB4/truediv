"""Experimento: reconhecer únicos com um modelo leve treinado localmente.

Extrator pré-treinado pequeno (MobileNetV2 em ONNX, só CPU) + classificador
referência por arte aprendida com exemplos sintéticos: cada ícone oficial do catálogo é
colado em fundos do jogo (azul, vermelho), com runas nos sockets, escala,
posição, brilho e JPEG variados. A comparação devolve os candidatos por
similaridade; quem decide se é único é o limiar medido nos prints reais.

    python -m truediv.unique_ml train   # baixa o modelo (uma vez) e treina
    python -m truediv.unique_ml eval    # mede no conjunto sintético separado
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import time

import cv2
import numpy as np

from .feed_http import get_bytes
from .image_file import read_image
from .price_client import DEFAULT_URL
from .base_catalog import BaseCatalog
from .unique_catalog import UniqueCatalog

MODEL_URL = "https://github.com/onnx/models/raw/main/validated/vision/classification/mobilenet/model/mobilenetv2-12.onnx"
MODEL_SHA256 = "c0c3f76d93fa3fd6580652a45618618a220fced18babf65774ed169de0432ad5"
FEATURE_TENSOR = "472"  # vetor de 1.280 características antes da camada de classes
# Menor que os 224 do ImageNet. 144 px: mesmo resultado de ponta a ponta que
# 160 (76/77, 0 falsos) e mais rápido; 128 perde Morior Invictus, int8 perde 3 únicos.
INPUT = 144
_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
_STD = np.array([0.229, 0.224, 0.225], np.float32)
# Fundos de célula ocupada medidos nos prints (BGR): azul comum e vermelho "não pode usar".
_BACKGROUNDS = [(45, 16, 10), (4, 4, 44), (8, 8, 8)]


def ensure_model(directory: Path) -> Path:
    """Baixa o MobileNetV2 (uma vez), confere o hash e expõe a camada de características."""
    features = directory / "mobilenetv2-features.onnx"
    if features.exists():
        return features
    import onnx  # só para preparar o modelo; não é usado em tempo de leitura

    directory.mkdir(parents=True, exist_ok=True)
    raw, _ = get_bytes(MODEL_URL, 32 * 1024 * 1024)
    if sha256(raw).hexdigest() != MODEL_SHA256:
        raise ValueError("Modelo baixado com hash diferente do esperado")
    model = onnx.load_from_string(raw)
    dims = model.graph.input[0].type.tensor_type.shape.dim
    dims[2].dim_param, dims[3].dim_param = "height", "width"  # aceita entrada menor que 224 (média global no fim)
    del model.graph.output[:]
    model.graph.output.extend([onnx.helper.make_tensor_value_info(FEATURE_TENSOR, onnx.TensorProto.FLOAT, ["batch_size", 1280])])
    onnx.checker.check_model(model)
    onnx.save(model, features)
    return features


class Embedder:
    def __init__(self, model_path: Path, threads: int = 2) -> None:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = threads  # pouco: não disputa CPU com o jogo
        # sem espera ativa entre as chamadas: −10–20% de CPU, mesmo tempo de leitura
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])

    def embed(self, images: list[np.ndarray], batch: int = 64) -> np.ndarray:
        out = []
        for i in range(0, len(images), batch):
            x = np.stack([_prepare(img) for img in images[i:i + batch]])
            out.append(self.session.run(None, {"input": x})[0])
        feats = np.concatenate(out).astype(np.float32)
        return feats / (np.linalg.norm(feats, axis=1, keepdims=True) + 1e-8)


def _prepare(bgr: np.ndarray) -> np.ndarray:
    """Encaixa o item num quadrado (sem distorcer a proporção) e normaliza como o ImageNet."""
    h, w = bgr.shape[:2]
    scale = INPUT / max(h, w)
    resized = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    border = np.concatenate([bgr[0], bgr[-1], bgr[:, 0], bgr[:, -1]])
    canvas = np.empty((INPUT, INPUT, 3), np.uint8)
    canvas[:] = np.median(border, axis=0)
    y, x = (INPUT - resized.shape[0]) // 2, (INPUT - resized.shape[1]) // 2
    canvas[y:y + resized.shape[0], x:x + resized.shape[1]] = resized
    rgb = canvas[:, :, ::-1].astype(np.float32) / 255
    return ((rgb - _MEAN) / _STD).transpose(2, 0, 1)


def _runes(img: np.ndarray, cell: float, rng: np.random.Generator) -> None:
    """Desenha 1-3 sockets com runa por cima do item, como no inventário."""
    h, w = img.shape[:2]
    for _ in range(int(rng.integers(0, 4))):
        cx, cy = int(rng.uniform(0.3, 0.7) * w), int(rng.uniform(0.25, 0.75) * h)
        r = int(cell * rng.uniform(0.24, 0.32))
        glow = tuple(int(v) for v in rng.choice([(230, 120, 60), (220, 90, 150), (200, 200, 80)]))
        cv2.circle(img, (cx, cy), r, (30, 25, 25), -1, cv2.LINE_AA)
        cv2.circle(img, (cx, cy), r, (140, 140, 150), max(1, r // 6), cv2.LINE_AA)
        cv2.circle(img, (cx, cy), r // 2, glow, -1, cv2.LINE_AA)
        cv2.line(img, (cx - r // 2, cy), (cx + r // 2, cy), (255, 255, 255), 1, cv2.LINE_AA)
        cv2.line(img, (cx, cy - r // 2), (cx, cy + r // 2), (255, 255, 255), 1, cv2.LINE_AA)


def synthesize(rgba: np.ndarray, width: int, height: int, rng: np.random.Generator) -> np.ndarray:
    """Um exemplo do item como ele aparece na grade, com as variações do jogo."""
    cell = rng.uniform(44, 62)
    size = (round(width * cell), round(height * cell))
    bg = np.array(_BACKGROUNDS[int(rng.integers(len(_BACKGROUNDS)))], np.float32)
    canvas = np.empty((size[1], size[0], 3), np.float32)
    canvas[:] = bg * rng.uniform(0.7, 1.3) + rng.normal(0, 3, 3)
    canvas += rng.normal(0, 2.5, canvas.shape)
    scale = rng.uniform(0.92, 1.08)
    icon = cv2.resize(rgba, (max(1, round(size[0] * scale)), max(1, round(size[1] * scale))), interpolation=cv2.INTER_AREA)
    dx, dy = int(rng.integers(-3, 4)), int(rng.integers(-3, 4))
    x0, y0 = (size[0] - icon.shape[1]) // 2 + dx, (size[1] - icon.shape[0]) // 2 + dy
    xs, ys = max(0, x0), max(0, y0)
    xe, ye = min(size[0], x0 + icon.shape[1]), min(size[1], y0 + icon.shape[0])
    part = icon[ys - y0:ye - y0, xs - x0:xe - x0].astype(np.float32)
    alpha = part[:, :, 3:4] / 255
    canvas[ys:ye, xs:xe] = part[:, :, :3] * alpha + canvas[ys:ye, xs:xe] * (1 - alpha)
    canvas = np.clip(canvas * rng.uniform(0.85, 1.15), 0, 255).astype(np.uint8)
    _runes(canvas, cell, rng)
    quality = int(rng.integers(45, 96))
    ok, jpg = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return cv2.imdecode(jpg, cv2.IMREAD_COLOR) if ok else canvas


@dataclass(frozen=True)
class Reference:
    """Uma arte conhecida: único, equipamento comum ("base") ou monetário (waystone, moeda...)."""

    name: str
    kind: str
    width: int
    height: int
    path: Path


def references(uniques: UniqueCatalog, bases: BaseCatalog | None = None) -> list[Reference]:
    refs = [Reference(i.name, "unique", i.width, i.height, uniques.icon_path(i)) for i in uniques.items.values()]
    if bases is not None:
        refs += [Reference(b.name, "base" if b.is_equipment else "monetary", b.width, b.height, bases.icon_path(b))
                 for b in bases.items.values()]
    return sorted((r for r in refs if r.path.exists()), key=lambda r: (r.kind, r.name, str(r.path)))


def build_samples(refs: list[Reference], per_item: int, seed: int):
    rng = np.random.default_rng(seed)
    # Uma amostra por arte: bases em vários níveis repetem a mesma imagem.
    seen, items = set(), []
    for ref in refs:
        if ref.path not in seen:
            seen.add(ref.path)
            items.append(ref)
    images, labels = [], []
    for index, item in enumerate(items):
        rgba = read_image(item.path, cv2.IMREAD_UNCHANGED)
        if rgba is None or rgba.shape[2] != 4:
            continue
        for _ in range(per_item):
            images.append(synthesize(rgba, item.width, item.height, rng))
            labels.append(index)
    return items, images, np.array(labels)


class UniqueClassifier:
    """Uma referência (protótipo) por arte: a média das características dos exemplos
    sintéticos. Artes iguais (variantes, níveis de base) viram uma classe só."""

    def __init__(self, prototypes: np.ndarray, names: list[str], kinds: list[str], sizes: np.ndarray) -> None:
        self.prototypes, self.names, self.kinds, self.sizes = prototypes, names, kinds, sizes

    @classmethod
    def train(cls, features: np.ndarray, labels: np.ndarray, items: list[Reference], refs: list[Reference]):
        art_of = {}
        for index, item in enumerate(items):
            art_of.setdefault(sha256(item.path.read_bytes()).hexdigest(), []).append(index)
        groups: dict[tuple[str, str], list[Reference]] = {}
        for ref in refs:  # junta todos os nomes que usam a mesma arte
            groups.setdefault((sha256(ref.path.read_bytes()).hexdigest(), ref.kind), []).append(ref)
        prototypes, names, kinds, sizes = [], [], [], []
        for (art, kind), members in groups.items():
            mask = np.isin(labels, art_of[art])
            if not mask.any():
                continue
            proto = features[mask].mean(axis=0)
            prototypes.append(proto / (np.linalg.norm(proto) + 1e-8))
            names.append(" | ".join(sorted({m.name for m in members})[:4]))
            kinds.append(kind)
            sizes.append((members[0].width, members[0].height))
        return cls(np.stack(prototypes).astype(np.float32), names, kinds, np.array(sizes))

    def rank(self, feature: np.ndarray, size: tuple[int, int] | None = None, top: int = 3):
        """Candidatos (similaridade, nome, tipo) do mais parecido ao menos."""
        sim = self.prototypes @ feature
        if size is not None:  # o tamanho na grade elimina candidatos impossíveis
            sim = np.where((self.sizes == size).all(axis=1), sim, -1.0)
        order = np.argsort(-sim)[:top]
        return [(float(sim[k]), self.names[k], self.kinds[k]) for k in order]

    def save(self, path: Path) -> None:
        np.savez_compressed(path, prototypes=self.prototypes, names=np.array(self.names),
                            kinds=np.array(self.kinds), sizes=self.sizes)

    @classmethod
    def load(cls, path: Path) -> "UniqueClassifier":
        data = np.load(path)
        return cls(data["prototypes"], list(data["names"]), list(data["kinds"]), data["sizes"])


def _paths(root: Path):
    models = root / "data/models"
    refs = references(UniqueCatalog(DEFAULT_URL, root / "data/cache"), BaseCatalog(root / "data/cache"))
    return models, models / "unique_classifier.npz", refs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["train", "eval", "export-head", "export-ensemble"])
    parser.add_argument("--per-item", type=int, default=16)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--checkpoint", type=Path, help="export-head: cabeça ArcFace treinada (.pt)")
    parser.add_argument("--meta", type=Path, help="export-head: .npz com os metadados das artes da cabeça")
    parser.add_argument("--heads", type=Path, help="export-ensemble: heads.npz do agente B")
    parser.add_argument("--classes", type=Path, help="export-ensemble: classes.json do agente B")
    args = parser.parse_args()
    if args.command == "export-head":
        if not args.checkpoint or not args.meta:
            parser.error("export-head precisa de --checkpoint e --meta")
        from .unique_head import export
        path = export(args.checkpoint, args.meta, args.root / "data/cache", args.root / "data/models")
        print(f"Cabeça exportada para {path}")
        return 0
    if args.command == "export-ensemble":
        if not args.heads or not args.classes:
            parser.error("export-ensemble precisa de --heads e --classes")
        from .unique_ensemble import export as export_ensemble
        path = export_ensemble(args.heads, args.classes, args.root / "data/cache", args.root / "data/models")
        print(f"Ensemble exportado para {path}")
        return 0
    models, classifier_path, refs = _paths(args.root)
    embedder = Embedder(ensure_model(models))
    started = time.perf_counter()
    if args.command == "train":
        items, images, labels = build_samples(refs, args.per_item, seed=1)
        features = embedder.embed(images)
        count = {k: sum(1 for i in items if i.kind == k) for k in ("unique", "base", "monetary")}
        print(f"{len(images)} exemplos: {count['unique']} artes de únicos, {count['base']} de equipamento e "
              f"{count['monetary']} monetárias, em {time.perf_counter() - started:.0f} s")
        model = UniqueClassifier.train(features, labels, items, refs)
        model.save(classifier_path)
        print(f"Treinado em {time.perf_counter() - started:.0f} s → {classifier_path}")
        return 0
    model = UniqueClassifier.load(classifier_path)
    items, images, labels = build_samples(refs, 4, seed=99)  # semente diferente: exemplos nunca vistos
    features = embedder.embed(images)
    hits = {"unique": [0, 0], "base": [0, 0], "monetary": [0, 0]}
    kind_ok = 0
    for feature, label in zip(features, labels):
        item = items[label]
        _, best, kind = model.rank(feature, (item.width, item.height), top=1)[0]
        hits[item.kind][0] += item.name in best.split(" | ")
        hits[item.kind][1] += 1
        kind_ok += (kind == "unique") == (item.kind == "unique")
    for kind, (ok, total) in hits.items():
        print(f"Acerto top-1 ({kind}, sintético separado): {ok}/{total} = {ok / max(total, 1):.1%}")
    print(f"Único vs base certo: {kind_ok}/{len(labels)} = {kind_ok / len(labels):.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
