from __future__ import annotations

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

import _ocr
from _contracts import ErrorCode, LogicError
from _ocr import (
    DEFAULT_OCR_LANG,
    clear_language_cache,
    default_ocr_languages,
    ensure_ocr_languages,
    get_cached_languages,
    list_tesseract_languages,
    resolve_tesseract,
    tesseract_image_to_data,
)
from _ocr_text import clean_cjk_spaces
from _platform import child_process as cp_mod


def test_default_languages_and_their_capability_labels_come_from_one_constant():
    assert DEFAULT_OCR_LANG == "chi_sim+chi_tra+eng"
    assert default_ocr_languages() == [
        ("chi_sim", "OCR 简体中文"),
        ("chi_tra", "OCR 繁体中文"),
        ("eng", "OCR 英文"),
    ]


def test_missing_language_pack_is_explicit():
    with pytest.raises(LogicError) as ei:
        ensure_ocr_languages("eng+jpn", lambda: ["eng", "chi_sim", "osd"])
    assert ei.value.code.value == "ocr_language_missing"
    assert "jpn" in ei.value.message
    assert "不会自动安装" in ei.value.message


def test_cjk_adjacent_spaces_removed_preserving_english_and_newlines():
    raw = "你 好  世\t界\n使 用 Python 3 编 程\n第 二 段 文 字\n权 重 ， 并 核 对 。\n權重 , 並 核 對 .\nHello , world ."
    cleaned = clean_cjk_spaces(raw)
    # 紧挨中日韩字的半角标点两侧空白也去掉；英文里的半角标点与空格原样
    assert cleaned == "你好世界\n使用 Python 3 编程\n第二段文字\n权重，并核对。\n權重,並核對.\nHello , world ."


def test_thread_safe_language_cache_and_clear(monkeypatch):
    calls = {"count": 0}

    def fake_list_languages():
        calls["count"] += 1
        return ["chi_sim", "eng"]

    clear_language_cache()
    monkeypatch.setattr(_ocr, "list_tesseract_languages", fake_list_languages)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: get_cached_languages(), range(16)))
        assert all(r == ["chi_sim", "eng"] for r in results)
        assert calls["count"] == 1
        clear_language_cache()
        assert get_cached_languages() == ["chi_sim", "eng"]
        assert calls["count"] == 2
    finally:
        clear_language_cache()


def test_list_tesseract_languages_runs_hidden_and_parses_headers_and_errors(monkeypatch):
    seen_kw: list[dict] = []

    def fake_run(cmd, **kw):
        seen_kw.append({"cmd": list(cmd), **kw})
        out = 'List of available languages in "/usr/share/tesseract-ocr/5/tessdata/" (4):\nchi_sim\nchi_tra\neng\nchi_sim\nosd\n'
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(cp_mod.os, "name", "nt")
    langs = list_tesseract_languages(run=fake_run, tesseract_cmd="tesseract.exe")
    assert langs == ["chi_sim", "chi_tra", "eng", "osd"]
    assert seen_kw[0]["cmd"] == ["tesseract.exe", "--list-langs"]
    assert seen_kw[0]["creationflags"] == cp_mod.CREATE_NO_WINDOW
    assert seen_kw[0]["encoding"] == "utf-8" and seen_kw[0]["errors"] == "replace"

    # Tesseract 3 风格输出到 stderr 也能解析
    stderr_only = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", "List of available languages (2):\neng\nchi_sim\n")  # noqa: E731
    assert list_tesseract_languages(run=stderr_only, tesseract_cmd="tesseract") == ["eng", "chi_sim"]

    # 非零退出与命令缺失均抛 LogicError(ocr_failed)
    with pytest.raises(LogicError) as bad_rc:
        list_tesseract_languages(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "boom"), tesseract_cmd="tesseract")
    assert bad_rc.value.code == ErrorCode.ocr_failed and "boom" in bad_rc.value.message

    def missing_bin(cmd, **kw):
        raise FileNotFoundError("tesseract")

    with pytest.raises(LogicError) as missing:
        list_tesseract_languages(run=missing_bin, tesseract_cmd="tesseract")
    assert missing.value.code == ErrorCode.ocr_failed and "未找到 Tesseract OCR" in missing.value.message


