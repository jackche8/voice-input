"""本地组件只读状态探针（逻辑层）：Ollama、ASR 权重、ASR 运行环境清单、ASR sidecar 健康探测。

位于 `_supervision` 层，供 `_supervision.spec` 与 `_v3` 业务层单向复用，消除 `_v3 <-> _supervision` 循环依赖。
每个探测均为只读操作，不启动、不下载、不修改系统。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx

from _paths import AppPaths

ASR_VARIANTS = ("cuda", "cpu", "mps")


@dataclass(frozen=True)
class OllamaProbe:
    installed: bool
    running: bool
    version: str | None
    has_model: bool
    model_size: int | None
    error: str | None


def probe_ollama(*, binary: Path, client: httpx.Client, model: str) -> OllamaProbe:
    """binary 是产品使用的用户级官方 Ollama 可执行文件；client 指向它的回环地址。"""
    installed = binary.is_file() and os.access(binary, os.X_OK)
    try:
        version_resp = client.get("/api/version")
        version_resp.raise_for_status()
        version = version_resp.json().get("version")
        tags_resp = client.get("/api/tags")
        tags_resp.raise_for_status()
        models = tags_resp.json().get("models") or []
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        return OllamaProbe(installed, False, None, False, None, f"Ollama 未响应: {exc}")
    match = next((m for m in models if model in {m.get("name"), m.get("model")}), None)
    size = match.get("size") if isinstance(match, dict) else None
    return OllamaProbe(installed, True, version, match is not None, size, None)


@dataclass(frozen=True)
class AsrWeightsProbe:
    complete: bool
    bytes_on_disk: int
    missing: tuple[str, ...]


def _dir_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            total += path.stat().st_size
    return total


def probe_asr_weights(model_dir: Path) -> AsrWeightsProbe:
    """权重完整 = config.json 存在，且 safetensors 索引引用的全部分片存在，且无未完成的下载片段。"""
    if not model_dir.is_dir():
        return AsrWeightsProbe(False, 0, ("模型目录不存在",))
    missing: list[str] = []
    if not (model_dir / "config.json").is_file():
        missing.append("config.json")
    index = model_dir / "model.safetensors.index.json"
    if index.is_file():
        try:
            shards = set(json.loads(index.read_text(encoding="utf-8"))["weight_map"].values())
        except (OSError, ValueError, KeyError) as exc:
            missing.append(f"索引无法解析: {exc}")
            shards = set()
        missing.extend(sorted(name for name in shards if not (model_dir / name).is_file()))
    elif not any(model_dir.glob("*.safetensors")):
        missing.append("*.safetensors")
    if any(model_dir.rglob("*.incomplete")):
        missing.append("存在未完成的下载片段")
    return AsrWeightsProbe(not missing, _dir_bytes(model_dir), tuple(missing))


def asr_variant(paths: AppPaths) -> str | None:
    """清单不存在 → None（未安装）；清单损坏或变体未知 → ValueError（带清单路径）。"""
    try:
        raw = json.loads(paths.asr_manifest.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError(f"识别运行环境清单 {paths.asr_manifest} 无法读取：{exc}") from exc
    variant = raw.get("variant") if isinstance(raw, dict) else None
    if variant not in ASR_VARIANTS:
        raise ValueError(f"识别运行环境清单 {paths.asr_manifest} 的 variant={variant!r} 不是 {ASR_VARIANTS} 之一")
    return variant


@dataclass(frozen=True)
class SidecarProbe:
    running: bool
    loaded: bool
    error: str | None


def probe_asr_sidecar(client: httpx.Client) -> SidecarProbe:
    try:
        resp = client.get("/health")
        resp.raise_for_status()
        payload = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        return SidecarProbe(False, False, f"识别服务未响应: {exc}")
    return SidecarProbe(bool(payload.get("ok")), bool(payload.get("loaded")), None)
