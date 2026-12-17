#!/usr/bin/env python3
"""Load the unpacked MV3 extension in Playwright Chromium and run UI flows.

Prerequisites:
    .venv\\Scripts\\python.exe -m pip install -r backend\\requirements-dev.txt playwright
    .venv\\Scripts\\python.exe -m playwright install chromium
    .venv\\Scripts\\python.exe tests\\make_fixtures.py

Usage (from project root):
    .venv\\Scripts\\python.exe tests\\browser_smoke.py
    .venv\\Scripts\\python.exe tests\\browser_smoke.py --headed --keep-profile

This is a browser-level smoke test, not a claim that every browser build behaves
identically.  The script starts its own backend on 127.0.0.1:8765, loads the
real extension in a persistent Chromium context, and writes
tests/results/browser-smoke-report.json plus screenshots/exports.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
EXTENSION_DIR = ROOT / "extension"
FIXTURES_DIR = ROOT / "tests" / "fixtures"
RESULTS_DIR = ROOT / "tests" / "results"
DEFAULT_PORT = 8765


def port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def wait_http_health(base: str, seconds: float = 120) -> dict:
    deadline = time.time() + seconds
    last = None
    while time.time() < deadline:
        try:
            r = requests.get(base + "/api/health", timeout=10)
            if r.status_code == 200:
                return r.json()
        except Exception as exc:
            last = exc
        time.sleep(0.5)
    raise RuntimeError(f"Backend not healthy at {base}: {last}")


def mask_count(page) -> int:
    return int(page.evaluate("""() => {
      const s = window.__watermarkAiTest.state;
      const c = s.maskCheck;
      if (!c.width || !c.height) return 0;
      const d = s.maskCheckCtx.getImageData(0, 0, c.width, c.height).data;
      let n = 0;
      for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) n++;
      return n;
    }"""))


def canvas_client_rect(page) -> dict:
    page.locator("#stageCanvas").scroll_into_view_if_needed()
    page.wait_for_timeout(150)
    box = page.locator("#stageCanvas").bounding_box()
    info = page.evaluate("""() => { const s = window.__watermarkAiTest.state; return {w: s.sourceWidth, h: s.sourceHeight, stageW: s.stageW, stageH: s.stageH}; }""")
    if not box:
        raise RuntimeError("stageCanvas has no bounding box")
    info["box"] = box
    return info


def source_to_client(info: dict, x: float, y: float) -> tuple[float, float]:
    box = info["box"]
    return (box["x"] + x / info["w"] * box["width"], box["y"] + y / info["h"] * box["height"])


def draw_rect_source(page, rect: dict) -> None:
    info = canvas_client_rect(page)
    x0, y0 = source_to_client(info, rect["x"] + 0.5, rect["y"] + 0.5)
    x1, y1 = source_to_client(info, rect["x"] + rect["w"] - 0.5, rect["y"] + rect["h"] - 0.5)
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x1, y1, steps=12)
    page.mouse.up()


class PageErrors:
    def __init__(self, page, name: str):
        self.name = name
        self.page_errors: list[str] = []
        self.console_errors: list[str] = []
        self.console_warnings: list[str] = []
        page.on("pageerror", lambda exc: self.page_errors.append(str(exc)))
        page.on("console", self._console)

    def _console(self, msg):
        try:
            if msg.type == "error":
                self.console_errors.append(msg.text)
            elif msg.type == "warning":
                self.console_warnings.append(msg.text)
        except Exception:
            pass

    def as_dict(self):
        return {"pageErrors": self.page_errors, "consoleErrors": self.console_errors, "consoleWarnings": self.console_warnings}


def open_app(context, extension_id: str, name: str):
    page = context.new_page()
    page.set_default_timeout(60000)
    errors = PageErrors(page, name)
    page.goto(f"chrome-extension://{extension_id}/app.html?test=1", wait_until="domcontentloaded")
    page.wait_for_selector("#healthBadge.ok", timeout=90000)
    assert "后端就绪" in page.locator("#healthBadge").inner_text()
    return page, errors


def wait_state(page, expression: str, timeout: int = 30000, **kwargs):
    page.wait_for_function("() => { const t = window.__watermarkAiTest; if (!t) return false; const s = t.state; return (" + expression + "); }", timeout=timeout, **kwargs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--headed", action="store_true", help="launch a visible Chromium window instead of headless")
    parser.add_argument("--keep-profile", action="store_true")
    parser.add_argument("--skip-video", action="store_true")
    args = parser.parse_args()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    fixtures = json.loads((FIXTURES_DIR / "fixtures.json").read_text(encoding="utf-8"))
    if not (FIXTURES_DIR / "image_text.png").exists():
        subprocess.run([sys.executable, str(ROOT / "tests" / "make_fixtures.py")], check=True, cwd=str(ROOT))

    base_url = f"http://127.0.0.1:{DEFAULT_PORT}"
    if not port_is_free(DEFAULT_PORT):
        print(f"ERROR: 127.0.0.1:{DEFAULT_PORT} is already in use. Stop the other backend first (the extension's default URL is fixed to this port).", file=sys.stderr)
        return 2

    server_log_path = RESULTS_DIR / "browser-server.log"
    server_log = open(server_log_path, "wb")
    env = os.environ.copy()
    env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(DEFAULT_PORT), "--log-level", "info"],
        cwd=str(ROOT / "backend"), env=env, stdout=server_log, stderr=subprocess.STDOUT,
    )

    report: dict = {
        "startedAt": datetime.now(timezone.utc).isoformat(),
        "command": " ".join([sys.argv[0]] + sys.argv[1:]),
        "browser": "Playwright bundled Chromium (channel=chromium) with unpacked MV3 extension",
        "headless": not args.headed,
        "steps": [],
        "failures": [],
    }

    def step(name: str, ok: bool, detail: str = ""):
        report["steps"].append({"name": name, "passed": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)

    context = None
    playwright = None
    profile_dir = ROOT / "tests" / ".browser-profile-smoke"
    try:
        health = wait_http_health(base_url)
        step("后端健康", health.get("status") == "ok" and health.get("model", {}).get("ready") is True, f"providers={health.get('model', {}).get('providers')}")

        from playwright.sync_api import sync_playwright, Error as PlaywrightError

        if profile_dir.exists():
            shutil.rmtree(profile_dir, ignore_errors=True)
        profile_dir.mkdir(parents=True, exist_ok=True)
        playwright = sync_playwright().start()
        context = playwright.chromium.launch_persistent_context(
            str(profile_dir), channel="chromium", headless=not args.headed,
            accept_downloads=True,
            args=[f"--disable-extensions-except={EXTENSION_DIR}", f"--load-extension={EXTENSION_DIR}", "--no-first-run", "--no-default-browser-check"],
        )
        sw = context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker", timeout=15000)
        extension_id = sw.url.split("/")[2]
        report["extensionId"] = extension_id
        report["serviceWorkerUrl"] = sw.url
        step("扩展加载并注册 service worker", extension_id and len(extension_id) == 32, sw.url)

        all_errors: dict[str, dict] = {}

        # ------------------------------------------------------------------ initial UI
        page, errors = open_app(context, extension_id, "initial")
        all_errors["initial"] = errors
        title = page.title()
        heading = page.locator("h1").inner_text()
        step("扩展页面加载", title == "去水印 AI" and heading == "去水印 AI", f"title={title!r}")
        assert page.locator("#uploadCard").is_visible()
        screenshot = RESULTS_DIR / "browser_01_initial.png"
        page.screenshot(path=str(screenshot), full_page=True)
        report["initialScreenshot"] = str(screenshot)

        # tab switch and back
        page.locator('.tab-btn[data-kind="video"]').click()
        assert "MP4" in page.locator("#dropHint").inner_text()
        page.locator('.tab-btn[data-kind="image"]').click()
        assert "PNG" in page.locator("#dropHint").inner_text()
        step("图片 / 视频标签切换与提示", True, "dropHint 随标签切换")

        # ------------------------------------------------------------------ image text: auto-detect -> remove -> compare -> download
        page.locator("#fileInput").set_input_files(fixtures["image_text"]["input"])
        wait_state(page, "s.asset && s.asset.kind === 'image' && s.stageW > 0 && s.image !== null")
        assert "960 × 540" in page.locator("#fileMeta").inner_text()
        assert page.locator("#btnRemove").is_disabled()
        step("图片上传与预览", True, page.locator("#fileMeta").inner_text())

        page.locator("#btnAutoDetect").click()
        wait_state(page, "s.detecting === false && s.latestDetection !== null", timeout=120000)
        candidates = page.evaluate("() => window.__watermarkAiTest.state.latestDetection.map(c => ({label:c.label,text:c.text,confidence:c.confidence}))")
        assert any(c["label"] == "text" for c in candidates), candidates
        assert page.evaluate("() => window.__watermarkAiTest.state.hasMask") is True
        assert "蒙版已就绪" in page.locator("#maskStateBadge").inner_text()
        step("图片自动检测文字/叠加候选并加入文字蒙版", True, f"candidates={candidates[:4]}")
        page.screenshot(path=str(RESULTS_DIR / "browser_02_image_mask.png"), full_page=True)

        page.locator("#rightsCheck").check()
        assert page.locator("#btnRemove").is_enabled()
        before_status = page.locator("#jobMessage").inner_text()
        page.locator("#btnRemove").click()
        page.wait_for_selector("#resultPanel:not([hidden])", timeout=120000)
        result = page.evaluate("() => window.__watermarkAiTest.state.lastResult")
        assert result and result["kind"] == "image" and result["width"] == 960 and result["height"] == 540
        page.wait_for_function("() => { const img = document.querySelector('.compare-after'); return img && img.complete && img.naturalWidth === 960; }", timeout=30000)
        assert page.locator(".compare-frame").count() == 1
        step("图片 AI 修复完成并显示前后对比", True, f"processingSeconds={result.get('processingSeconds')} maskPx={result.get('maskCoveragePixels')}")
        page.screenshot(path=str(RESULTS_DIR / "browser_03_image_result.png"), full_page=True)

        assert page.locator("#btnDownload").is_enabled()
        with page.expect_download(timeout=30000) as dl:
            page.locator("#btnDownload").click()
        download = dl.value
        export_path = RESULTS_DIR / "browser_image_export.png"
        download.save_as(str(export_path))
        with Image.open(export_path) as im:
            assert im.size == (960, 540), im.size
        step("图片导出（原分辨率 PNG）", True, f"suggested={download.suggested_filename} size={export_path.stat().st_size}")
        report["downloads"] = {"image": download.suggested_filename}

        # reset and manual mask tools on logo image
        page.locator("#btnChangeFile").click()
        page.wait_for_selector("#uploadCard:not([hidden])")
        page.locator("#fileInput").set_input_files(fixtures["image_logo"]["input"])
        wait_state(page, "s.asset && s.asset.kind === 'image' && s.stageW > 0 && s.image !== null")
        page.locator("#toolRect").click()
        logo_rect = fixtures["image_logo"]["mask_rects"][0]
        draw_rect_source(page, logo_rect)
        wait_state(page, "s.hasMask === true && !s.drawing")
        count1 = mask_count(page)
        assert count1 > 0
        step("矩形工具绘制 Logo 蒙版", True, f"mask sampled pixels={count1}")
        # undo -> empty; redo -> back
        page.locator("#btnUndo").click()
        wait_state(page, "s.hasMask === false")
        step("撤销撤销矩形蒙版", True, f"maskPixels={mask_count(page)}")
        page.locator("#btnRedo").click()
        wait_state(page, "s.hasMask === true")
        count2 = mask_count(page)
        step("重做还原蒙版", count2 == count1, f"{count1} -> {count2}")
        # eraser short stroke and undo
        page.locator("#toolEraser").click()
        info = canvas_client_rect(page)
        y = logo_rect["y"] + logo_rect["h"] * 0.5
        a = source_to_client(info, logo_rect["x"] + logo_rect["w"] * 0.20, y)
        b = source_to_client(info, logo_rect["x"] + logo_rect["w"] * 0.80, y)
        page.mouse.move(*a); page.mouse.down(); page.mouse.move(*b, steps=14); page.mouse.up()
        wait_state(page, "!s.drawing")
        count3 = mask_count(page)
        step("删除 / 橡皮擦除部分蒙版", count3 < count2, f"{count2} -> {count3}")
        page.locator("#btnUndo").click()
        wait_state(page, "s.hasMask === true")
        count4 = mask_count(page)
        step("撤销橡皮恢复蒙版", count4 >= count1 * 0.98, f"{count3} -> {count4} (原 {count1})")
        page.screenshot(path=str(RESULTS_DIR / "browser_04_logo_mask.png"), full_page=True)

        page.locator("#toolBrush").click()
        page.locator("#rightsCheck").check()
        assert page.locator("#btnRemove").is_enabled()
        page.locator("#btnRemove").click()
        page.wait_for_selector("#resultPanel:not([hidden])", timeout=120000)
        result_logo = page.evaluate("() => window.__watermarkAiTest.state.lastResult")
        assert result_logo and result_logo["kind"] == "image" and result_logo["width"] == 960
        page.wait_for_function("() => { const img = document.querySelector('.compare-after'); return img && img.complete && img.naturalWidth === 960; }", timeout=30000)
        page.screenshot(path=str(RESULTS_DIR / "browser_05_logo_result.png"), full_page=True)
        step("Logo 蒙版手动修复完成", True, f"processingSeconds={result_logo.get('processingSeconds')} maskPx={result_logo.get('maskCoveragePixels')}")
        assert page.evaluate("() => window.__watermarkAiTest.state.manualMode") is True
        page.wait_for_function("() => document.querySelector('#reworkHint').textContent.includes('手动精修')", timeout=10000)
        assert page.locator("#btnReworkAuto").is_hidden()
        step("手动编辑进入手动精修模式（不显示自动返工）", True, page.locator("#reworkHint").inner_text())

        # ------------------------------------------------------------------ translucent: auto stroke mask -> two auto reworks -> manual escalation
        page_auto, errors_auto = open_app(context, extension_id, "translucent_auto")
        all_errors["translucent_auto"] = errors_auto
        page_auto.locator("#fileInput").set_input_files(fixtures["image_translucent"]["input"])
        wait_state(page_auto, "s.asset && s.asset.kind === 'image' && s.stageW > 0 && s.image !== null")
        assert page_auto.evaluate("() => window.__watermarkAiTest.state.manualMode") is False
        page_auto.locator("#btnAutoDetect").click()
        wait_state(page_auto, "s.detecting === false && s.latestDetection !== null", timeout=120000)
        auto_meta = page_auto.evaluate("() => window.__watermarkAiTest.state.autoMaskMeta")
        assert auto_meta and auto_meta.get("strokeRefined", 0) >= 3 and auto_meta.get("boxFallback", 0) == 0, auto_meta
        assert "笔画精修" in page_auto.locator("#maskModeBadge").inner_text()
        step("半透明/旋转水印自动生成笔画级蒙版（UI 自动路径）", True, json.dumps(auto_meta, ensure_ascii=False))
        page_auto.screenshot(path=str(RESULTS_DIR / "browser_08_translucent_auto_mask.png"), full_page=True)
        page_auto.locator("#rightsCheck").check()
        page_auto.locator("#btnRemove").click()
        wait_state(page_auto, "s.jobRunning === false && s.lastResult !== null && s.autoReworkCount === 0", timeout=120000)
        first_auto = page_auto.evaluate("() => window.__watermarkAiTest.state.lastResult")
        assert first_auto and first_auto["kind"] == "image" and page_auto.locator("#reworkBox").is_visible()
        assert "自动返工（剩 2 次）" in page_auto.locator("#btnReworkAuto").inner_text()
        step("自动蒙版处理完成并出现自动返工 / 手动精修选项", True, f"processingSeconds={first_auto.get('processingSeconds')}")

        # First user-requested auto rework: dilate 2 -> 4
        page_auto.locator("#btnReworkAuto").click()
        wait_state(page_auto, "s.autoReworkCount === 1 && s.jobRunning === false && s.lastResult !== null", timeout=120000)
        assert page_auto.evaluate("() => window.__watermarkAiTest.state.lastJobPayload.dilate") == 4
        step("半透明水印第 1 次自动返工（蒙版外扩 2→4px）", True, page_auto.locator("#reworkHint").inner_text())

        # Second auto rework: dilate 4 -> 6, then the UI must hand control to the user.
        page_auto.locator("#btnReworkAuto").click()
        wait_state(page_auto, "s.autoReworkCount === 2 && s.jobRunning === false && s.lastResult !== null && s.manualMode === true", timeout=120000)
        assert page_auto.evaluate("() => window.__watermarkAiTest.state.lastJobPayload.dilate") == 6
        assert "手动精修" in page_auto.locator("#maskModeBadge").inner_text()
        assert page_auto.locator("#btnReworkAuto").is_hidden()
        assert page_auto.locator("#btnReworkManual").is_visible()
        hint = page_auto.locator("#reworkHint").inner_text()
        assert "自动返工" in hint or "手动精修" in hint
        page_auto.screenshot(path=str(RESULTS_DIR / "browser_09_manual_escalation.png"), full_page=True)
        step("自动返工 2 次后用尽上限并自动切换手动精修模式", True, hint)
        assert page_auto.locator("#btnReworkManual").is_enabled()
        page_auto.locator("#btnReworkManual").click()
        assert page_auto.evaluate("() => window.__watermarkAiTest.state.manualMode") is True
        step("结果面板可随时点击“手动精修蒙版”回到画布", True, page_auto.locator("#btnReworkManual").inner_text())

        # ------------------------------------------------------------------ video: manual rect -> keyframe -> cancel/retry -> preview/export
        if not args.skip_video:
            page2, errors2 = open_app(context, extension_id, "video")
            all_errors["video"] = errors2
            page2.locator("#fileInput").set_input_files(fixtures["video_dynamic"]["input"])
            wait_state(page2, "s.asset && s.asset.kind === 'video' && s.stageW > 0 && s.frameCount === 18", timeout=60000)
            page2.wait_for_function("() => document.querySelector('#keyframeStatus').textContent.length > 0 && document.querySelector('#stageLoading').hidden", timeout=60000)
            wait_state(page2, "!s.seeking", timeout=60000)
            assert "480 × 270" in page2.locator("#fileMeta").inner_text()
            playable = page2.evaluate("() => window.__watermarkAiTest.state.videoPlayable")
            step("视频上传、浏览器预览能力检测", True, f"videoPlayable={playable}; {page2.locator('#fileMeta').inner_text()}")
            assert page2.locator("#videoControls").is_visible()
            kf_text = page2.locator("#keyframeStatus").inner_text()
            assert "尚无关键帧" in kf_text, f"keyframeStatus was {kf_text!r}"
            # Draw initial mask at frame 0
            page2.locator("#toolRect").click()
            draw_rect_source(page2, fixtures["video_dynamic"]["initial_mask_rect"])
            wait_state(page2, "s.hasMask === true && !s.drawing && s.videoKeyframes.has(0)")
            step("视频 0 秒初始蒙版写入关键帧", True, f"keyframes={page2.evaluate('() => window.__watermarkAiTest.state.videoKeyframes.size')}")
            page2.screenshot(path=str(RESULTS_DIR / "browser_06_video_mask.png"), full_page=True)

            # next frame -> empty mask; previous -> initial mask restored
            page2.locator("#btnFrameNext").click()
            wait_state(page2, "s.currentFrame === 1 && !s.seeking")
            assert page2.evaluate("() => window.__watermarkAiTest.state.hasMask") is False
            page2.locator("#btnFramePrev").click()
            wait_state(page2, "s.currentFrame === 0 && !s.seeking && s.hasMask === true")
            step("视频时间轴逐帧切换并恢复对应关键帧蒙版", True, page2.locator("#timeLabel").inner_text())

            # Auto detect check on frame 0 (does not need to be used for the job).
            page2.locator("#btnAutoDetect").click()
            wait_state(page2, "s.detecting === false && s.latestDetection !== null", timeout=120000)
            det = page2.evaluate("() => window.__watermarkAiTest.state.latestDetection.map(c => ({label:c.label,text:c.text,confidence:c.confidence}))")
            step("视频当前帧自动检测候选", len(det) > 0, str(det[:3]))
            # undo the auto-added text boxes so the clean rectangle mask is restored
            # (auto detect may add a text box; undo once if state.hasMask count changed is not easily known here)
            # Re-draw exact rectangle mask on frame 0 by clearing via undo until history empty is complex;
            # simply clear mask then redraw rectangle.
            if page2.evaluate("() => window.__watermarkAiTest.state.latestDetection.length > 0"):
                # clear all mask via button then redraw the known full rectangle
                page2.locator("#btnClearMask").click()
                wait_state(page2, "s.hasMask === false")
                page2.locator("#toolRect").click()
                draw_rect_source(page2, fixtures["video_dynamic"]["initial_mask_rect"])
                wait_state(page2, "s.hasMask === true && s.videoKeyframes.has(0)")

            assert page2.locator("#videoQualityField").is_visible()
            page2.locator("#qualityInput").select_option("high")
            page2.locator("#rightsCheck").check()
            assert page2.locator("#btnRemove").is_enabled()
            page2.locator("#btnRemove").click()
            wait_state(page2, "s.jobRunning === true && s.activeJobId !== null", timeout=30000)
            page2.wait_for_function("() => { const el=document.querySelector('#jobMessage'); return el && el.textContent.includes('逐帧跟踪并修复'); }", timeout=90000)
            assert page2.locator("#btnCancel").is_enabled()
            page2.locator("#btnCancel").click()
            page2.wait_for_selector("#btnRetry:not([hidden])", timeout=60000)
            step("视频任务 UI 取消", True, page2.locator("#jobMessage").inner_text())
            assert page2.locator("#btnCancel").is_hidden()
            page2.locator("#btnRetry").click()
            wait_state(page2, "s.jobRunning === true", timeout=15000)
            page2.wait_for_selector("#resultPanel:not([hidden])", timeout=240000)
            result_video = page2.evaluate("() => window.__watermarkAiTest.state.lastResult")
            assert result_video and result_video["kind"] == "video" and result_video["framesProcessed"] == 18
            assert result_video["width"] == 480 and result_video["height"] == 270
            assert abs(result_video["fps"] - 12.0) < 0.05 and abs(result_video["durationSeconds"] - 1.5) < 0.08
            assert result_video["hasAudio"] is True
            assert result_video.get("quality") == "high" and result_video.get("videoEncoder", {}).get("crf") == 14, result_video.get("videoEncoder")
            assert len(page2.locator(".video-compare-item video").all()) == 2
            step("视频 UI 重试并完成逐帧修复（高画质）", True, f"processingSeconds={result_video.get('processingSeconds')} quality={result_video.get('quality')} tracking={result_video.get('tracking')}")
            page2.screenshot(path=str(RESULTS_DIR / "browser_07_video_result.png"), full_page=True)
            assert page2.locator("#btnDownload").is_enabled()
            with page2.expect_download(timeout=30000) as dl2:
                page2.locator("#btnDownload").click()
            download2 = dl2.value
            video_export = RESULTS_DIR / "browser_video_export.mp4"
            download2.save_as(str(video_export))
            report.setdefault("downloads", {})["video"] = download2.suggested_filename
            sys.path.insert(0, str(ROOT / "backend"))
            from app.media import ffmpeg_info
            info = ffmpeg_info(video_export)
            assert info.get("width") == 480 and info.get("height") == 270 and info.get("hasAudio") is True
            assert abs(float(info.get("durationSeconds")) - 1.5) < 0.08
            step("视频导出（MP4 · 原尺寸/帧率/音轨 · 高画质）", True, f"suggested={download2.suggested_filename} {info.get('width')}x{info.get('height')} dur={info.get('durationSeconds')} fps={info.get('fps')} audio={info.get('hasAudio')} quality={result_video.get('quality')}")
            report["videoResult"] = result_video
            report["videoOutputInfo"] = {k: info.get(k) for k in ("width", "height", "fps", "durationSeconds", "hasAudio", "videoCodec")}

        # ------------------------------------------------------------------ console/error audit
        time.sleep(0.5)
        console_report = {k: v.as_dict() for k, v in all_errors.items()}
        total_page_errors = sum(len(v["pageErrors"]) for v in console_report.values())
        total_console_errors = sum(len(v["consoleErrors"]) for v in console_report.values())
        step("页面无未捕获 JS 异常", total_page_errors == 0, json.dumps({k: v["pageErrors"] for k, v in console_report.items()}, ensure_ascii=False))
        step("控制台无阻断性错误", total_console_errors == 0, json.dumps({k: v["consoleErrors"] for k, v in console_report.items()}, ensure_ascii=False))
        report["console"] = console_report
        report["imageResult"] = {"image_text": result, "image_logo": result_logo, "image_translucent_auto_first_pass": first_auto}
        report["autoRework"] = {"limit": 2, "used": 2, "dilates": [2, 4, 6], "manualEscalated": True}
        report["videoQualitySelected"] = "high"

    except Exception as exc:
        report["failures"].append({"error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-8000:]})
        print("!! browser smoke failed:", type(exc).__name__, exc, flush=True)
        traceback.print_exc()
    finally:
        try:
            if context is not None:
                context.close()
        except Exception:
            pass
        try:
            if playwright is not None:
                playwright.stop()
        except Exception:
            pass
        try:
            requests.delete(base_url + "/api/cache", timeout=10)
        except Exception:
            pass
        try:
            server.terminate(); server.wait(timeout=8)
        except Exception:
            try: server.kill()
            except Exception: pass
        server_log.close()
        if not args.keep_profile:
            shutil.rmtree(profile_dir, ignore_errors=True)
        report["finishedAt"] = datetime.now(timezone.utc).isoformat()
        report["passed"] = len(report.get("failures", [])) == 0 and all(s.get("passed") for s in report.get("steps", [])) and bool(report.get("steps"))
        (RESULTS_DIR / "browser-smoke-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("\nBrowser smoke:", "PASS" if report.get("passed") else "FAIL")
        if report.get("failures"):
            print(json.dumps(report["failures"], ensure_ascii=False, indent=2))
        print("Report:", RESULTS_DIR / "browser-smoke-report.json")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