def test_resolve_tesseract_five_level_priority_and_spaced_bundled_path(tmp_path):
    # 1. 构造含空格的内置目录与 Windows 标准目录
    bundled_root = tmp_path / "Ollama Voice Input" / "_internal"
    bundled_bin = bundled_root / "tesseract" / "tesseract.exe"
    bundled_tessdata = bundled_root / "tesseract" / "tessdata"
    bundled_tessdata.mkdir(parents=True)
    bundled_bin.write_bytes(b"")

    pf64 = tmp_path / "Program Files"
    pf86 = tmp_path / "Program Files (x86)"
    std64_bin = pf64 / "Tesseract-OCR" / "tesseract.exe"
    std64_td = pf64 / "Tesseract-OCR" / "tessdata"
    std64_td.mkdir(parents=True)
    std64_bin.write_bytes(b"")
    std86_bin = pf86 / "Tesseract-OCR" / "tesseract.exe"
    std86_bin.parent.mkdir(parents=True)
    std86_bin.write_bytes(b"")

    env_upper = {"PROGRAMFILES": str(pf64), "PROGRAMFILES(X86)": str(pf86)}

    # 级 1：显式入参最优先
    assert resolve_tesseract(
        r"C:\Custom\tesseract.exe",
        program_root=bundled_root,
        which=lambda _n: "/usr/bin/tesseract",
        os_name="windows",
        environ=env_upper,
    ) == (r"C:\Custom\tesseract.exe", None)

    # 级 2：内置 PROGRAM_ROOT/tesseract/tesseract.exe + 同级 tessdata
    assert resolve_tesseract(
        program_root=bundled_root,
        which=lambda _n: "/usr/bin/tesseract",
        os_name="windows",
        environ=env_upper,
    ) == (str(bundled_bin), bundled_tessdata)

    # 级 3：无内置时回落 which("tesseract")
    empty_root = tmp_path / "empty-root"
    assert resolve_tesseract(
        program_root=empty_root,
        which=lambda _n: r"C:\Bin\tesseract.exe",
        os_name="windows",
        environ=env_upper,
    ) == (r"C:\Bin\tesseract.exe", None)

    # 级 4：which 未命中时查 Windows Program Files → Program Files (x86)
    assert resolve_tesseract(
        program_root=empty_root,
        which=lambda _n: None,
        os_name="windows",
        environ=env_upper,
    ) == (str(std64_bin), std64_td)
    std64_bin.unlink()
    assert resolve_tesseract(
        program_root=empty_root,
        which=lambda _n: None,
        os_name="windows",
        environ=env_upper,
    ) == (str(std86_bin), None)

    # 级 5：全部未命中时兜底 "tesseract"
    assert resolve_tesseract(
        program_root=empty_root,
        which=lambda _n: None,
        os_name="windows",
        environ={},
    ) == ("tesseract", None)


