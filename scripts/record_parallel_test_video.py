#!/usr/bin/env python3
"""Reproducible live 4-agent headless parallel test runner and video/GIF encoder.

Executes real concurrent MCP stdio (`agent-desktop mcp`) and CLI (`agent-desktop cu`)
workloads against 4 isolated Win32 Multi-TID STA windows (`SW_SHOWNOACTIVATE`,
`DistinctHWNDs = 4`, `DistinctTIDs = 4`), records real `MultiCursorHub` telemetry and
per-window `PrintWindow(..., PW_RENDERFULLCONTENT)` captures, validates 16 live
assertions across 4 Acts, and encodes:
  - `docs/videos/computer-use-parallel-test.mp4` (`1280x720`, `24 fps`, H.264/yuv420p, `<= 8 MB`)
  - `docs/assets/parallel-multi-agent-test-demo.gif` (`960x540`, `12 fps`, 2-pass palette, `< 4.5 MB`)

Privacy & safety invariants:
  - `allow_physical_fallback = false` on every action (`mouse_moved = false`, zero focus steal).
  - Never calls full-desktop capture (`GetDC(0)` / `BitBlt` forbidden); captures ONLY the
    4 isolated test HWNDs via `PrintWindow`.
  - Strips any local user path or account name from all emitted JSON, metadata, and frames.
  - Cleans up 100% of test windows, child processes, temp directories, and pipes (`leaked_pids = 0`).
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


VIDEO_WIDTH = 1280
VIDEO_HEIGHT = 720
VIDEO_FPS = 24
GIF_WIDTH = 960
GIF_HEIGHT = 540
GIF_FPS = 12
MAX_MP4_BYTES = 8 * 1024 * 1024
MAX_GIF_BYTES = 4_500_000

TOTAL_FRAMES = 480  # 20.00 s @ 24 fps
ACT_BOUNDS = (
    (0, 108, "ACT 1", "Discovery & Parallel Snapshot", (56, 189, 248)),
    (108, 252, "ACT 2", "4-Agent Layer-1 Act + Incremental Diff", (52, 211, 153)),
    (252, 384, "ACT 3", "Live SCALE-NO-HOL & STALE_REF Guard", (251, 191, 36)),
    (384, 480, "ACT 4", "Summary & Clean Teardown", (167, 139, 250)),
)

AGENT_SPECS: list[tuple[str, str, str, str, str]] = [
    ("alpha-qa", "Alpha QA", "#FF6B6B", "Test Target W1 · Alpha", "W1"),
    ("bravo-qa", "Bravo QA", "#4ECDC4", "Test Target W2 · Bravo", "W2"),
    ("charlie-qa", "Charlie QA", "#FFE66D", "Test Target W3 · Charlie", "W3"),
    ("delta-qa", "Delta QA", "#A8E6CF", "Test Target W4 · Delta", "W4"),
]

_WIN_USER_PATH_RE = re.compile(
    r"[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\"',;)]+",
    re.IGNORECASE,
)
_POSIX_HOME_PATH_RE = re.compile(
    r"/(?:Users|home)/[^/\s\"',;)]+",
    re.IGNORECASE,
)


def _sensitive_tokens() -> list[str]:
    tokens: set[str] = set()
    for env_key in ("USERNAME", "USER"):
        val = (os.environ.get(env_key) or "").strip()
        if len(val) >= 3:
            tokens.add(val)
    try:
        home_name = Path.home().name.strip()
        if len(home_name) >= 3:
            tokens.add(home_name)
    except Exception:
        pass
    return sorted(tokens, key=len, reverse=True)


def sanitize_public_text(text: Any) -> str:
    cleaned = _WIN_USER_PATH_RE.sub("<redacted-path>", str(text))
    cleaned = _POSIX_HOME_PATH_RE.sub("<redacted-path>", cleaned)
    for tok in _sensitive_tokens():
        cleaned = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])",
            "tester",
            cleaned,
            flags=re.IGNORECASE,
        )
    return cleaned


def assert_privacy_clean_text(text: str, context: str) -> None:
    if _WIN_USER_PATH_RE.search(text) or _POSIX_HOME_PATH_RE.search(text):
        raise RuntimeError(f"Privacy assertion failed ({context}): home path present")
    for tok in _sensitive_tokens():
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])", text, flags=re.IGNORECASE):
            raise RuntimeError(f"Privacy assertion failed ({context}): local user token present")


def sanitize_nested(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_public_text(obj)
    if isinstance(obj, list):
        return [sanitize_nested(x) for x in obj]
    if isinstance(obj, dict):
        return {sanitize_public_text(k): sanitize_nested(v) for k, v in obj.items()}
    return obj


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    s = hex_color.strip().lstrip("#")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def _enable_per_monitor_dpi_v2() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_ssize_t(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Isolated Multi-TID STA Win32 Target Window Host (4 threads, 4 HWNDs)
# ---------------------------------------------------------------------------


def _run_internal_win32_host(count: int) -> int:
    if sys.platform != "win32":
        raise RuntimeError("Isolated Win32 host requires Windows")

    from ctypes import wintypes

    _enable_per_monitor_dpi_v2()
    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    kernel32 = ctypes.windll.kernel32
    ole32 = ctypes.windll.ole32

    LRESULT = ctypes.c_ssize_t
    WPARAM = ctypes.c_size_t
    LPARAM = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HANDLE),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.UpdateWindow.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
    user32.SendMessageW.restype = LRESULT
    user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
    user32.SetWindowTextW.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
    user32.InvalidateRect.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.SetTextColor.restype = wintypes.COLORREF

    WS_OVERLAPPEDWINDOW = 0x00CF0000
    WS_CHILD = 0x40000000
    WS_VISIBLE = 0x10000000
    WS_BORDER = 0x00800000
    WS_EX_NOACTIVATE = 0x08000000
    SW_SHOWNOACTIVATE = 4
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    BS_AUTOCHECKBOX = 0x0003
    ES_AUTOHSCROLL = 0x0080
    WM_COMMAND = 0x0111
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    WM_SETFONT = 0x0030
    WM_CTLCOLORSTATIC = 0x0138
    EN_CHANGE = 0x0300

    IDC_SAVE = 4001
    IDC_VALIDATE = 4002
    IDC_CHECK = 4005
    IDC_EDIT = 4006
    IDC_STATUS = 4007

    bg_root_brush = gdi32.CreateSolidBrush(0x00FCFAF8)   # #F8FAFC in BGR
    bg_pane_brush = gdi32.CreateSolidBrush(0x00F9F5F1)   # #F1F5F9 in BGR
    state_by_root: dict[int, dict[str, int]] = {}
    root_by_pane: dict[int, int] = {}
    state_lock = threading.Lock()

    def _root_wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        key = int(hwnd or 0)
        if msg == WM_COMMAND:
            ctrl_id = wparam & 0xFFFF
            notify_code = (wparam >> 16) & 0xFFFF
            with state_lock:
                st = state_by_root.get(key)
            if st is not None:
                status_h = st["status"]
                edit_h = st["edit"]
                save_h = st["save"]
                if ctrl_id == IDC_EDIT and notify_code == EN_CHANGE:
                    buf = ctypes.create_unicode_buffer(512)
                    user32.GetWindowTextW(edit_h, buf, 512)
                    txt = buf.value[:40]
                    user32.SetWindowTextW(status_h, f"Status: Edit updated -> {txt}")
                    user32.InvalidateRect(key, None, True)
                elif ctrl_id == IDC_SAVE:
                    st["clicks"] += 1
                    c = st["clicks"]
                    user32.SetWindowTextW(save_h, f"Save ({c})")
                    user32.SetWindowTextW(status_h, f"Status: Save#{c} invoked · Verified OK")
                    user32.InvalidateRect(key, None, True)
                elif ctrl_id == IDC_VALIDATE:
                    st["val_clicks"] += 1
                    vc = st["val_clicks"]
                    user32.SetWindowTextW(status_h, f"Status: Validate#{vc} OK")
                    user32.InvalidateRect(key, None, True)
                elif ctrl_id == IDC_CHECK:
                    user32.SetWindowTextW(status_h, "Status: Auto-Verify toggled")
                    user32.InvalidateRect(key, None, True)
            return 0
        if msg == WM_CTLCOLORSTATIC:
            hdc = wintypes.HDC(wparam)
            gdi32.SetBkMode(hdc, 1)
            gdi32.SetTextColor(hdc, 0x003B291E)  # #1E293B
            return int(bg_root_brush)
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    def _pane_wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_COMMAND:
            with state_lock:
                root_h = root_by_pane.get(int(hwnd or 0), 0)
            if not root_h:
                root_h = int(user32.GetParent(hwnd) or 0)
            if root_h:
                return int(user32.SendMessageW(wintypes.HWND(root_h), msg, wparam, lparam))
        if msg == WM_CTLCOLORSTATIC:
            hdc = wintypes.HDC(wparam)
            gdi32.SetBkMode(hdc, 1)
            gdi32.SetTextColor(hdc, 0x003B291E)
            return int(bg_root_brush)
        return int(user32.DefWindowProcW(hwnd, msg, wparam, lparam))

    root_proc_cb = WNDPROC(_root_wnd_proc)
    pane_proc_cb = WNDPROC(_pane_wnd_proc)
    hinstance = kernel32.GetModuleHandleW(None)
    root_cls = f"CuVidTargetRoot_{os.getpid()}"
    pane_cls = f"CuVidRegionPane_{os.getpid()}"

    wc_root = WNDCLASSW(
        style=0x0003,
        lpfnWndProc=root_proc_cb,
        cbClsExtra=0,
        cbWndExtra=0,
        hInstance=hinstance,
        hIcon=None,
        hCursor=None,
        hbrBackground=bg_root_brush,
        lpszMenuName=None,
        lpszClassName=root_cls,
    )
    wc_pane = WNDCLASSW(
        style=0x0003,
        lpfnWndProc=pane_proc_cb,
        cbClsExtra=0,
        cbWndExtra=0,
        hInstance=hinstance,
        hIcon=None,
        hCursor=None,
        hbrBackground=bg_pane_brush,
        lpszMenuName=None,
        lpszClassName=pane_cls,
    )
    if not user32.RegisterClassW(ctypes.byref(wc_root)) or not user32.RegisterClassW(ctypes.byref(wc_pane)):
        raise RuntimeError("RegisterClassW failed for isolated Win32 test window host")

    ready_events: list[threading.Event] = []
    win_records: list[dict[str, Any] | None] = [None] * count
    gui_threads: list[threading.Thread] = []
    created_fonts: list[int] = []
    font_lock = threading.Lock()

    def _gui_worker(idx: int, ev: threading.Event) -> None:
        # Explicit STA COM apartment per GUI thread (`DistinctTIDs = 4`).
        hr_com = ole32.CoInitializeEx(None, 0x2)
        sta_ok = hr_com in (0, 1)
        try:
            tid = int(kernel32.GetCurrentThreadId())
            spec = AGENT_SPECS[idx] if idx < len(AGENT_SPECS) else (f"agent-{idx+1}", f"Agent {idx+1}", "#2563EB", f"Test Target W{idx+1}", f"W{idx+1}")
            title = spec[3]
            short_tag = spec[4]

            dpi = 96
            try:
                dpi = int(user32.GetDpiForSystem()) or 96
            except Exception:
                dpi = 96
            scale = dpi / 96.0

            def sc(px: int) -> int:
                return int(round(px * scale))

            col = idx % 2
            row = idx // 2
            x = sc(36 + col * 510)
            y = sc(36 + row * 336)
            w = sc(480)
            h = sc(312)

            root = user32.CreateWindowExW(
                WS_EX_NOACTIVATE,
                root_cls,
                title,
                WS_OVERLAPPEDWINDOW,
                x,
                y,
                w,
                h,
                None,
                None,
                hinstance,
                None,
            )
            if not root:
                ev.set()
                return

            f_reg = gdi32.CreateFontW(-sc(14), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            f_bold = gdi32.CreateFontW(-sc(15), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            f_edit = gdi32.CreateFontW(-sc(16), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            f_mini = gdi32.CreateFontW(-sc(11), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            with font_lock:
                for fh in (f_reg, f_bold, f_edit, f_mini):
                    if fh:
                        created_fonts.append(int(fh))

            # Pane 0: primary interactive control region (only 1 of 9 regions mutated in Act 2).
            pane0 = user32.CreateWindowExW(
                0,
                pane_cls,
                f"Workspace {short_tag}",
                WS_CHILD | WS_VISIBLE,
                sc(8),
                sc(6),
                sc(448),
                sc(184),
                root,
                None,
                hinstance,
                None,
            )
            hdr = user32.CreateWindowExW(
                0,
                "STATIC",
                f"{short_tag} · STA TID {tid} · SW_SHOWNOACTIVATE (Headless)",
                WS_CHILD | WS_VISIBLE,
                sc(10),
                sc(8),
                sc(428),
                sc(22),
                pane0,
                None,
                hinstance,
                None,
            )
            save_btn = user32.CreateWindowExW(
                0,
                "BUTTON",
                "Save",
                WS_CHILD | WS_VISIBLE,
                sc(10),
                sc(36),
                sc(104),
                sc(32),
                pane0,
                wintypes.HMENU(IDC_SAVE),
                hinstance,
                None,
            )
            val_btn = user32.CreateWindowExW(
                0,
                "BUTTON",
                "Validate",
                WS_CHILD | WS_VISIBLE,
                sc(124),
                sc(36),
                sc(104),
                sc(32),
                pane0,
                wintypes.HMENU(IDC_VALIDATE),
                hinstance,
                None,
            )
            chk_box = user32.CreateWindowExW(
                0,
                "BUTTON",
                "Auto-Verify",
                WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX,
                sc(242),
                sc(36),
                sc(150),
                sc(32),
                pane0,
                wintypes.HMENU(IDC_CHECK),
                hinstance,
                None,
            )
            lbl = user32.CreateWindowExW(
                0,
                "STATIC",
                "Layer-1 ValuePattern Target:",
                WS_CHILD | WS_VISIBLE,
                sc(10),
                sc(76),
                sc(420),
                sc(20),
                pane0,
                None,
                hinstance,
                None,
            )
            edit = user32.CreateWindowExW(
                0,
                "EDIT",
                "ready",
                WS_CHILD | WS_VISIBLE | WS_BORDER | ES_AUTOHSCROLL,
                sc(10),
                sc(100),
                sc(428),
                sc(34),
                pane0,
                wintypes.HMENU(IDC_EDIT),
                hinstance,
                None,
            )
            status = user32.CreateWindowExW(
                0,
                "STATIC",
                "Status: Idle (awaiting Layer-1 UIA)",
                WS_CHILD | WS_VISIBLE,
                sc(10),
                sc(144),
                sc(428),
                sc(26),
                pane0,
                wintypes.HMENU(IDC_STATUS),
                hinstance,
                None,
            )

            for ctrl, fnt in (
                (hdr, f_bold),
                (save_btn, f_reg),
                (val_btn, f_reg),
                (chk_box, f_reg),
                (lbl, f_bold),
                (edit, f_edit),
                (status, f_reg),
            ):
                if ctrl and fnt:
                    user32.SendMessageW(ctrl, WM_SETFONT, int(fnt), 1)

            with state_lock:
                root_by_pane[int(pane0)] = int(root)
                state_by_root[int(root)] = {
                    "edit": int(edit),
                    "status": int(status),
                    "save": int(save_btn),
                    "clicks": 0,
                    "val_clicks": 0,
                }

            # Panes 1..7: 7 clean immutable region strip modules (12 mini tiles each = 84 controls)
            # ensuring Pane 0 mutation yields 1/9 = 11.1% change ratio (< 40% threshold) and >90% delta compression
            # across both MCP and CLI `--diff`.
            cid = 4100
            for p_idx in range(1, 8):
                px = sc(8 + (p_idx - 1) * 64)
                py = sc(194)
                sub_pane = user32.CreateWindowExW(
                    0,
                    pane_cls,
                    f"Region R{p_idx}",
                    WS_CHILD | WS_VISIBLE | WS_BORDER,
                    px,
                    py,
                    sc(60),
                    sc(65),
                    root,
                    None,
                    hinstance,
                    None,
                )
                with state_lock:
                    root_by_pane[int(sub_pane)] = int(root)
                for b_idx in range(12):
                    bx = sc(2 + (b_idx % 4) * 14)
                    by = sc(4 + (b_idx // 4) * 19)
                    cell = user32.CreateWindowExW(
                        0,
                        "BUTTON",
                        f"{b_idx + 1}",
                        WS_CHILD | WS_VISIBLE,
                        bx,
                        by,
                        sc(13),
                        sc(17),
                        sub_pane,
                        wintypes.HMENU(cid),
                        hinstance,
                        None,
                    )
                    if cell and f_mini:
                        user32.SendMessageW(cell, WM_SETFONT, int(f_mini), 1)
                    cid += 1

            user32.ShowWindow(root, SW_SHOWNOACTIVATE)
            user32.UpdateWindow(root)

            rect = wintypes.RECT()
            user32.GetWindowRect(root, ctypes.byref(rect))
            win_records[idx] = {
                "index": idx,
                "hwnd": int(root),
                "hwnd_hex": f"0x{int(root):x}",
                "window_id": f"w-{int(root)}",
                "tid": tid,
                "title": title,
                "orig_rect": [int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top)],
            }
            ev.set()

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if sta_ok:
                ole32.CoUninitialize()

    for i in range(count):
        ev = threading.Event()
        ready_events.append(ev)
        th = threading.Thread(target=_gui_worker, args=(i, ev), daemon=False)
        gui_threads.append(th)
        th.start()

    for ev in ready_events:
        ev.wait(timeout=10.0)

    if any(r is None for r in win_records):
        for r in win_records:
            if r is not None:
                user32.PostMessageW(wintypes.HWND(r["hwnd"]), WM_CLOSE, 0, 0)
        raise RuntimeError("Failed to create all isolated Win32 STA windows")

    tids = [r["tid"] for r in win_records if r is not None]
    if len(set(tids)) != count:
        for r in win_records:
            if r is not None:
                user32.PostMessageW(wintypes.HWND(r["hwnd"]), WM_CLOSE, 0, 0)
        raise RuntimeError(f"Expected {count} distinct STA TIDs, got {tids}")

    sys.stdout.write(
        json.dumps(
            {
                "ready": True,
                "pid": os.getpid(),
                "distinct_tids": len(set(tids)),
                "windows": win_records,
            }
        )
        + "\n"
    )
    sys.stdout.flush()

    try:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            cmd = parts[0].lower()
            if cmd in ("quit", "exit", "stop"):
                break
            if cmd == "shift" and len(parts) == 4:
                idx = int(parts[1])
                dx = int(parts[2])
                dy = int(parts[3])
                rec = win_records[idx]
                assert rec is not None
                ox, oy, ow, oh = rec["orig_rect"]
                user32.SetWindowPos(
                    wintypes.HWND(rec["hwnd"]),
                    None,
                    ox + dx,
                    oy + dy,
                    ow,
                    oh,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                )
                sys.stdout.write(json.dumps({"ok": True, "op": "shift", "index": idx, "x": ox + dx, "y": oy + dy}) + "\n")
                sys.stdout.flush()
            elif cmd == "restore" and len(parts) == 2:
                idx = int(parts[1])
                rec = win_records[idx]
                assert rec is not None
                ox, oy, ow, oh = rec["orig_rect"]
                user32.SetWindowPos(
                    wintypes.HWND(rec["hwnd"]),
                    None,
                    ox,
                    oy,
                    ow,
                    oh,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                )
                sys.stdout.write(json.dumps({"ok": True, "op": "restore", "index": idx}) + "\n")
                sys.stdout.flush()
            elif cmd == "read_edit" and len(parts) == 2:
                idx = int(parts[1])
                rec = win_records[idx]
                assert rec is not None
                with state_lock:
                    st = state_by_root.get(int(rec["hwnd"]), {})
                edit_h = int(st.get("edit", 0))
                status_h = int(st.get("status", 0))
                buf_e = ctypes.create_unicode_buffer(512)
                buf_s = ctypes.create_unicode_buffer(512)
                if edit_h:
                    user32.GetWindowTextW(wintypes.HWND(edit_h), buf_e, 512)
                if status_h:
                    user32.GetWindowTextW(wintypes.HWND(status_h), buf_s, 512)
                sys.stdout.write(
                    json.dumps(
                        {
                            "ok": True,
                            "op": "read_edit",
                            "index": idx,
                            "edit_text": buf_e.value,
                            "status_text": buf_s.value,
                        }
                    )
                    + "\n"
                )
                sys.stdout.flush()
    finally:
        for r in win_records:
            if r is not None and user32.IsWindow(wintypes.HWND(r["hwnd"])):
                user32.PostMessageW(wintypes.HWND(r["hwnd"]), WM_CLOSE, 0, 0)
        for th in gui_threads:
            th.join(timeout=3.0)
        for fnt in created_fonts:
            gdi32.DeleteObject(wintypes.HANDLE(fnt))
        for br in (bg_root_brush, bg_pane_brush):
            if br:
                gdi32.DeleteObject(br)

    return 0


# ---------------------------------------------------------------------------
# Win32 Helpers & Strictly Isolated PrintWindow Capture
# ---------------------------------------------------------------------------


@dataclass
class CapturedWindow:
    image: Image.Image
    screen_left: int
    screen_top: int
    width: int
    height: int


def _get_cursor_and_foreground() -> tuple[tuple[int, int], int]:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND

    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    fg = int(user32.GetForegroundWindow() or 0)
    return (int(pt.x), int(pt.y)), fg


def _get_window_tid(hwnd: int) -> int:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    pid = wintypes.DWORD(0)
    return int(user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid)))


def _is_window_alive(hwnd: int) -> bool:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    return bool(user32.IsWindow(wintypes.HWND(hwnd)))


def _is_pid_alive(pid: int) -> bool:
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    SYNCHRONIZE = 0x00100000
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return int(code.value) == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def print_window_isolated(hwnd: int) -> CapturedWindow:
    """Capture ONLY `hwnd` via `PrintWindow(..., PW_RENDERFULLCONTENT)` — zero screen BitBlt."""
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    dwmapi = ctypes.windll.dwmapi

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p),
        wintypes.HANDLE,
        wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi32.SelectObject.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    win_rect = wintypes.RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(win_rect)):
        raise RuntimeError(f"GetWindowRect failed for HWND 0x{hwnd:x}")

    width = int(win_rect.right - win_rect.left)
    height = int(win_rect.bottom - win_rect.top)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"Invalid window bounds {width}x{height} for HWND 0x{hwnd:x}")

    hdc_mem = gdi32.CreateCompatibleDC(None)
    if not hdc_mem:
        raise RuntimeError("CreateCompatibleDC(None) failed")

    hbmp = None
    old_obj = None
    try:
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
        if not hbmp or not bits_ptr.value:
            raise RuntimeError("CreateDIBSection failed")

        old_obj = gdi32.SelectObject(hdc_mem, hbmp)
        PW_RENDERFULLCONTENT = 0x00000002
        ok = user32.PrintWindow(wintypes.HWND(hwnd), hdc_mem, PW_RENDERFULLCONTENT)
        if not ok:
            ok = user32.PrintWindow(wintypes.HWND(hwnd), hdc_mem, 0)
        if not ok:
            raise RuntimeError(f"PrintWindow failed for HWND 0x{hwnd:x}")

        raw_bytes = ctypes.string_at(bits_ptr.value, width * height * 4)
        rgba_img = Image.frombuffer("RGBA", (width, height), raw_bytes, "raw", "BGRA", 0, 1).copy()
    finally:
        if old_obj:
            gdi32.SelectObject(hdc_mem, old_obj)
        if hbmp:
            gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)

    screen_left = int(win_rect.left)
    screen_top = int(win_rect.top)
    ext_rect = wintypes.RECT()
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    hr = dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(ext_rect),
        ctypes.sizeof(wintypes.RECT),
    )
    if hr == 0:
        crop_l = max(0, int(ext_rect.left - win_rect.left))
        crop_t = max(0, int(ext_rect.top - win_rect.top))
        crop_r = min(width, int(ext_rect.right - win_rect.left))
        crop_b = min(height, int(ext_rect.bottom - win_rect.top))
        if crop_r - crop_l >= 64 and crop_b - crop_t >= 48:
            rgba_img = rgba_img.crop((crop_l, crop_t, crop_r, crop_b))
            screen_left = int(win_rect.left) + crop_l
            screen_top = int(win_rect.top) + crop_t

    r, g, b, _a = rgba_img.split()
    rgb_img = Image.merge("RGB", (r, g, b))
    return CapturedWindow(
        image=rgb_img,
        screen_left=screen_left,
        screen_top=screen_top,
        width=rgb_img.width,
        height=rgb_img.height,
    )


class Win32WindowMutexHolder:
    """Thread-bound Win32 named mutex holder for `Local\\computer-use-hwnd-<hwnd>`."""

    def __init__(self, hwnd: int) -> None:
        self._hwnd = hwnd
        self._acquired = threading.Event()
        self._release = threading.Event()
        self._error: str | None = None
        self._thread = threading.Thread(target=self._run, daemon=False)

    def acquire(self, timeout: float = 5.0) -> None:
        self._thread.start()
        if not self._acquired.wait(timeout=timeout):
            self._release.set()
            raise RuntimeError("Timed out acquiring Win32 WindowActionMutex holder thread")
        if self._error:
            raise RuntimeError(self._error)

    def release(self) -> None:
        self._release.set()
        self._thread.join(timeout=5.0)

    def _run(self) -> None:
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
        kernel32.ReleaseMutex.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        name = f"Local\\computer-use-hwnd-{self._hwnd}"
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            self._error = f"CreateMutexW failed for {name}"
            self._acquired.set()
            return
        try:
            wait_res = int(kernel32.WaitForSingleObject(handle, 5000))
            if wait_res not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
                self._error = f"WaitForSingleObject failed with 0x{wait_res:x} for {name}"
                self._acquired.set()
                return
            self._acquired.set()
            self._release.wait(timeout=15.0)
            kernel32.ReleaseMutex(handle)
        finally:
            kernel32.CloseHandle(handle)


# ---------------------------------------------------------------------------
# Subprocess Host, MCP Stdio Client, and CLI Runner
# ---------------------------------------------------------------------------


class IsolatedWin32Fleet:
    def __init__(self, count: int = 4) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--_internal-win32-host", "--_count", str(count)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.pid = int(self.proc.pid)
        self.windows: list[dict[str, Any]] = []
        self._io_lock = threading.Lock()
        self._wait_ready(count)

    def _wait_ready(self, expected: int) -> None:
        assert self.proc.stdout is not None
        box: dict[str, Any] = {}

        def _reader() -> None:
            try:
                box["line"] = self.proc.stdout.readline()
            except Exception as exc:
                box["err"] = str(exc)

        th = threading.Thread(target=_reader, daemon=True)
        th.start()
        th.join(timeout=15.0)
        if th.is_alive():
            self.close()
            raise RuntimeError("Timed out waiting for isolated Win32 host readiness")
        line = str(box.get("line") or "").strip()
        if not line:
            stderr_out = self.proc.stderr.read() if self.proc.stderr else ""
            self.close()
            raise RuntimeError(f"Win32 host exited early: {stderr_out}")
        payload = json.loads(line)
        wins = payload.get("windows") or []
        if not payload.get("ready") or len(wins) != expected:
            self.close()
            raise RuntimeError(f"Unexpected Win32 host payload: {payload}")
        self.windows = wins

    def command(self, line: str) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        with self._io_lock:
            self.proc.stdin.write(line.strip() + "\n")
            self.proc.stdin.flush()
            resp = self.proc.stdout.readline().strip()
        if not resp:
            raise RuntimeError(f"Win32 host failed to respond to '{line}'")
        return json.loads(resp)

    def read_edit(self, idx: int) -> dict[str, Any]:
        return self.command(f"read_edit {idx}")

    def shift_window(self, idx: int, dx: int, dy: int) -> dict[str, Any]:
        return self.command(f"shift {idx} {dx} {dy}")

    def restore_window(self, idx: int) -> dict[str, Any]:
        return self.command(f"restore {idx}")

    def close(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.write("quit\n")
                    self.proc.stdin.flush()
                except Exception:
                    pass
                try:
                    self.proc.stdin.close()
                except Exception:
                    pass
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=2.0)
        finally:
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass


class McpStdioSession:
    def __init__(self, binary_path: Path, isolated_home: Path) -> None:
        env = os.environ.copy()
        env["AGENT_DESKTOP_HOME"] = str(isolated_home)
        self.proc = subprocess.Popen(
            [str(binary_path), "mcp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            env=env,
        )
        self.pid = int(self.proc.pid)
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        try:
            for raw_line in self.proc.stdout:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except Exception:
                    continue
                req_id = msg.get("id")
                if req_id is None:
                    continue
                with self._pending_lock:
                    waiter = self._pending.pop(int(req_id), None)
                if waiter is not None:
                    ev, box = waiter
                    box["resp"] = msg
                    ev.set()
        finally:
            with self._pending_lock:
                self._closed = True
                for ev, box in self._pending.values():
                    box.setdefault("error", "MCP stdout closed")
                    ev.set()
                self._pending.clear()

    def request(self, method: str, params: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        assert self.proc.stdin is not None
        ev = threading.Event()
        box: dict[str, Any] = {}
        with self._write_lock:
            if self._closed:
                raise RuntimeError("MCP session already closed")
            req_id = self._next_id
            self._next_id += 1
            with self._pending_lock:
                self._pending[req_id] = (ev, box)
            wire = json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                separators=(",", ":"),
            )
            self.proc.stdin.write(wire + "\n")
            self.proc.stdin.flush()

        if not ev.wait(timeout=timeout):
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"MCP request {method} (id={req_id}) timed out")
        if "error" in box:
            raise RuntimeError(str(box["error"]))
        return box["resp"]

    def initialize(self) -> None:
        resp = self.request(
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "cu-parallel-video-tester", "version": "1.0"},
            },
        )
        if "error" in resp:
            raise RuntimeError(f"MCP initialize failed: {resp}")
        assert self.proc.stdin is not None
        with self._write_lock:
            self.proc.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            self.proc.stdin.flush()

    def call_tool_raw(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments}, timeout=timeout)
        if "error" in resp:
            raise RuntimeError(f"JSON-RPC error calling {name}: {resp['error']}")
        return resp["result"]

    def call_tool(self, name: str, arguments: dict[str, Any], timeout: float = 30.0) -> dict[str, Any]:
        result = self.call_tool_raw(name, arguments, timeout=timeout)
        if result.get("isError"):
            raise RuntimeError(f"MCP tool {name} returned error: {result}")
        return result["structuredContent"]["data"]

    def close(self) -> None:
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                try:
                    self.proc.stdin.close()
                except Exception:
                    pass
            try:
                self.proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=2.0)
        finally:
            for stream in (self.proc.stdout, self.proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass


def run_cli_json(binary_path: Path, home_dir: Path, session: str, args: list[str]) -> tuple[dict[str, Any], float]:
    env = os.environ.copy()
    env["AGENT_DESKTOP_HOME"] = str(home_dir)
    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(binary_path), "--session", session, *args],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30.0,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    out = proc.stdout.strip()
    if not out:
        raise RuntimeError(f"CLI `{ ' '.join(args) }` returned empty stdout (rc={proc.returncode}): {proc.stderr}")
    return json.loads(out), round(elapsed_ms, 2)


def _find_control_ref(controls: list[dict[str, Any]], roles: tuple[str, ...], name: str | None = None) -> str:
    for ctrl in controls:
        role = str(ctrl.get("role") or "").strip().lower()
        cname = ctrl.get("name")
        ref_id = ctrl.get("ref_id")
        if not ref_id:
            continue
        if any(tok in role for tok in roles):
            if name is None or cname == name:
                return str(ref_id)
    raise RuntimeError(f"Missing control roles={roles} name={name!r} in {len(controls)} controls")


def _find_control_bounds(controls: list[dict[str, Any]], roles: tuple[str, ...], name: str | None = None) -> tuple[float, float]:
    for ctrl in controls:
        role = str(ctrl.get("role") or "").strip().lower()
        cname = ctrl.get("name")
        if any(tok in role for tok in roles) and (name is None or cname == name):
            b = ctrl.get("bounds") or {}
            if b.get("width", 0) > 0 and b.get("height", 0) > 0:
                return float(b["x"]) + float(b["width"]) / 2.0, float(b["y"]) + float(b["height"]) / 2.0
    return 120.0, 90.0


# ---------------------------------------------------------------------------
# Live Parallel Test Execution (Acts 1..4)
# ---------------------------------------------------------------------------


@dataclass
class LiveTestRun:
    captures: dict[str, list[CapturedWindow]] = field(default_factory=dict)
    telemetry: dict[str, Any] = field(default_factory=dict)
    assertions: list[dict[str, Any]] = field(default_factory=list)


def _record_assertion(
    assertions: list[dict[str, Any]],
    aid: str,
    act: str,
    title: str,
    passed: bool,
    detail: str,
) -> None:
    assertions.append(
        {
            "id": aid,
            "act": act,
            "title": sanitize_public_text(title),
            "passed": bool(passed),
            "detail": sanitize_public_text(detail),
        }
    )
    if not passed:
        raise AssertionError(f"Assertion {aid} ({title}) failed: {detail}")


def execute_live_parallel_suite(binary_path: Path) -> LiveTestRun:
    if sys.platform != "win32":
        raise RuntimeError("Live 4-agent parallel test requires Windows")
    if not binary_path.is_file():
        raise FileNotFoundError(f"agent-desktop binary missing: {binary_path.name}")

    _enable_per_monitor_dpi_v2()
    scratch_root = Path(tempfile.mkdtemp(prefix="cu_vid_run_")).resolve()
    mcp_home = scratch_root / "mcp_home"
    mcp_home.mkdir(parents=True, exist_ok=True)
    cli_homes = []
    for i in range(4):
        d = scratch_root / f"cli_home_{i}"
        d.mkdir(parents=True, exist_ok=True)
        cli_homes.append(d)

    pipe_name = rf"\\.\pipe\cu-video-demo-{os.getpid()}-{int(time.time() * 1000) % 100000}"
    fleet: IsolatedWin32Fleet | None = None
    mcp: McpStdioSession | None = None
    tracked_hwnds: list[int] = []
    spawned_pids: list[int] = []

    cursor_before, fg_before = _get_cursor_and_foreground()
    hub_started = False
    assertions: list[dict[str, Any]] = []
    captures: dict[str, list[CapturedWindow]] = {}
    telemetry: dict[str, Any] = {
        "binary_name": binary_path.name,
        "pipe_name": sanitize_public_text(pipe_name),
        "allow_physical_fallback": False,
        "agents": [],
    }

    try:
        fleet = IsolatedWin32Fleet(count=4)
        windows = fleet.windows
        tracked_hwnds = [int(w["hwnd"]) for w in windows]
        spawned_pids.append(fleet.pid)

        mcp = McpStdioSession(binary_path=binary_path, isolated_home=mcp_home)
        spawned_pids.append(mcp.pid)
        mcp.initialize()

        # -------------------------------------------------------------------
        # ACT 1: Discovery, Headless Isolation, Hub Init & Parallel Snapshot
        # -------------------------------------------------------------------
        t_disc0 = time.perf_counter()
        listed_mcp = mcp.call_tool("cu_list_windows", {"title_contains": "Test Target W"})
        disc_mcp_ms = round((time.perf_counter() - t_disc0) * 1000.0, 2)
        cli_win_env, disc_cli_ms = run_cli_json(
            binary_path, cli_homes[0], "vid-cli-0", ["cu", "windows", "--title", "Test Target W"]
        )
        found_hwnds = {int(w["hwnd"]) for w in (listed_mcp.get("windows") or [])}
        observed_tids = {_get_window_tid(h) for h in tracked_hwnds}
        a01_ok = (
            set(tracked_hwnds).issubset(found_hwnds)
            and len(set(tracked_hwnds)) == 4
            and len(observed_tids) == 4
            and bool(cli_win_env.get("ok"))
            and int(cli_win_env["data"]["count"]) >= 4
        )
        _record_assertion(
            assertions,
            "A01",
            "ACT 1",
            "cu_list_windows & cu windows discover 4 Multi-TID STA windows",
            a01_ok,
            f"DistinctHWNDs={len(set(tracked_hwnds))} DistinctTIDs={len(observed_tids)} mcp={disc_mcp_ms:.2f}ms cli={disc_cli_ms:.2f}ms",
        )

        cur_act1, fg_act1 = _get_cursor_and_foreground()
        delta_px_1 = math.hypot(cur_act1[0] - cursor_before[0], cur_act1[1] - cursor_before[1])
        focus_stolen_1 = fg_act1 in tracked_hwnds
        _record_assertion(
            assertions,
            "A02",
            "ACT 1",
            "SW_SHOWNOACTIVATE isolation keeps mouse_moved=false & foreground intact",
            delta_px_1 == 0.0 and not focus_stolen_1,
            f"cursor_delta_px={delta_px_1:.0f} focus_stolen={str(focus_stolen_1).lower()}",
        )

        hub_start = mcp.call_tool(
            "cu_multicursor_hub",
            {"action": "start", "enable_overlay": False, "pipe_name": pipe_name},
        )
        hub_started = True
        reg_ok = bool(hub_start.get("running")) and hub_start.get("enable_overlay") is False
        for aid, aname, acolor, _title, _short in AGENT_SPECS:
            reg = mcp.call_tool(
                "cu_multicursor_hub",
                {
                    "action": "register_agent",
                    "agent_id": aid,
                    "agent_name": aname,
                    "cursor_color": acolor,
                },
            )
            ag = reg.get("agent") or {}
            if ag.get("agent_name") != aname or str(ag.get("cursor_color", "")).upper() != acolor.upper():
                reg_ok = False
        _record_assertion(
            assertions,
            "A03",
            "ACT 1",
            "MultiCursorHub starts headless and registers 4 color-coded agents",
            reg_ok,
            "enable_overlay=false registered=4/4",
        )

        # 4x concurrent MCP snapshots + CLI baseline snapshots (`--diff` prime)
        snap_barrier = threading.Barrier(5)
        mcp_snaps: list[dict[str, Any] | None] = [None] * 4
        cli_full_snaps: list[dict[str, Any] | None] = [None] * 4
        cli_full_lat_ms: list[float] = [0.0] * 4
        snap_errs: list[str] = []

        def _snap_worker(idx: int) -> None:
            aid = AGENT_SPECS[idx][0]
            wid = windows[idx]["window_id"]
            try:
                snap_barrier.wait(timeout=10.0)
                t0 = time.perf_counter()
                s = mcp.call_tool(
                    "cu_structured_snapshot",
                    {
                        "window": wid,
                        "agent_id": aid,
                        "incremental": True,
                        "reset_baseline": True,
                        "max_depth": 12,
                        "timeout_ms": 15000,
                    },
                )
                s["_rpc_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                s["_payload_bytes"] = len(json.dumps(s["update"], separators=(",", ":")).encode("utf-8"))
                mcp_snaps[idx] = s

                cli_s, cli_ms = run_cli_json(
                    binary_path,
                    cli_homes[idx],
                    f"vid-cli-{idx}",
                    ["cu", "snapshot", "--window", wid, "--diff", "--timeout-ms", "15000"],
                )
                cli_full_snaps[idx] = cli_s
                cli_full_lat_ms[idx] = cli_ms
                snap_barrier.wait(timeout=15.0)
            except Exception as exc:
                snap_errs.append(f"snap-{idx}: {exc}")
                try:
                    snap_barrier.abort()
                except Exception:
                    pass

        ths = [threading.Thread(target=_snap_worker, args=(i,)) for i in range(4)]
        for th in ths:
            th.start()
        snap_barrier.wait(timeout=10.0)
        t_snap_wall = time.perf_counter()
        snap_barrier.wait(timeout=15.0)
        act1_snap_wall_ms = round((time.perf_counter() - t_snap_wall) * 1000.0, 2)
        for th in ths:
            th.join(timeout=5.0)
        if snap_errs or any(s is None for s in mcp_snaps):
            raise RuntimeError(f"Act 1 snapshot failed: {snap_errs}")

        edit_refs: list[str] = []
        save_refs: list[str] = []
        val_refs: list[str] = []
        check_refs: list[str] = []
        control_centers: list[dict[str, tuple[float, float]]] = []
        region_counts: list[int] = []
        control_counts: list[int] = []

        for idx in range(4):
            s = mcp_snaps[idx]
            assert s is not None
            snap_obj = s["update"]["snapshot"]
            ctrls = snap_obj["controls"]
            region_counts.append(len(snap_obj["regions"]))
            control_counts.append(len(ctrls))
            edit_refs.append(_find_control_ref(ctrls, ("textfield", "edit", "textbox")))
            save_refs.append(_find_control_ref(ctrls, ("button", "pushbutton"), "Save"))
            val_refs.append(_find_control_ref(ctrls, ("button", "pushbutton"), "Validate"))
            check_refs.append(_find_control_ref(ctrls, ("checkbox",), "Auto-Verify"))
            control_centers.append(
                {
                    "edit": _find_control_bounds(ctrls, ("textfield", "edit", "textbox")),
                    "toggle": _find_control_bounds(ctrls, ("checkbox",), "Auto-Verify"),
                    "save": _find_control_bounds(ctrls, ("button", "pushbutton"), "Save"),
                    "validate": _find_control_bounds(ctrls, ("button", "pushbutton"), "Validate"),
                }
            )

        captures["act1"] = [print_window_isolated(h) for h in tracked_hwnds]
        a04_ok = (
            all(s is not None and s.get("complete") for s in mcp_snaps)
            and all(cs is not None and cs.get("ok") for cs in cli_full_snaps)
            and all(rc >= 9 for rc in region_counts)
        )
        _record_assertion(
            assertions,
            "A04",
            "ACT 1",
            "4x parallel cu_structured_snapshot & CLI baseline complete",
            a04_ok,
            f"4-way wall={act1_snap_wall_ms:.2f}ms regions={region_counts[0]} controls={control_counts[0]}",
        )

        # -------------------------------------------------------------------
        # ACT 2: 4-Agent Simultaneous Layer-1 Act + Incremental Diff
        # -------------------------------------------------------------------
        observed_live_states: dict[str, set[str]] = {spec[0]: set() for spec in AGENT_SPECS}
        poll_stop = threading.Event()

        def _poll_hub_states() -> None:
            while not poll_stop.is_set():
                try:
                    st = mcp.call_tool("cu_multicursor_hub", {"action": "status"}, timeout=3.0)
                    for ag in st.get("active_agents") or []:
                        aid = str(ag.get("agent_id", ""))
                        s_val = str(ag.get("state", "")).lower()
                        if aid in observed_live_states and s_val:
                            observed_live_states[aid].add(s_val)
                except Exception:
                    pass
                time.sleep(0.001)

        poller = threading.Thread(target=_poll_hub_states, daemon=True)
        poller.start()

        def _run_parallel_act_wave(
            wave_name: str,
            action_kind: str,
            refs: list[str],
            value_fn: Any,
        ) -> tuple[list[dict[str, Any]], float]:
            bar = threading.Barrier(5)
            out: list[dict[str, Any] | None] = [None] * 4
            errs: list[str] = []

            def _w(idx: int) -> None:
                aid, aname, _col, _wt, _st = AGENT_SPECS[idx]
                wid = windows[idx]["window_id"]
                args_dict: dict[str, Any] = {
                    "window": wid,
                    "ref_id": refs[idx],
                    "action": action_kind,
                    "allow_physical_fallback": False,
                    "agent_id": aid,
                    "timeout_ms": 15000,
                }
                val = value_fn(idx, aname)
                if val is not None:
                    args_dict["value"] = val
                try:
                    bar.wait(timeout=10.0)
                    t0 = time.perf_counter()
                    res = mcp.call_tool("cu_hybrid_act", args_dict)
                    res["_rpc_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                    out[idx] = res
                    bar.wait(timeout=15.0)
                except Exception as exc:
                    errs.append(f"{wave_name}-{idx}: {exc}")
                    try:
                        bar.abort()
                    except Exception:
                        pass

            wths = [threading.Thread(target=_w, args=(i,)) for i in range(4)]
            for th in wths:
                th.start()
            bar.wait(timeout=10.0)
            t_w0 = time.perf_counter()
            bar.wait(timeout=15.0)
            wall_ms = round((time.perf_counter() - t_w0) * 1000.0, 2)
            for th in wths:
                th.join(timeout=5.0)
            if errs or any(r is None for r in out):
                raise RuntimeError(f"Wave {wave_name} failed: {errs}")
            return [r for r in out if r is not None], wall_ms

        set_results, set_wall_ms = _run_parallel_act_wave(
            "set_value",
            "set_value",
            edit_refs,
            lambda idx, aname: f"[{aname}] Parallel L1 OK",
        )
        time.sleep(0.03)
        captures["act2_set"] = [print_window_isolated(h) for h in tracked_hwnds]
        hub_after_set = mcp.call_tool("cu_multicursor_hub", {"action": "status"})

        tog_results, tog_wall_ms = _run_parallel_act_wave(
            "toggle",
            "toggle",
            check_refs,
            lambda _idx, _aname: "true",
        )
        time.sleep(0.03)
        captures["act2_toggle"] = [print_window_isolated(h) for h in tracked_hwnds]
        hub_after_tog = mcp.call_tool("cu_multicursor_hub", {"action": "status"})

        inv_results, inv_wall_ms = _run_parallel_act_wave(
            "invoke",
            "invoke",
            save_refs,
            lambda _idx, _aname: None,
        )
        time.sleep(0.03)
        captures["act2_invoke"] = [print_window_isolated(h) for h in tracked_hwnds]
        hub_after_inv = mcp.call_tool("cu_multicursor_hub", {"action": "status"})

        poll_stop.set()
        poller.join(timeout=2.0)

        _record_assertion(
            assertions,
            "A05",
            "ACT 2",
            "4x parallel SetValue Layer-1 delivered_verified & cursor_updated=true",
            all(r.get("verdict") == "delivered_verified" and r.get("cursor_updated") for r in set_results),
            f"wall={set_wall_ms:.2f}ms max_op={max(float(r['total_ms']) for r in set_results):.2f}ms",
        )
        _record_assertion(
            assertions,
            "A06",
            "ACT 2",
            "4x parallel Toggle (Auto-Verify) delivered_verified",
            all(r.get("verdict") == "delivered_verified" for r in tog_results),
            f"wall={tog_wall_ms:.2f}ms max_op={max(float(r['total_ms']) for r in tog_results):.2f}ms",
        )
        _record_assertion(
            assertions,
            "A07",
            "ACT 2",
            "4x parallel Invoke (Save) delivered_verified",
            all(r.get("verdict") == "delivered_verified" for r in inv_results),
            f"wall={inv_wall_ms:.2f}ms max_op={max(float(r['total_ms']) for r in inv_results):.2f}ms",
        )

        # Verify Zero Overwrites and intact agent_name/cursor_color
        edit_reads = [fleet.read_edit(i) for i in range(4)]
        zero_overwrites = all(
            edit_reads[i].get("edit_text") == f"[{AGENT_SPECS[i][1]}] Parallel L1 OK"
            for i in range(4)
        )
        hub_agents_act2 = {str(a.get("agent_id")): a for a in (hub_after_inv.get("active_agents") or [])}
        profiles_intact = all(
            (hub_agents_act2.get(aid) or {}).get("agent_name") == aname
            and str((hub_agents_act2.get(aid) or {}).get("cursor_color", "")).upper() == acolor.upper()
            for aid, aname, acolor, _wt, _st in AGENT_SPECS
        )
        _record_assertion(
            assertions,
            "A08",
            "ACT 2",
            "Zero Overwrites across W1..W4 & MultiCursorHub preserves 4/4 colors/names",
            zero_overwrites and profiles_intact,
            "zero_overwrites=true profiles_intact=4/4",
        )

        all_idle_act2 = all(
            str((hub_agents_act2.get(aid) or {}).get("state", "")).lower() == "idle"
            for aid, *_ in AGENT_SPECS
        )
        _record_assertion(
            assertions,
            "A09",
            "ACT 2",
            "MultiCursorHub active cursors return cleanly to idle (4/4)",
            all_idle_act2,
            f"idle=4/4 observed_states={ {k: sorted(v) for k, v in observed_live_states.items()} }",
        )

        # Incremental Diff check (both MCP delta & CLI `cu snapshot --diff`)
        diff_bar = threading.Barrier(5)
        mcp_deltas: list[dict[str, Any] | None] = [None] * 4
        cli_deltas: list[dict[str, Any] | None] = [None] * 4
        cli_delta_ms: list[float] = [0.0] * 4
        diff_errs: list[str] = []

        def _diff_worker(idx: int) -> None:
            aid = AGENT_SPECS[idx][0]
            wid = windows[idx]["window_id"]
            try:
                diff_bar.wait(timeout=10.0)
                t0 = time.perf_counter()
                d = mcp.call_tool(
                    "cu_structured_snapshot",
                    {
                        "window": wid,
                        "agent_id": aid,
                        "incremental": True,
                        "reset_baseline": False,
                        "max_depth": 12,
                        "timeout_ms": 15000,
                    },
                )
                d["_rpc_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                d["_payload_bytes"] = len(json.dumps(d["update"], separators=(",", ":")).encode("utf-8"))
                mcp_deltas[idx] = d

                cli_d, cd_ms = run_cli_json(
                    binary_path,
                    cli_homes[idx],
                    f"vid-cli-{idx}",
                    ["cu", "snapshot", "--window", wid, "--diff", "--timeout-ms", "15000"],
                )
                cli_deltas[idx] = cli_d
                cli_delta_ms[idx] = cd_ms
                diff_bar.wait(timeout=15.0)
            except Exception as exc:
                diff_errs.append(f"diff-{idx}: {exc}")
                try:
                    diff_bar.abort()
                except Exception:
                    pass

        dths = [threading.Thread(target=_diff_worker, args=(i,)) for i in range(4)]
        for th in dths:
            th.start()
        diff_bar.wait(timeout=10.0)
        diff_bar.wait(timeout=15.0)
        for th in dths:
            th.join(timeout=5.0)
        if diff_errs or any(d is None for d in mcp_deltas) or any(cd is None for cd in cli_deltas):
            raise RuntimeError(f"Act 2 diff failed: {diff_errs}")

        mcp_full_bytes = [int(s["_payload_bytes"]) for s in mcp_snaps if s is not None]
        mcp_delta_bytes = [int(d["_payload_bytes"]) for d in mcp_deltas if d is not None]
        mcp_reductions = [
            round((1.0 - (db / max(fb, 1))) * 100.0, 2)
            for fb, db in zip(mcp_full_bytes, mcp_delta_bytes)
        ]

        cli_full_bytes = [int(cs["data"]["payload_bytes"]) for cs in cli_full_snaps if cs is not None]
        cli_delta_bytes = [int(cd["data"]["payload_bytes"]) for cd in cli_deltas if cd is not None]
        cli_reductions = [
            round((1.0 - (db / max(fb, 1))) * 100.0, 2)
            for fb, db in zip(cli_full_bytes, cli_delta_bytes)
        ]

        # Re-query CLI `--diff` once more on unchanged W1 to observe 0-disk-write unchanged delta size
        cli_unchanged_w1, _ = run_cli_json(
            binary_path,
            cli_homes[0],
            "vid-cli-0",
            ["cu", "snapshot", "--window", windows[0]["window_id"], "--diff", "--timeout-ms", "15000"],
        )
        cli_unchanged_bytes = int(cli_unchanged_w1["data"]["payload_bytes"])

        a10_ok = (
            all((d or {}).get("update", {}).get("mode") == "delta" for d in mcp_deltas)
            and all((cd or {}).get("data", {}).get("update", {}).get("mode") == "delta" for cd in cli_deltas)
            and all(pct > 90.0 for pct in mcp_reductions)
            and all(pct > 90.0 for pct in cli_reductions)
        )
        _record_assertion(
            assertions,
            "A10",
            "ACT 2",
            "Incremental diff emits compact delta (>90% payload reduction)",
            a10_ok,
            f"MCP {mcp_full_bytes[0]}B->{mcp_delta_bytes[0]}B (-{mcp_reductions[0]:.1f}%) | CLI {cli_full_bytes[0]}B->{cli_delta_bytes[0]}B (-{cli_reductions[0]:.1f}%, unchanged={cli_unchanged_bytes}B)",
        )

        # -------------------------------------------------------------------
        # ACT 3: Live SCALE-NO-HOL & STALE_REF Safety Guard
        # -------------------------------------------------------------------
        mutex_holder = Win32WindowMutexHolder(tracked_hwnds[0])
        mutex_holder.acquire(timeout=5.0)
        try:
            nohol_bar = threading.Barrier(5)
            nohol_res: list[dict[str, Any] | None] = [None] * 4
            nohol_errs: list[str] = []

            def _nohol_worker(idx: int) -> None:
                aid, aname, _col, _wt, _st = AGENT_SPECS[idx]
                wid = windows[idx]["window_id"]
                try:
                    nohol_bar.wait(timeout=10.0)
                    t0 = time.perf_counter()
                    if idx == 0:
                        raw = mcp.call_tool_raw(
                            "cu_hybrid_act",
                            {
                                "window": wid,
                                "ref_id": val_refs[0],
                                "action": "invoke",
                                "allow_physical_fallback": False,
                                "agent_id": aid,
                                "timeout_ms": 220,
                            },
                        )
                    else:
                        raw = mcp.call_tool_raw(
                            "cu_hybrid_act",
                            {
                                "window": wid,
                                "ref_id": edit_refs[idx],
                                "action": "set_value",
                                "value": f"[{aname}] No-HoL <50ms OK",
                                "allow_physical_fallback": False,
                                "agent_id": aid,
                                "timeout_ms": 5000,
                            },
                        )
                    rpc_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    nohol_res[idx] = {"raw": raw, "rpc_ms": rpc_ms}
                    nohol_bar.wait(timeout=15.0)
                except Exception as exc:
                    nohol_errs.append(f"nohol-{idx}: {exc}")
                    try:
                        nohol_bar.abort()
                    except Exception:
                        pass

            nths = [threading.Thread(target=_nohol_worker, args=(i,)) for i in range(4)]
            for th in nths:
                th.start()
            nohol_bar.wait(timeout=10.0)
            t_nh0 = time.perf_counter()
            nohol_bar.wait(timeout=15.0)
            nohol_wall_ms = round((time.perf_counter() - t_nh0) * 1000.0, 2)
            for th in nths:
                th.join(timeout=5.0)
            if nohol_errs or any(r is None for r in nohol_res):
                raise RuntimeError(f"Act 3 SCALE-NO-HOL failed: {nohol_errs}")
        finally:
            mutex_holder.release()

        captures["act3_nohol"] = [print_window_isolated(h) for h in tracked_hwnds]
        hub_after_nohol = mcp.call_tool("cu_multicursor_hub", {"action": "status"})

        peer_ok_list = []
        peer_lat_list = []
        for idx in (1, 2, 3):
            entry = nohol_res[idx]
            assert entry is not None
            raw = entry["raw"]
            data = (raw.get("structuredContent") or {}).get("data") or {}
            tot_ms = float(data.get("total_ms", 999.0))
            rpc_ms = float(entry["rpc_ms"])
            peer_lat_list.append((idx, tot_ms, rpc_ms))
            peer_ok_list.append(
                not raw.get("isError")
                and data.get("verdict") == "delivered_verified"
                and tot_ms < 50.0
                and rpc_ms < 50.0
            )
        _record_assertion(
            assertions,
            "A11",
            "ACT 3",
            "SCALE-NO-HOL: W2..W4 finish <50 ms in parallel while W1 mutex is held",
            all(peer_ok_list),
            f"3/3 <50ms: W2={peer_lat_list[0][1]:.2f}ms W3={peer_lat_list[1][1]:.2f}ms W4={peer_lat_list[2][1]:.2f}ms",
        )

        w1_entry = nohol_res[0]
        assert w1_entry is not None
        w1_raw = w1_entry["raw"]
        w1_err = (w1_raw.get("structuredContent") or {}).get("error") or {}
        w1_disp = w1_err.get("disposition") or {}
        _record_assertion(
            assertions,
            "A12",
            "ACT 3",
            "Contended W1 returns TIMEOUT + not_delivered/safe disposition",
            bool(w1_raw.get("isError"))
            and w1_err.get("code") == "TIMEOUT"
            and w1_disp.get("delivery") == "not_delivered"
            and w1_disp.get("retry") == "safe",
            f"code={w1_err.get('code')} rpc_ms={w1_entry['rpc_ms']:.2f}ms disp=not_delivered/safe",
        )

        # Part 3B: STALE_REF via BoundsShifted (CLI cu snapshot -> shift W1 -> CLI cu act)
        w1_id = windows[0]["window_id"]
        cli_pre_stale, _ = run_cli_json(
            binary_path,
            cli_homes[0],
            "vid-stale-0",
            ["cu", "snapshot", "--window", w1_id, "--timeout-ms", "15000"],
        )
        stale_edit_ref = _find_control_ref(cli_pre_stale["data"]["controls"], ("textfield", "edit", "textbox"))
        fleet.shift_window(0, 72, 40)
        time.sleep(0.03)
        stale_act_env, stale_cli_ms = run_cli_json(
            binary_path,
            cli_homes[0],
            "vid-stale-0",
            [
                "cu",
                "act",
                "--window",
                w1_id,
                "--ref",
                stale_edit_ref,
                "--action",
                "set-value",
                "--value",
                "MUST_NOT_OVERWRITE",
                "--timeout-ms",
                "5000",
            ],
        )
        captures["act3_stale"] = [print_window_isolated(h) for h in tracked_hwnds]
        fleet.restore_window(0)

        stale_err = stale_act_env.get("error") or {}
        stale_details = stale_err.get("details") or {}
        stale_disp = stale_err.get("disposition") or {}
        _record_assertion(
            assertions,
            "A13",
            "ACT 3",
            "BoundsShifted rejects stale @ref with STALE_REF (bounds_shifted)",
            stale_act_env.get("ok") is False
            and stale_err.get("code") == "STALE_REF"
            and stale_details.get("kind") == "bounds_shifted",
            f"code={stale_err.get('code')} kind={stale_details.get('kind')} shift_px={stale_details.get('center_shift_px')}",
        )

        w1_after_stale = fleet.read_edit(0)
        _record_assertion(
            assertions,
            "A14",
            "ACT 3",
            "Rejected STALE_REF returns not_delivered/safe with Zero Overwrites",
            stale_disp.get("delivery") == "not_delivered"
            and stale_disp.get("retry") == "safe"
            and w1_after_stale.get("edit_text") == "[Alpha QA] Parallel L1 OK",
            "disposition=not_delivered/safe W1_Edit_untouched=true",
        )

        # -------------------------------------------------------------------
        # ACT 4: Clean Teardown & Privacy/Zero-Leak Final Audit
        # -------------------------------------------------------------------
        hub_stop = mcp.call_tool("cu_multicursor_hub", {"action": "stop"})
        hub_started = False
        hub_stopped_ok = hub_stop.get("running") is False and hub_stop.get("stopped") is True

        mcp.close()
        mcp = None
        fleet.close()
        fleet = None

        teardown_deadline = time.perf_counter() + 4.0
        while time.perf_counter() < teardown_deadline:
            if all(not _is_window_alive(h) for h in tracked_hwnds) and all(not _is_pid_alive(p) for p in spawned_pids):
                break
            time.sleep(0.02)

        alive_hwnds = sum(1 for h in tracked_hwnds if _is_window_alive(h))
        leaked_pids = sum(1 for p in spawned_pids if _is_pid_alive(p))
        cursor_after, fg_after = _get_cursor_and_foreground()
        cursor_delta_px = math.hypot(cursor_after[0] - cursor_before[0], cursor_after[1] - cursor_before[1])
        mouse_moved = cursor_delta_px > 0.0
        focus_stolen = fg_after in tracked_hwnds

        _record_assertion(
            assertions,
            "A15",
            "ACT 4",
            "End-of-run cursor_delta_px=0 (mouse_moved=false) & focus preserved",
            not mouse_moved and not focus_stolen,
            f"mouse_moved={str(mouse_moved).lower()} cursor_delta_px={cursor_delta_px:.0f} focus_stolen={str(focus_stolen).lower()}",
        )
        _record_assertion(
            assertions,
            "A16",
            "ACT 4",
            "Hub stopped, 4/4 HWNDs destroyed, leaked_pids=0",
            hub_stopped_ok and alive_hwnds == 0 and leaked_pids == 0,
            f"hub_stopped={str(hub_stopped_ok).lower()} alive_hwnds={alive_hwnds} leaked_pids={leaked_pids}",
        )

        # Build curated public-safe telemetry dictionary
        agents_summary = []
        for idx, (aid, aname, acolor, wtitle, short_tag) in enumerate(AGENT_SPECS):
            hub_nohol = {str(a.get("agent_id")): a for a in (hub_after_nohol.get("active_agents") or [])}
            ag_set = {str(a.get("agent_id")): a for a in (hub_after_set.get("active_agents") or [])}.get(aid, {})
            ag_tog = {str(a.get("agent_id")): a for a in (hub_after_tog.get("active_agents") or [])}.get(aid, {})
            ag_inv = hub_agents_act2.get(aid, {})
            ag_nh = hub_nohol.get(aid, {})

            agents_summary.append(
                {
                    "agent_id": aid,
                    "agent_name": aname,
                    "cursor_color": acolor,
                    "slot": short_tag,
                    "window_title": wtitle,
                    "hwnd": tracked_hwnds[idx],
                    "hwnd_hex": windows[idx]["hwnd_hex"],
                    "tid": windows[idx]["tid"],
                    "control_centers": {k: [round(v[0], 1), round(v[1], 1)] for k, v in control_centers[idx].items()},
                    "act1_snapshot_mcp_ms": float((mcp_snaps[idx] or {})["_rpc_ms"]),
                    "act1_snapshot_cli_ms": cli_full_lat_ms[idx],
                    "act2_set_value_ms": float(set_results[idx]["total_ms"]),
                    "act2_set_value_rpc_ms": float(set_results[idx]["_rpc_ms"]),
                    "act2_toggle_ms": float(tog_results[idx]["total_ms"]),
                    "act2_invoke_ms": float(inv_results[idx]["total_ms"]),
                    "act2_full_bytes": mcp_full_bytes[idx],
                    "act2_delta_bytes": mcp_delta_bytes[idx],
                    "act2_reduction_pct": mcp_reductions[idx],
                    "act2_cli_full_bytes": cli_full_bytes[idx],
                    "act2_cli_delta_bytes": cli_delta_bytes[idx],
                    "act2_cli_reduction_pct": cli_reductions[idx],
                    "act3_nohol_rpc_ms": float((nohol_res[idx] or {})["rpc_ms"]),
                    "act3_nohol_total_ms": (
                        float((((nohol_res[idx] or {})["raw"].get("structuredContent") or {}).get("data") or {}).get("total_ms", 0.0))
                        if idx > 0
                        else None
                    ),
                    "act3_nohol_verdict": (
                        ((((nohol_res[idx] or {})["raw"].get("structuredContent") or {}).get("data") or {}).get("verdict"))
                        if idx > 0
                        else w1_err.get("code")
                    ),
                    "hub_coords_after_set": [round(float(ag_set.get("x", 0.0)), 1), round(float(ag_set.get("y", 0.0)), 1)],
                    "hub_coords_after_toggle": [round(float(ag_tog.get("x", 0.0)), 1), round(float(ag_tog.get("y", 0.0)), 1)],
                    "hub_coords_after_invoke": [round(float(ag_inv.get("x", 0.0)), 1), round(float(ag_inv.get("y", 0.0)), 1)],
                    "hub_coords_after_nohol": [round(float(ag_nh.get("x", 0.0)), 1), round(float(ag_nh.get("y", 0.0)), 1)],
                    "hub_final_state": str(ag_inv.get("state", "idle")).lower(),
                    "observed_states": sorted(observed_live_states[aid]),
                }
            )

        telemetry.update(
            {
                "distinct_hwnds": len(set(tracked_hwnds)),
                "distinct_tids": len(observed_tids),
                "mouse_moved": mouse_moved,
                "cursor_delta_px": round(cursor_delta_px, 2),
                "focus_stolen": focus_stolen,
                "leaked_pids": leaked_pids,
                "alive_hwnds_after_teardown": alive_hwnds,
                "assertions_passed": sum(1 for a in assertions if a["passed"]),
                "assertions_total": len(assertions),
                "assertions": assertions,
                "act1": {
                    "cu_list_windows_ms": disc_mcp_ms,
                    "cu_windows_cli_ms": disc_cli_ms,
                    "parallel_snapshot_wall_ms": act1_snap_wall_ms,
                    "regions_per_window": region_counts[0],
                    "controls_per_window": control_counts[0],
                },
                "act2": {
                    "set_value_wall_ms": set_wall_ms,
                    "toggle_wall_ms": tog_wall_ms,
                    "invoke_wall_ms": inv_wall_ms,
                    "mcp_full_bytes_avg": round(sum(mcp_full_bytes) / 4.0, 1),
                    "mcp_delta_bytes_avg": round(sum(mcp_delta_bytes) / 4.0, 1),
                    "mcp_diff_reduction_pct_avg": round(sum(mcp_reductions) / 4.0, 2),
                    "cli_full_bytes_avg": round(sum(cli_full_bytes) / 4.0, 1),
                    "cli_delta_bytes_avg": round(sum(cli_delta_bytes) / 4.0, 1),
                    "cli_diff_reduction_pct_avg": round(sum(cli_reductions) / 4.0, 2),
                    "cli_unchanged_diff_bytes": cli_unchanged_bytes,
                    "zero_overwrites": zero_overwrites,
                    "profiles_intact": profiles_intact,
                },
                "act3": {
                    "nohol_wall_ms": nohol_wall_ms,
                    "w2_w4_total_ms": [round(x[1], 2) for x in peer_lat_list],
                    "w2_w4_rpc_ms": [round(x[2], 2) for x in peer_lat_list],
                    "w1_timeout_code": w1_err.get("code"),
                    "w1_timeout_rpc_ms": w1_entry["rpc_ms"],
                    "w1_timeout_disposition": w1_disp,
                    "stale_ref_code": stale_err.get("code"),
                    "stale_ref_kind": stale_details.get("kind"),
                    "stale_ref_center_shift_px": stale_details.get("center_shift_px"),
                    "stale_ref_disposition": stale_disp,
                    "stale_ref_cli_ms": stale_cli_ms,
                },
                "agents": agents_summary,
            }
        )
        telemetry = sanitize_nested(telemetry)
        assert_privacy_clean_text(json.dumps(telemetry), "telemetry payload")
    finally:
        if mcp is not None:
            if hub_started:
                try:
                    mcp.call_tool("cu_multicursor_hub", {"action": "stop"}, timeout=2.0)
                except Exception:
                    pass
            mcp.close()
        if fleet is not None:
            fleet.close()
        shutil.rmtree(scratch_root, ignore_errors=True)

    return LiveTestRun(captures=captures, telemetry=telemetry, assertions=assertions)


# ---------------------------------------------------------------------------
# Video Frame Renderer (1280x720 @ 24 fps) + FFmpeg Streaming MP4 & 2-Pass GIF
# ---------------------------------------------------------------------------


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: list[Path] = []
    if sys.platform == "win32":
        fonts_dir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Fonts"
        if mono:
            candidates.append(fonts_dir / ("consolab.ttf" if bold else "consola.ttf"))
        else:
            candidates.append(fonts_dir / ("segoeuib.ttf" if bold else "segoeui.ttf"))
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _lerp(a: float, b: float, t: float) -> float:
    t = max(0.0, min(1.0, t))
    eased = t * t * (3.0 - 2.0 * t)
    return a + (b - a) * eased


def _draw_cursor_overlay(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    color_hex: str,
    label: str,
    state: str,
    frame_idx: int,
    clip_bounds: tuple[int, int, int, int],
    font_pill: ImageFont.ImageFont,
) -> None:
    rgb = _hex_to_rgb(color_hex)
    cx = int(round(max(clip_bounds[0] + 6, min(clip_bounds[2] - 18, x))))
    cy = int(round(max(clip_bounds[1] + 6, min(clip_bounds[3] - 26, y))))

    # Animated ripple for clicking or glow for typing
    if state == "clicking":
        phase = (frame_idx % 10) / 10.0
        rad = int(8 + phase * 14)
        draw.ellipse([(cx - rad, cy - rad), (cx + rad, cy + rad)], outline=rgb, width=2)
    elif state == "typing":
        if (frame_idx // 4) % 2 == 0:
            draw.rectangle([(cx + 12, cy - 3), (cx + 15, cy + 12)], fill=rgb)
    elif state == "locked":
        draw.ellipse([(cx - 11, cy - 11), (cx + 11, cy + 11)], outline=(239, 68, 68), width=2)

    # Classic crisp pointer arrow polygon with dark + white dual border for high visibility
    arrow = [
        (cx, cy),
        (cx, cy + 19),
        (cx + 5, cy + 14),
        (cx + 9, cy + 22),
        (cx + 12, cy + 20),
        (cx + 8, cy + 12),
        (cx + 14, cy + 12),
    ]
    draw.polygon([(px + 1, py + 1) for px, py in arrow], fill=(15, 23, 42))
    draw.polygon(arrow, fill=rgb, outline=(15, 23, 42))

    # High-contrast agent pill badge clamped within viewport bounds
    pill_txt = f"{label} · {state}"
    bb = draw.textbbox((0, 0), pill_txt, font=font_pill)
    pw = (bb[2] - bb[0]) + 16
    ph = 20
    px0 = min(cx + 13, clip_bounds[2] - pw - 4)
    py0 = min(cy + 14, clip_bounds[3] - ph - 4)
    px0 = max(clip_bounds[0] + 4, px0)
    py0 = max(clip_bounds[1] + 4, py0)

    draw.rounded_rectangle(
        [(px0, py0), (px0 + pw, py0 + ph)],
        radius=5,
        fill=(15, 23, 42),
        outline=rgb,
        width=2,
    )
    draw.rectangle([(px0 + 2, py0 + 2), (px0 + 6, py0 + ph - 2)], fill=rgb)
    draw.text((px0 + 10, py0 + 3), pill_txt, fill=(248, 250, 252), font=font_pill)


def _act_for_frame(frame_idx: int) -> tuple[str, str, tuple[int, int, int]]:
    for start, end, act_id, title, color in ACT_BOUNDS:
        if start <= frame_idx < end:
            return act_id, title, color
    return ACT_BOUNDS[-1][2], ACT_BOUNDS[-1][3], ACT_BOUNDS[-1][4]


def _frame_milestone_state(frame_idx: int, run: LiveTestRun) -> dict[str, Any]:
    """Map frame index (0..479) onto verified live run phases, real captures, and real telemetry."""
    t = run.telemetry
    agents = t["agents"]
    a1 = t["act1"]
    a2 = t["act2"]
    a3 = t["act3"]

    def interp_pos(idx: int, k_from: str, k_to: str, frac: float) -> tuple[float, float]:
        c0 = agents[idx]["control_centers"][k_from]
        c1 = agents[idx]["control_centers"][k_to]
        return _lerp(c0[0], c1[0], frac), _lerp(c0[1], c1[1], frac)

    # Determine phase, assertion count, per-window capture set, cursor states, and log lines
    if frame_idx < 36:
        # Act 1a: Discovery & Multi-TID STA verification
        pass_count = 2 if frame_idx >= 18 else 1
        caps = run.captures["act1"]
        states = ["idle"] * 4
        coords = [(agents[i]["control_centers"]["edit"][0] - 40, agents[i]["control_centers"]["edit"][1] - 35) for i in range(4)]
        badges = ["STA OK" if frame_idx >= 12 else "DISCOVER"] * 4
        footers = [f"HWND {agents[i]['hwnd_hex']} | TID {agents[i]['tid']} | SW_SHOWNOACTIVATE" for i in range(4)]
        logs = [
            f'> cu_list_windows -> 4 windows ({a1["cu_list_windows_ms"]:.1f} ms)',
            f'> DistinctHWNDs=4 DistinctTIDs=4 mouse_moved=false',
            f'> cu_multicursor_hub start (enable_overlay=false)',
        ]
    elif frame_idx < 108:
        # Act 1b: Hub Registration + 4x Parallel cu_structured_snapshot
        pass_count = 4 if frame_idx >= 78 else 3
        caps = run.captures["act1"]
        frac = (frame_idx - 36) / 72.0
        states = ["idle"] * 4
        coords = [
            (
                _lerp(agents[i]["control_centers"]["edit"][0] - 40, agents[i]["control_centers"]["edit"][0], frac),
                _lerp(agents[i]["control_centers"]["edit"][1] - 35, agents[i]["control_centers"]["edit"][1], frac),
            )
            for i in range(4)
        ]
        badges = ["SNAP OK" if frame_idx >= 68 else "SNAP..."] * 4
        footers = [
            f"Snap {agents[i]['act1_snapshot_mcp_ms']:.1f}ms | {a1['regions_per_window']} reg / {a1['controls_per_window']} ctrl | @s:eN"
            for i in range(4)
        ]
        logs = [
            f'> register_agent 4/4 (#FF6B6B #4ECDC4 #FFE66D #A8E6CF)',
            f'> 4x cu_structured_snapshot wall={a1["parallel_snapshot_wall_ms"]:.1f} ms',
            f'> complete=true thin_tree=false ({a1["regions_per_window"]} regions)',
            f'> CLI cu snapshot --diff baseline primed (4/4)',
        ]
    elif frame_idx < 156:
        # Act 2a: Simultaneous SetValue (`typing`)
        pass_count = 5 if frame_idx >= 134 else 4
        caps = run.captures["act2_set"] if frame_idx >= 124 else run.captures["act1"]
        states = ["typing" if frame_idx < 146 else "idle"] * 4
        coords = [tuple(agents[i]["hub_coords_after_set"]) for i in range(4)]
        badges = ["TYPING" if frame_idx < 146 else "VERIFIED"] * 4
        footers = [f"SetValue | {agents[i]['act2_set_value_ms']:.2f}ms | delivered_verified" for i in range(4)]
        logs = [
            f'> 4x cu_hybrid_act set_value (allow_physical=false)',
            f'> Hub state: typing -> idle | cursor_updated=true',
            f'> 4/4 verdict="delivered_verified" (wall {a2["set_value_wall_ms"]:.1f}ms)',
        ]
    elif frame_idx < 198:
        # Act 2b: Simultaneous Toggle (`clicking`)
        pass_count = 6 if frame_idx >= 180 else 5
        caps = run.captures["act2_toggle"] if frame_idx >= 172 else run.captures["act2_set"]
        frac = min(1.0, (frame_idx - 156) / 16.0)
        coords = [interp_pos(i, "edit", "toggle", frac) for i in range(4)]
        states = ["clicking" if 166 <= frame_idx < 188 else "idle"] * 4
        badges = ["CLICKING" if frame_idx < 188 else "TOGGLED"] * 4
        footers = [f"Toggle Auto-Verify | {agents[i]['act2_toggle_ms']:.2f}ms | verified" for i in range(4)]
        logs = [
            f'> 4x cu_hybrid_act set_value -> 4/4 delivered_verified',
            f'> 4x cu_hybrid_act toggle (Auto-Verify=true)',
            f'> Hub state: clicking -> idle (wall {a2["toggle_wall_ms"]:.1f}ms)',
        ]
    elif frame_idx < 252:
        # Act 2c: Simultaneous Invoke (`Save`) + Incremental Diff (`>90%`)
        if frame_idx >= 234:
            pass_count = 10
        elif frame_idx >= 224:
            pass_count = 9
        elif frame_idx >= 216:
            pass_count = 8
        elif frame_idx >= 208:
            pass_count = 7
        else:
            pass_count = 6
        caps = run.captures["act2_invoke"] if frame_idx >= 212 else run.captures["act2_toggle"]
        frac = min(1.0, (frame_idx - 198) / 14.0)
        coords = [interp_pos(i, "toggle", "save", frac) for i in range(4)]
        states = ["clicking" if 208 <= frame_idx < 224 else "idle"] * 4
        badges = ["DIFF -92%+" if frame_idx >= 228 else "SAVE (1)"] * 4
        footers = [
            f"Save#1 {agents[i]['act2_invoke_ms']:.2f}ms | Diff -{agents[i]['act2_reduction_pct']:.1f}%"
            for i in range(4)
        ]
        logs = [
            f'> 4x Invoke Save -> 4/4 delivered_verified ({a2["invoke_wall_ms"]:.1f}ms)',
            f'> Zero Overwrites | 4/4 colors intact | state=idle',
            f'> snapshot --diff mode="delta" (-{a2["mcp_diff_reduction_pct_avg"]:.1f}% MCP)',
            f'> CLI --diff -{a2["cli_diff_reduction_pct_avg"]:.1f}% (unchanged {a2["cli_unchanged_diff_bytes"]}B)',
        ]
    elif frame_idx < 324:
        # Act 3a: Live SCALE-NO-HOL (`W1` mutex held -> `TIMEOUT`, `W2..W4` `< 50 ms`)
        if frame_idx >= 304:
            pass_count = 12
        elif frame_idx >= 286:
            pass_count = 11
        else:
            pass_count = 10
        caps = run.captures["act3_nohol"] if frame_idx >= 278 else run.captures["act2_invoke"]
        frac = min(1.0, (frame_idx - 252) / 20.0)
        coords = [
            interp_pos(0, "save", "validate", frac),
            interp_pos(1, "save", "edit", frac),
            interp_pos(2, "save", "edit", frac),
            interp_pos(3, "save", "edit", frac),
        ]
        states = [
            "locked" if frame_idx < 312 else "idle",
            "typing" if 272 <= frame_idx < 292 else "idle",
            "typing" if 272 <= frame_idx < 292 else "idle",
            "typing" if 272 <= frame_idx < 292 else "idle",
        ]
        badges = ["TIMEOUT" if frame_idx >= 294 else "MUTEX LOCK", "<50ms OK", "<50ms OK", "<50ms OK"]
        footers = [
            f'W1 LOCKED -> "TIMEOUT" ({a3["w1_timeout_rpc_ms"]:.1f}ms) not_delivered/safe',
            f'No-HoL W2: {a3["w2_w4_total_ms"][0]:.2f}ms (<50ms) delivered_verified',
            f'No-HoL W3: {a3["w2_w4_total_ms"][1]:.2f}ms (<50ms) delivered_verified',
            f'No-HoL W4: {a3["w2_w4_total_ms"][2]:.2f}ms (<50ms) delivered_verified',
        ]
        logs = [
            f'> Hold WindowActionMutex(W1); fire W1..W4 parallel',
            f'> W2..W4: 3/3 <50ms ({", ".join(f"{x:.1f}ms" for x in a3["w2_w4_total_ms"])})',
            f'> W1 code="TIMEOUT" ({a3["w1_timeout_rpc_ms"]:.1f}ms) -> ZERO HoL block',
            f'> disposition: {{"delivery":"not_delivered","retry":"safe"}}',
        ]
    elif frame_idx < 384:
        # Act 3b: BoundsShifted -> STALE_REF Safety Guard
        pass_count = 14 if frame_idx >= 360 else 13
        caps = run.captures["act3_stale"] if frame_idx >= 342 else run.captures["act3_nohol"]
        coords = [
            tuple(agents[0]["control_centers"]["edit"]),
            tuple(agents[1]["hub_coords_after_nohol"]),
            tuple(agents[2]["hub_coords_after_nohol"]),
            tuple(agents[3]["hub_coords_after_nohol"]),
        ]
        states = ["idle", "idle", "idle", "idle"]
        badges = ["STALE_REF", "PASS", "PASS", "PASS"]
        footers = [
            f'Shift +72,+40px -> "STALE_REF" ({a3["stale_ref_kind"]}) | safe',
            f'W2 intact | {a3["w2_w4_total_ms"][0]:.2f}ms | delivered_verified',
            f'W3 intact | {a3["w2_w4_total_ms"][1]:.2f}ms | delivered_verified',
            f'W4 intact | {a3["w2_w4_total_ms"][2]:.2f}ms | delivered_verified',
        ]
        logs = [
            f'> Shift W1 headless (+72,+40 px) -> cu act stale @ref',
            f'> error.code="STALE_REF" kind="{a3["stale_ref_kind"]}"',
            f'> center_shift={a3["stale_ref_center_shift_px"]:.1f}px (>12px tol)',
            f'> disposition: not_delivered/safe | Zero Overwrites',
        ]
    else:
        # Act 4: Summary & Clean Teardown (16/16 PASS)
        pass_count = 16 if frame_idx >= 404 else 15
        caps = run.captures["act3_nohol"]
        coords = [
            tuple(agents[0]["hub_coords_after_invoke"]),
            tuple(agents[1]["hub_coords_after_nohol"]),
            tuple(agents[2]["hub_coords_after_nohol"]),
            tuple(agents[3]["hub_coords_after_nohol"]),
        ]
        states = ["idle", "idle", "idle", "idle"]
        badges = ["16/16 PASS", "16/16 PASS", "16/16 PASS", "16/16 PASS"]
        footers = [
            f'W1 Clean | Diff -{agents[0]["act2_reduction_pct"]:.1f}% | leaked_pids=0',
            f'W2 Clean | No-HoL {a3["w2_w4_total_ms"][0]:.2f}ms | leaked_pids=0',
            f'W3 Clean | No-HoL {a3["w2_w4_total_ms"][1]:.2f}ms | leaked_pids=0',
            f'W4 Clean | No-HoL {a3["w2_w4_total_ms"][2]:.2f}ms | leaked_pids=0',
        ]
        logs = [
            f'> cu_multicursor_hub stop | close MCP & 4 STA HWNDs',
            f'> IsWindow(W1..W4)=0 | leaked_pids={t["leaked_pids"]} | Zero Overwrites',
            f'> mouse_moved={str(t["mouse_moved"]).lower()} | focus_stolen={str(t["focus_stolen"]).lower()}',
            f'> FINAL: 16/16 Assertions PASS · Headless Verified',
        ]

    return {
        "pass_count": pass_count,
        "captures": caps,
        "coords": coords,
        "states": states,
        "badges": badges,
        "footers": footers,
        "logs": logs,
    }


def compose_video_frame(
    frame_idx: int,
    run: LiveTestRun,
    fonts: dict[str, ImageFont.ImageFont],
) -> Image.Image:
    act_id, act_title, act_rgb = _act_for_frame(frame_idx)
    state = _frame_milestone_state(frame_idx, run)
    t = run.telemetry
    agents = t["agents"]
    a1, a2, a3 = t["act1"], t["act2"], t["act3"]

    canvas = Image.new("RGB", (VIDEO_WIDTH, VIDEO_HEIGHT), (11, 17, 32))
    draw = ImageDraw.Draw(canvas)

    # Top Header Bar (0..64)
    draw.rectangle([(0, 0), (VIDEO_WIDTH, 64)], fill=(15, 23, 42))
    draw.line([(0, 64), (VIDEO_WIDTH, 64)], fill=(30, 41, 59), width=2)
    draw.text(
        (18, 9),
        "computer-use · Live 4-Agent Parallel Automated Test",
        fill=(248, 250, 252),
        font=fonts["title"],
    )
    draw.text(
        (18, 38),
        "Headless Multi-TID Win32 (SW_SHOWNOACTIVATE) · PrintWindow · Layer-1 UIA · allow_physical_fallback=false",
        fill=(148, 163, 184),
        font=fonts["sub"],
    )

    # Top-right Status Pills (right-aligned cleanly)
    pills = [
        (f"mouse_moved: false (0px)", (6, 78, 59), (16, 185, 129), (167, 243, 208)),
        (
            f"Assertions: {state['pass_count']}/16 PASS",
            (6, 78, 59) if state["pass_count"] == 16 else (30, 58, 138),
            (52, 211, 153) if state["pass_count"] == 16 else (96, 165, 250),
            (240, 253, 244),
        ),
        (f"{act_id}", (30, 41, 59), act_rgb, act_rgb),
    ]
    rx = VIDEO_WIDTH - 16
    for p_txt, p_bg, p_bd, p_fg in pills:
        bb = draw.textbbox((0, 0), p_txt, font=fonts["pill"])
        pw = (bb[2] - bb[0]) + 22
        px0 = rx - pw
        draw.rounded_rectangle([(px0, 15), (rx, 49)], radius=7, fill=p_bg, outline=p_bd, width=2)
        draw.text((px0 + 11, 23), p_txt, fill=p_fg, font=fonts["pill"])
        rx = px0 - 10

    # Left 2x2 Grid of Real PrintWindow Captures + Overlaid MultiCursorHub Cursors
    grid_x0, grid_y0 = 14, 74
    gap_x, gap_y = 14, 12
    card_w, card_h = 394, 310

    for idx in range(4):
        ag = agents[idx]
        accent = _hex_to_rgb(ag["cursor_color"])
        cap: CapturedWindow = state["captures"][idx]
        badge = state["badges"][idx]
        col = idx % 2
        row = idx // 2
        cx0 = grid_x0 + col * (card_w + gap_x)
        cy0 = grid_y0 + row * (card_h + gap_y)
        cx1 = cx0 + card_w
        cy1 = cy0 + card_h

        border_col = accent if state["states"][idx] in ("typing", "clicking") else (239, 68, 68) if badge in ("MUTEX LOCK", "TIMEOUT", "STALE_REF") else (51, 65, 85)
        draw.rounded_rectangle([(cx0, cy0), (cx1, cy1)], radius=9, fill=(17, 24, 39), outline=border_col, width=2)
        draw.rectangle([(cx0 + 2, cy0 + 2), (cx1 - 2, cy0 + 6)], fill=accent)

        # Card Header
        draw.ellipse([(cx0 + 10, cy0 + 13), (cx0 + 22, cy0 + 25)], fill=accent)
        hdr_txt = f"{ag['agent_name']} ({ag['cursor_color']}) · {ag['slot']} TID {ag['tid']}"
        draw.text((cx0 + 28, cy0 + 11), hdr_txt, fill=(248, 250, 252), font=fonts["card_hdr"])

        is_warn = badge in ("MUTEX LOCK", "TIMEOUT", "STALE_REF")
        b_bg = (127, 29, 29) if is_warn else (6, 78, 59)
        b_fg = (254, 202, 202) if is_warn else (167, 243, 208)
        b_bd = (239, 68, 68) if is_warn else (16, 185, 129)
        bb = draw.textbbox((0, 0), badge, font=fonts["badge"])
        bw = (bb[2] - bb[0]) + 14
        draw.rounded_rectangle([(cx1 - bw - 8, cy0 + 10), (cx1 - 8, cy0 + 30)], radius=5, fill=b_bg, outline=b_bd, width=1)
        draw.text((cx1 - bw - 1, cy0 + 13), badge, fill=b_fg, font=fonts["badge"])

        # Viewport for PrintWindow image
        vp_x0 = cx0 + 8
        vp_y0 = cy0 + 35
        vp_w = card_w - 16
        vp_h = 244

        scale = min(vp_w / cap.width, vp_h / cap.height)
        nw = max(1, int(round(cap.width * scale)))
        nh = max(1, int(round(cap.height * scale)))
        resized = cap.image.resize((nw, nh), Image.Resampling.LANCZOS)
        px = vp_x0 + (vp_w - nw) // 2
        py = vp_y0 + (vp_h - nh) // 2
        canvas.paste(resized, (px, py))
        draw.rectangle([(px - 1, py - 1), (px + nw, py + nh)], outline=(51, 65, 85), width=1)

        # Map real screen coordinates onto PrintWindow bitmap + draw colored MultiCursorHub cursor
        sx, sy = state["coords"][idx]
        vx = px + (sx - cap.screen_left) * scale
        vy = py + (sy - cap.screen_top) * scale
        _draw_cursor_overlay(
            draw=draw,
            x=vx,
            y=vy,
            color_hex=ag["cursor_color"],
            label=ag["agent_name"],
            state=state["states"][idx],
            frame_idx=frame_idx,
            clip_bounds=(px, py, px + nw, py + nh),
            font_pill=fonts["cursor_pill"],
        )

        # Card Footer
        draw.line([(cx0 + 8, cy1 - 26), (cx1 - 8, cy1 - 26)], fill=(30, 41, 59), width=1)
        foot_col = (252, 165, 165) if is_warn else (147, 197, 253)
        draw.text((cx0 + 10, cy1 - 21), state["footers"][idx], fill=foot_col, font=fonts["mono_sm"])

    # Right Telemetry & Verdict Panel (826..1266, 74..706)
    rx0, ry0, rx1, ry1 = 826, 74, 1266, 706
    draw.rounded_rectangle([(rx0, ry0), (rx1, ry1)], radius=9, fill=(15, 23, 42), outline=(51, 65, 85), width=2)

    # Panel Title
    draw.text((rx0 + 14, ry0 + 10), f"{act_id} · {act_title}", fill=act_rgb, font=fonts["panel_hdr"])
    draw.line([(rx0 + 12, ry0 + 36), (rx1 - 12, ry0 + 36)], fill=(51, 65, 85), width=1)

    # Section 1: MultiCursorHub Live Agent State Table
    draw.text((rx0 + 14, ry0 + 44), "MultiCursorHub Telemetry (4 Concurrent Agents)", fill=(148, 163, 184), font=fonts["sub_bold"])
    tbl_y = ry0 + 68
    cols = [rx0 + 14, rx0 + 144, rx0 + 232, rx0 + 318]
    for col_x, h_txt in zip(cols, ("Agent", "State", "L1 Act ms", "Diff %")):
        draw.text((col_x, tbl_y), h_txt, fill=(100, 116, 139), font=fonts["mono_sm"])
    draw.line([(rx0 + 12, tbl_y + 18), (rx1 - 12, tbl_y + 18)], fill=(30, 41, 59), width=1)

    for idx in range(4):
        ag = agents[idx]
        accent = _hex_to_rgb(ag["cursor_color"])
        row_y = tbl_y + 24 + idx * 27
        if idx % 2 == 1:
            draw.rounded_rectangle([(rx0 + 10, row_y - 3), (rx1 - 10, row_y + 20)], radius=4, fill=(22, 32, 52))
        draw.ellipse([(cols[0], row_y + 3), (cols[0] + 10, row_y + 13)], fill=accent)
        draw.text((cols[0] + 16, row_y), ag["agent_name"], fill=(248, 250, 252), font=fonts["mono_md"])

        st_str = state["states"][idx]
        st_col = (251, 191, 36) if st_str in ("typing", "clicking") else (248, 113, 113) if st_str == "locked" else (52, 211, 153)
        draw.text((cols[1], row_y), st_str, fill=st_col, font=fonts["mono_md_bold"])

        lat_str = f"{ag['act2_set_value_ms']:.2f} ms" if frame_idx >= 124 else f"{ag['act1_snapshot_mcp_ms']:.1f} ms"
        draw.text((cols[2], row_y), lat_str, fill=(226, 232, 240), font=fonts["mono_md"])

        diff_str = f"-{ag['act2_reduction_pct']:.1f}%" if frame_idx >= 224 else "primed"
        draw.text((cols[3], row_y), diff_str, fill=(147, 197, 253), font=fonts["mono_md"])

    # Section 2: 4-Act Measured Scorecard
    sec2_y = ry0 + 206
    draw.line([(rx0 + 12, sec2_y), (rx1 - 12, sec2_y)], fill=(51, 65, 85), width=1)
    draw.text((rx0 + 14, sec2_y + 8), "Measured Verification Scorecard (Acts 1-4)", fill=(148, 163, 184), font=fonts["sub_bold"])

    score_rows = [
        (
            "ACT 1",
            f"4x Snap {a1['parallel_snapshot_wall_ms']:.1f}ms | DistinctTIDs={t['distinct_tids']}",
            "Discovering 4 STA windows + parallel snapshot...",
            frame_idx >= 68,
            frame_idx < 108,
        ),
        (
            "ACT 2",
            f"4/4 verified | Diff -{a2['mcp_diff_reduction_pct_avg']:.1f}% (CLI -{a2['cli_diff_reduction_pct_avg']:.1f}%)",
            "Executing 4-agent parallel Layer-1 + --diff..." if 108 <= frame_idx < 224 else "Pending Act 2...",
            frame_idx >= 224,
            108 <= frame_idx < 252,
        ),
        (
            "ACT 3",
            f"W2..4 <50ms ({max(a3['w2_w4_total_ms']):.1f}ms) | W1 TIMEOUT | STALE_REF",
            "Testing WindowActionMutex + BoundsShifted..." if 252 <= frame_idx < 360 else "Pending Act 3...",
            frame_idx >= 360,
            252 <= frame_idx < 384,
        ),
        (
            "ACT 4",
            f"16/16 PASS | Zero Overwrites | leaked_pids={t['leaked_pids']}",
            "Stopping Hub & verifying clean teardown..." if frame_idx >= 384 else "Pending Act 4...",
            frame_idx >= 404,
            frame_idx >= 384,
        ),
    ]
    for idx, (s_act, done_txt, wait_txt, done, active) in enumerate(score_rows):
        sy = sec2_y + 34 + idx * 36
        bg = (6, 78, 59) if done else (30, 58, 138) if active else (24, 33, 50)
        bd = (16, 185, 129) if done else (96, 165, 250) if active else (51, 65, 85)
        draw.rounded_rectangle([(rx0 + 12, sy), (rx1 - 12, sy + 29)], radius=6, fill=bg, outline=bd, width=1)
        tag = f"{s_act} {'PASS' if done else 'RUN' if active else '...'}"
        draw.text((rx0 + 20, sy + 7), tag, fill=(167, 243, 208) if done else (191, 219, 254) if active else (100, 116, 139), font=fonts["mono_sm_bold"])
        row_txt = done_txt if done else wait_txt
        draw.text((rx0 + 102, sy + 7), row_txt, fill=(248, 250, 252) if done else (203, 213, 225) if active else (100, 116, 139), font=fonts["mono_sm"])

    # Section 3: Live JSON Verdict Stream
    sec3_y = sec2_y + 188
    draw.line([(rx0 + 12, sec3_y), (rx1 - 12, sec3_y)], fill=(51, 65, 85), width=1)
    draw.text((rx0 + 14, sec3_y + 8), "Live JSON Verdict & Telemetry Log", fill=(148, 163, 184), font=fonts["sub_bold"])
    draw.rounded_rectangle([(rx0 + 12, sec3_y + 32), (rx1 - 12, ry1 - 14)], radius=7, fill=(2, 6, 23), outline=(30, 41, 59), width=1)

    for i, log_line in enumerate(state["logs"][:6]):
        ly = sec3_y + 44 + i * 26
        if "TIMEOUT" in log_line or "STALE_REF" in log_line or "not_delivered" in log_line:
            lcol = (252, 211, 77)
        elif "PASS" in log_line or "delivered_verified" in log_line or "Zero Overwrites" in log_line:
            lcol = (110, 231, 183)
        else:
            lcol = (203, 213, 225)
        draw.text((rx0 + 20, ly), log_line[:62], fill=lcol, font=fonts["mono_sm"])

    # Bottom Status Footer inside right panel
    draw.text(
        (rx0 + 20, ry1 - 36),
        f"Binary: {t['binary_name']} | frame {frame_idx + 1}/{TOTAL_FRAMES} ({frame_idx / VIDEO_FPS:.1f}s)",
        fill=(100, 116, 139),
        font=fonts["mono_sm"],
    )
    return canvas


def _find_ffmpeg_binary(explicit: Path | None) -> Path:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    env_bin = os.environ.get("FFMPEG_BINARY")
    if env_bin:
        candidates.append(Path(env_bin))
    which_bin = shutil.which("ffmpeg")
    if which_bin:
        candidates.append(Path(which_bin))
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        winget_links = Path(local_app) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        candidates.append(winget_links)
        winget_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            for match in winget_pkgs.glob("Gyan.FFmpeg*/*/bin/ffmpeg.exe"):
                candidates.append(match)
            for match in winget_pkgs.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
                candidates.append(match)
    for c in candidates:
        if c.is_file():
            return c
    raise FileNotFoundError("ffmpeg executable not found; pass --ffmpeg-bin or add ffmpeg to PATH")


def render_and_encode_media(
    run: LiveTestRun,
    ffmpeg_bin: Path,
    mp4_out: Path,
    gif_out: Path,
) -> dict[str, Any]:
    mp4_out.parent.mkdir(parents=True, exist_ok=True)
    gif_out.parent.mkdir(parents=True, exist_ok=True)

    fonts = {
        "title": _load_font(19, bold=True),
        "sub": _load_font(12, bold=False),
        "pill": _load_font(13, bold=True),
        "card_hdr": _load_font(13, bold=True),
        "badge": _load_font(11, bold=True),
        "cursor_pill": _load_font(11, bold=True),
        "panel_hdr": _load_font(15, bold=True),
        "sub_bold": _load_font(13, bold=True),
        "mono_sm": _load_font(11, bold=False, mono=True),
        "mono_sm_bold": _load_font(11, bold=True, mono=True),
        "mono_md": _load_font(12, bold=False, mono=True),
        "mono_md_bold": _load_font(12, bold=True, mono=True),
    }

    mp4_cmd = [
        str(ffmpeg_bin),
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{VIDEO_WIDTH}x{VIDEO_HEIGHT}",
        "-r",
        str(VIDEO_FPS),
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-preset",
        "slow",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-tag:v",
        "avc1",
        "-movflags",
        "+faststart",
        "-metadata",
        "comment=computer-use headless parallel verification",
        str(mp4_out),
    ]
    proc = subprocess.Popen(mp4_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for idx in range(TOTAL_FRAMES):
            img = compose_video_frame(idx, run, fonts)
            proc.stdin.write(img.tobytes())
        proc.stdin.close()
    finally:
        stderr_mp4 = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg MP4 encoding failed (rc={rc}): {stderr_mp4}")

    mp4_size = mp4_out.stat().st_size
    if mp4_size > MAX_MP4_BYTES:
        raise RuntimeError(f"MP4 exceeds max budget ({mp4_size} > {MAX_MP4_BYTES} bytes)")

    # 2-Pass Palettegen + Paletteuse GIF encode (960x540, 12 fps, loop 0, < 4.5 MB)
    with tempfile.TemporaryDirectory(prefix="cu_gif_pal_") as pal_dir:
        pal_path = Path(pal_dir) / "palette.png"
        attempts = [
            ("192", "bayer:bayer_scale=5:diff_mode=rectangle"),
            ("128", "bayer:bayer_scale=3:diff_mode=rectangle"),
            ("96", "none:diff_mode=rectangle"),
        ]
        gif_size = MAX_GIF_BYTES + 1
        for max_colors, dither_opt in attempts:
            subprocess.run(
                [
                    str(ffmpeg_bin),
                    "-y",
                    "-i",
                    str(mp4_out),
                    "-vf",
                    f"fps={GIF_FPS},scale={GIF_WIDTH}:{GIF_HEIGHT}:flags=lanczos,palettegen=max_colors={max_colors}:stats_mode=diff",
                    str(pal_path),
                ],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    str(ffmpeg_bin),
                    "-y",
                    "-i",
                    str(mp4_out),
                    "-i",
                    str(pal_path),
                    "-lavfi",
                    f"fps={GIF_FPS},scale={GIF_WIDTH}:{GIF_HEIGHT}:flags=lanczos[x];[x][1:v]paletteuse=dither={dither_opt}",
                    "-loop",
                    "0",
                    str(gif_out),
                ],
                check=True,
                capture_output=True,
            )
            gif_size = gif_out.stat().st_size
            if gif_size < MAX_GIF_BYTES:
                break

        if gif_size >= MAX_GIF_BYTES:
            raise RuntimeError(f"GIF exceeds 4.5 MB ceiling ({gif_size} >= {MAX_GIF_BYTES} bytes)")

    return {
        "mp4_bytes": mp4_size,
        "mp4_sha256": hashlib.sha256(mp4_out.read_bytes()).hexdigest(),
        "gif_bytes": gif_size,
        "gif_sha256": hashlib.sha256(gif_out.read_bytes()).hexdigest(),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run live 4-agent headless parallel test and encode MP4 + GIF evidence."
    )
    parser.add_argument("--bin", dest="bin_path", type=Path, default=None, help="Path to agent-desktop(.exe)")
    parser.add_argument("--ffmpeg-bin", type=Path, default=None, help="Path to ffmpeg(.exe)")
    parser.add_argument(
        "--mp4-out",
        type=Path,
        default=Path("docs/videos/computer-use-parallel-test.mp4"),
        help="Output MP4 path (default: docs/videos/computer-use-parallel-test.mp4)",
    )
    parser.add_argument(
        "--gif-out",
        type=Path,
        default=Path("docs/assets/parallel-multi-agent-test-demo.gif"),
        help="Output GIF path (default: docs/assets/parallel-multi-agent-test-demo.gif)",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="Optional telemetry JSON output path",
    )
    parser.add_argument("--_internal-win32-host", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--_count", type=int, default=4, help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args._internal_win32_host:
        return _run_internal_win32_host(args._count)

    repo_root = Path(__file__).resolve().parent.parent
    exe_name = "agent-desktop.exe" if os.name == "nt" else "agent-desktop"
    env_bin = os.environ.get("AGENT_DESKTOP_BIN")
    bin_path = args.bin_path or (Path(env_bin) if env_bin else (repo_root / "target" / "release" / exe_name))
    ffmpeg_bin = _find_ffmpeg_binary(args.ffmpeg_bin)

    mp4_out = args.mp4_out if args.mp4_out.is_absolute() else (repo_root / args.mp4_out)
    gif_out = args.gif_out if args.gif_out.is_absolute() else (repo_root / args.gif_out)

    print("[1/3] Running live 4-agent headless parallel test suite...", flush=True)
    run = execute_live_parallel_suite(bin_path)

    print("[2/3] Rendering 1280x720@24fps MP4 & 2-pass 960x540@12fps GIF...", flush=True)
    media_meta = render_and_encode_media(run, ffmpeg_bin, mp4_out, gif_out)

    run.telemetry["media"] = {
        "mp4_rel": "docs/videos/computer-use-parallel-test.mp4",
        "gif_rel": "docs/assets/parallel-multi-agent-test-demo.gif",
        **media_meta,
    }
    clean_json_text = json.dumps(sanitize_nested(run.telemetry), indent=2) + "\n"
    assert_privacy_clean_text(clean_json_text, "final telemetry JSON")

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(clean_json_text, encoding="utf-8")

    print(
        f"[3/3] PASS {run.telemetry['assertions_passed']}/{run.telemetry['assertions_total']} | "
        f"mouse_moved={run.telemetry['mouse_moved']} | leaked_pids={run.telemetry['leaked_pids']} | "
        f"MP4={media_meta['mp4_bytes']}B | GIF={media_meta['gif_bytes']}B",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
