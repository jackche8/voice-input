"""Tesseract OCR 能力封装。缺语言包必须显式失败，不在本层安装或下载语言包。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NoReturn

from PIL import Image

from _contracts import ErrorCode, LogicError
from _paths import PROGRAM_ROOT
from _platform.child_process import windows_subprocess_kwargs
from _platform.detect import detect_os
from _platform.protocol import OsName

DEFAULT_OCR_LANG = "chi_sim+chi_tra+eng"
DEFAULT_OCR_LANGS = DEFAULT_OCR_LANG
# 默认识别语言的能力项标签：设置页与各平台能力自检都经 default_ocr_languages() 从 DEFAULT_OCR_LANG 派生
OCR_LANG_LABELS = {"chi_sim": "OCR 简体中文", "chi_tra": "OCR 繁体中文", "eng": "OCR 英文"}
OCR_TIMEOUT_S = 30

_lang_cache_lock = threading.Lock()
_cached_languages: tuple[str, ...] | None = None
_LANG_CODE_RE = re.compile(r"^[A-Za-z0-9_/-]+$")
# 识别的输入图与输出都用临时目录（cwd）里的相对 ASCII 文件名：tesseract 是窄字符 main，绝对路径按 ANSI 代码页转换，
# 非 ASCII 用户名下的临时目录会读不到；也不走 stdin/stdout，Windows 构建是否把它们设成二进制模式无法验证
_INPUT_NAME = "input.png"
_OUTPUT_BASE = "output"


def _env_get_ci(environ: Mapping[str, str], key: str) -> str | None:
    if key in environ:
        return environ[key]
    low = key.lower()
    for env_key, value in environ.items():
        if env_key.lower() == low:
            return value
    return None


def default_ocr_languages() -> list[tuple[str, str]]:
    """默认识别语言逐项（语言包代码, 能力项标签），顺序同 DEFAULT_OCR_LANG。"""
    return [(code, OCR_LANG_LABELS[code]) for code in DEFAULT_OCR_LANG.split("+")]


def clear_language_cache() -> None:
    """清空已缓存的 Tesseract 语言包列表（供测试或环境更新后重探测）。"""
    global _cached_languages
    with _lang_cache_lock:
        _cached_languages = None


def resolve_tesseract(
    tesseract_cmd: str | None = None,
    *,
    program_root: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    os_name: OsName | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[str, Path | None]:
    """单源解析 Tesseract 可执行文件路径与可选内置 tessdata 目录。

    顺序：显式入参 → 内置 PROGRAM_ROOT/tesseract/tesseract(.exe)（配同级 tessdata/）
    → which("tesseract") → Windows 标准目录（Program Files / Program Files (x86) 下 Tesseract-OCR）→ "tesseract"。
    """
    if isinstance(tesseract_cmd, str) and tesseract_cmd.strip():
        return tesseract_cmd.strip(), None
    resolved_os = os_name or detect_os()
    base = PROGRAM_ROOT if program_root is None else Path(program_root)
    exe_name = "tesseract.exe" if resolved_os == "windows" else "tesseract"
    bundled = base / "tesseract" / exe_name
    if bundled.is_file():
        tessdata = bundled.parent / "tessdata"
        return str(bundled), tessdata if tessdata.is_dir() else None
    found = which("tesseract")
    if found:
        return found, None
    if resolved_os == "windows":
        env = os.environ if environ is None else environ
        for key in ("ProgramFiles", "ProgramFiles(x86)"):
            root_val = (_env_get_ci(env, key) or "").strip()
            if not root_val:
                continue
            candidate = Path(root_val) / "Tesseract-OCR" / "tesseract.exe"
            if candidate.is_file():
                tessdata = candidate.parent / "tessdata"
                return str(candidate), tessdata if tessdata.is_dir() else None
    return "tesseract", None


def _run_tesseract(
    args: Sequence[str],
    *,
    timeout: float,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    cwd: str | None = None,
    tesseract_cmd: str | None = None,
    program_root: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    os_name: OsName | None = None,
    environ: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess:
    """唯一的 Tesseract 启动口：Windows 下 CREATE_NO_WINDOW 不建控制台；内置 tessdata 只经子进程 env 的
    TESSDATA_PREFIX 传递（不改本进程环境，绝不拼 `--tessdata-dir`）。

    启动时找不到程序 → LogicError(ocr_failed)；超时与退出码由调用方按各自语义解释。
    """
    cmd, tessdata_dir = resolve_tesseract(
        tesseract_cmd,
        program_root=program_root,
        which=which,
        os_name=os_name,
        environ=environ,
    )
    run_kwargs = windows_subprocess_kwargs(encoding="utf-8", errors="replace")
    if tessdata_dir is not None:
        sub_env = dict(os.environ if environ is None else environ)
        sub_env["TESSDATA_PREFIX"] = str(tessdata_dir)
        run_kwargs["env"] = sub_env
    try:
        return run(
            [cmd, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **run_kwargs,
        )
    except FileNotFoundError as exc:
        raise LogicError(
            ErrorCode.ocr_failed,
            f"未找到 Tesseract OCR 程序（{cmd}）：请重新安装应用或安装 Tesseract 5 并确保其位于 PATH 中",
        ) from exc


def list_tesseract_languages(
    *,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    tesseract_cmd: str | None = None,
    program_root: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    os_name: OsName | None = None,
    environ: Mapping[str, str] | None = None,
) -> list[str]:
    """经唯一启动口执行 `tesseract --list-langs` 并解析语言代码列表。"""
    try:
        proc = _run_tesseract(
            ["--list-langs"],
            timeout=10,
            run=run,
            tesseract_cmd=tesseract_cmd,
            program_root=program_root,
            which=which,
            os_name=os_name,
            environ=environ,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise LogicError(ErrorCode.ocr_failed, f"无法查询 Tesseract 语言包: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise LogicError(
            ErrorCode.ocr_failed,
            f"无法查询 Tesseract 语言包（退出码 {proc.returncode}）: {detail}",
        )
    raw = proc.stdout if (proc.stdout or "").strip() else (proc.stderr or "")
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if lines and (":" in lines[0] or lines[0].lower().startswith("list of available languages")):
        lines = lines[1:]
    langs: list[str] = []
    for line in lines:
        if _LANG_CODE_RE.match(line) and line not in langs:
            langs.append(line)
    return langs


def get_cached_languages() -> list[str]:
    """线程安全地查询并缓存系统已安装的 Tesseract 语言包。"""
    global _cached_languages
    with _lang_cache_lock:
        if _cached_languages is not None:
            return list(_cached_languages)
        langs = tuple(list_tesseract_languages())
        _cached_languages = langs
        return list(langs)


def _missing_language(message: str) -> bool:
    lower = message.lower()
    return (
        "failed loading language" in lower
        or "error opening data file" in lower
        or ("tessdata" in lower and "not find" in lower)
        or "please make sure the tessdata" in lower
    )


def raise_ocr_error(exc: Exception) -> NoReturn:
    """识别执行器已把超时、缺程序、缺语言包与非零退出映射成 LogicError（原样透传）；其余意外异常一律 ocr_failed。"""
    if isinstance(exc, LogicError):
        raise exc
    raise LogicError(ErrorCode.ocr_failed, f"OCR 失败: {exc}") from exc


def ensure_ocr_languages(
    lang: str,
    languages_fn: Callable[[], list[str]] | None = None,
) -> None:
    if not lang or not lang.strip():
        raise LogicError(ErrorCode.invalid_request, "OCR 语言参数不能为空")
    provider = languages_fn or get_cached_languages
    requested = [part for part in lang.split("+") if part and part != "osd"]
    available = set(provider())
    missing = [name for name in requested if name not in available]
    if missing:
        raise LogicError(
            ErrorCode.ocr_language_missing,
            "缺少 Tesseract 语言包: " + ", ".join(missing) + "。本层不会自动安装（含日文包）。",
            details={"missing": missing, "available": sorted(available)},
        )


def _parse_tsv(tsv: str) -> dict[str, list[Any]]:
    """按 Tesseract TSV 表头分列；除末列 text 外各列取 int(float())（conf 截成整数，保持既有识别结果与阈值判断不变）。

    只按 "\\n" 分行、只丢末尾换行留下的那个空行；行尾制表符表示该行 text 为空（非词级行），不得 strip。
    """
    lines = tsv.split("\n")
    if lines[-1] == "":
        lines.pop()
    if not lines:
        raise LogicError(ErrorCode.ocr_failed, "Tesseract TSV 输出为空（缺表头）")
    header = lines[0].split("\t")
    columns: dict[str, list[Any]] = {name: [] for name in header}
    for line_no, line in enumerate(lines[1:], start=2):
        cells = line.split("\t")
        if len(cells) != len(header):
            raise LogicError(
                ErrorCode.ocr_failed,
                f"Tesseract TSV 第 {line_no} 行有 {len(cells)} 列，表头有 {len(header)} 列: {line!r}",
            )
        for name, cell in zip(header[:-1], cells[:-1]):
            columns[name].append(int(float(cell)))
        columns[header[-1]].append(cells[-1])
    return columns


def tesseract_image_to_data(
    img: Image.Image,
    *,
    lang: str,
    timeout: int,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> dict[str, list[Any]]:
    """以隐藏子进程跑一次 Tesseract 词级识别，返回按 TSV 表头分列的 dict（供 `_ocr_layout` 还原词框）。

    超时 → timeout；非零退出 → 缺语言包为 ocr_language_missing，其余 ocr_failed（均带退出码与 stderr）。
    """
    with tempfile.TemporaryDirectory(prefix="ovi-ocr-") as work:
        img.save(Path(work) / _INPUT_NAME, format="PNG")
        try:
            proc = _run_tesseract(
                [_INPUT_NAME, _OUTPUT_BASE, "-l", lang, "-c", "tessedit_create_tsv=1"],
                timeout=timeout,
                run=run,
                cwd=work,
            )
        except subprocess.TimeoutExpired as exc:
            raise LogicError(ErrorCode.timeout, f"OCR 识别超时（超过 {timeout} 秒）") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()
            if _missing_language(detail):
                raise LogicError(
                    ErrorCode.ocr_language_missing,
                    f"Tesseract 语言包不可用（退出码 {proc.returncode}）: {detail}",
                )
            raise LogicError(ErrorCode.ocr_failed, f"OCR 失败（退出码 {proc.returncode}）: {detail}")
        tsv = (Path(work) / f"{_OUTPUT_BASE}.tsv").read_bytes().decode("utf-8")
    return _parse_tsv(tsv)


__all__ = [
    "DEFAULT_OCR_LANG",
    "DEFAULT_OCR_LANGS",
    "OCR_LANG_LABELS",
    "OCR_TIMEOUT_S",
    "clear_language_cache",
    "default_ocr_languages",
    "ensure_ocr_languages",
    "get_cached_languages",
    "list_tesseract_languages",
    "raise_ocr_error",
    "resolve_tesseract",
    "tesseract_image_to_data",
]