def test_tesseract_runs_hidden_from_temp_dir_with_child_only_tessdata(tmp_path, monkeypatch):
    bundled_root = tmp_path / "Ollama Voice Input" / "_internal"
    bundled_bin = bundled_root / "tesseract" / "tesseract.exe"
    bundled_td = bundled_root / "tesseract" / "tessdata"
    bundled_td.mkdir(parents=True)
    bundled_bin.write_bytes(b"")
    # 补丁 _is_nt 而非 os.name：os.name="nt" 会让 pathlib.Path() 在 Linux 上构造 WindowsPath 而失败
    monkeypatch.setattr(cp_mod, "_is_nt", lambda: True)
    monkeypatch.setattr(_ocr, "PROGRAM_ROOT", bundled_root)
    monkeypatch.setattr(_ocr, "detect_os", lambda: "windows")
    monkeypatch.setenv("TESSDATA_PREFIX", "/original/tessdata")

    # 真实 Tesseract 的 TSV：conf 为浮点；非词级行 text 为空（行尾制表符），最后一行就是无字的页行
    tsv = (
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        "5\t1\t1\t1\t1\t1\t13\t28\t112\t26\t96.866402\tHELLO\n"
        "1\t1\t0\t0\t0\t0\t0\t0\t100\t50\t-1\t\n"
    )
    calls: list[dict] = []
    work_dirs: list[Path] = []

    def spy_run(argv, **kw):
        calls.append({"argv": list(argv), **kw})
        if argv[1] == "--list-langs":
            return subprocess.CompletedProcess(argv, 0, "List of available languages (1):\neng\n", "")
        work = Path(kw["cwd"])
        work_dirs.append(work)
        with Image.open(work / "input.png") as sent:
            assert sent.format == "PNG" and sent.size == (40, 20)
        (work / "output.tsv").write_bytes(tsv.encode("utf-8"))
        return subprocess.CompletedProcess(argv, 0, "", "Estimating resolution as 334\n")

    data = tesseract_image_to_data(Image.new("L", (40, 20), 255), lang="eng", timeout=7, run=spy_run)
    assert list_tesseract_languages(run=spy_run) == ["eng"]

    assert data == {
        "level": [5, 1],
        "page_num": [1, 1],
        "block_num": [1, 0],
        "par_num": [1, 0],
        "line_num": [1, 0],
        "word_num": [1, 0],
        "left": [13, 0],
        "top": [28, 0],
        "width": [112, 100],
        "height": [26, 50],
        "conf": [96, -1],
        "text": ["HELLO", ""],
    }
    assert [c["argv"] for c in calls] == [
        [str(bundled_bin), "input.png", "output", "-l", "eng", "-c", "tessedit_create_tsv=1"],
        [str(bundled_bin), "--list-langs"],
    ]
    assert calls[0]["timeout"] == 7
    for call in calls:
        assert call["creationflags"] == cp_mod.CREATE_NO_WINDOW
        assert call["env"]["TESSDATA_PREFIX"] == str(bundled_td)
    assert os.environ["TESSDATA_PREFIX"] == "/original/tessdata"
    assert not work_dirs[0].exists()


def test_tesseract_failures_map_to_error_codes():
    img = Image.new("L", (8, 8), 255)

    def times_out(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])

    with pytest.raises(LogicError) as timed_out:
        tesseract_image_to_data(img, lang="eng", timeout=30, run=times_out)
    assert timed_out.value.code == ErrorCode.timeout and "30 秒" in timed_out.value.message

    def exits(returncode: int, stderr: str):
        return lambda argv, **kw: subprocess.CompletedProcess(argv, returncode, "", stderr)

    no_jpn = "Error opening data file /usr/share/tesseract-ocr/5/tessdata/jpn.traineddata\nFailed loading language 'jpn'\n"
    with pytest.raises(LogicError) as no_lang:
        tesseract_image_to_data(img, lang="jpn", timeout=30, run=exits(1, no_jpn))
    assert no_lang.value.code == ErrorCode.ocr_language_missing and "退出码 1" in no_lang.value.message

    with pytest.raises(LogicError) as failed:
        tesseract_image_to_data(img, lang="eng", timeout=30, run=exits(1, "boom\n"))
    assert failed.value.code == ErrorCode.ocr_failed and failed.value.message == "OCR 失败（退出码 1）: boom"

    def writes_bad_row(argv, **kw):
        (Path(kw["cwd"]) / "output.tsv").write_text("level\ttext\n5\t1\tHELLO\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    with pytest.raises(LogicError) as malformed:
        tesseract_image_to_data(img, lang="eng", timeout=30, run=writes_bad_row)
    assert malformed.value.code == ErrorCode.ocr_failed
    assert "第 2 行有 3 列，表头有 2 列" in malformed.value.message
