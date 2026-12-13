#!/usr/bin/env python3
"""Watch Sway windows and keep the Android Emulator toolbar aligned with the main window."""

from __future__ import annotations

import argparse
import json
import select
import signal
import subprocess
import sys
import time
from typing import Any

MAIN_PREFIX = "Android Emulator - "
TOOLBAR_NAME = "Emulator"


def get_tree() -> dict[str, Any]:
    res = subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def find_emulator_windows(
    node: dict[str, Any],
    current_ws: dict[str, Any] | None = None,
) -> tuple[tuple[dict[str, Any], dict[str, Any]] | None, tuple[dict[str, Any], dict[str, Any]] | None]:
    """Return ((main_node, main_ws), (tool_node, tool_ws)) from the Sway tree."""
    if node.get("type") == "workspace":
        current_ws = node

    main_hit = None
    tool_hit = None

    if node.get("type") in ("con", "floating_con") and current_ws is not None:
        name = node.get("name") or ""
        if name.startswith(MAIN_PREFIX):
            main_hit = (node, current_ws)
        elif name == TOOLBAR_NAME:
            tool_hit = (node, current_ws)

    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        m, t = find_emulator_windows(child, current_ws)
        if m and not main_hit:
            main_hit = m
        if t and not tool_hit:
            tool_hit = t

    return main_hit, tool_hit


def compute_aligned_pos(
    main_rect: dict[str, int],
    tool_rect: dict[str, int],
    ws_rect: dict[str, int],
    gap: int,
) -> tuple[int, int]:
    """Place toolbar cleanly to the right of main window (or left if near right edge)."""
    ws_x, ws_y = ws_rect["x"], ws_rect["y"]
    ws_right = ws_x + ws_rect["width"]
    ws_bottom = ws_y + ws_rect["height"]

    target_x = main_rect["x"] + main_rect["width"] + gap
    if target_x + tool_rect["width"] > ws_right:
        left_x = main_rect["x"] - tool_rect["width"] - gap
        if left_x >= ws_x:
            target_x = left_x
        else:
            target_x = max(ws_x, ws_right - tool_rect["width"])

    target_y = max(ws_y, min(main_rect["y"], ws_bottom - tool_rect["height"]))
    return target_x, target_y


def sync_windows(
    gap: int,
    pad_top: int,
    pad_bottom: int,
    pad_right: int,
    launch_lock_until: dict[int, float],
) -> None:
    """Float, size, and position main window during launch settle; keep toolbar aligned."""
    tree = get_tree()
    main_hit, tool_hit = find_emulator_windows(tree)
    if main_hit:
        main_node, main_ws = main_hit
        main_id = main_node["id"]
        now = time.monotonic()
        if main_id not in launch_lock_until:
            launch_lock_until[main_id] = now + 3.0

        if now <= launch_lock_until[main_id]:
            ws_rect = main_ws["rect"]
            m_rect = main_node["rect"]
            target_h = max(200, ws_rect["height"] - pad_top - pad_bottom)
            aspect = (m_rect["width"] / m_rect["height"]) if m_rect["height"] > 0 else (375 / 840)
            target_w = max(150, round(target_h * aspect))
            target_x = max(ws_rect["x"], ws_rect["x"] + ws_rect["width"] - target_w - pad_right)
            target_y = ws_rect["y"] + pad_top

            settled = (
                main_node.get("type") == "floating_con"
                and abs(m_rect["x"] - target_x) <= 2
                and abs(m_rect["y"] - target_y) <= 2
                and abs(m_rect["width"] - target_w) <= 2
                and abs(m_rect["height"] - target_h) <= 2
            )
            if not settled:
                init_cmd = (
                    f"[con_id={main_id}] floating enable, "
                    f"resize set width {target_w} px height {target_h} px, "
                    f"move absolute position {target_x} {target_y}"
                )
                subprocess.run(["swaymsg", init_cmd], capture_output=True, text=True)
                tree = get_tree()
                main_hit, tool_hit = find_emulator_windows(tree)

    if not main_hit or not tool_hit:
        return

    main_node, main_ws = main_hit
    tool_node, tool_ws = tool_hit

    main_rect = main_node["rect"]
    tool_rect = tool_node["rect"]
    ws_rect = main_ws["rect"]

    target_x, target_y = compute_aligned_pos(main_rect, tool_rect, ws_rect, gap)
    same_ws = main_ws["id"] == tool_ws["id"]
    aligned = abs(tool_rect["x"] - target_x) <= 2 and abs(tool_rect["y"] - target_y) <= 2

    if same_ws and aligned and tool_node.get("type") == "floating_con":
        return

    cmds: list[str] = []
    if not same_ws:
        ws_name = main_ws["name"].replace('"', '\\"')
        cmds.append(f'move container to workspace "{ws_name}"')
    if tool_node.get("type") != "floating_con":
        cmds.append("floating enable")
    cmds.append(f"move absolute position {target_x} {target_y}")

    sway_cmd = f'[con_id={tool_node["id"]}] ' + ", ".join(cmds)
    subprocess.run(["swaymsg", sway_cmd], capture_output=True, text=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep Android Emulator toolbar on the same Sway workspace and aligned.")
    parser.add_argument("--gap", type=int, default=6, help="Pixel gap between main window and toolbar (default: 6)")
    parser.add_argument("--pad-top", type=int, default=29, help="Top workspace padding on launch (default: 29)")
    parser.add_argument("--pad-bottom", type=int, default=43, help="Bottom workspace padding on launch (default: 43)")
    parser.add_argument("--pad-right", type=int, default=26, help="Right-edge padding on launch (default: 26)")
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    launch_lock_until: dict[int, float] = {}

    try:
        sync_windows(args.gap, args.pad_top, args.pad_bottom, args.pad_right, launch_lock_until)
    except Exception:
        pass

    sub = subprocess.Popen(
        ["swaymsg", "-t", "subscribe", "-m", '["window"]'],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )

    try:
        assert sub.stdout is not None
        while sub.poll() is None:
            readable, _, _ = select.select([sub.stdout], [], [], 0.25)
            if readable:
                line = sub.stdout.readline()
                if not line:
                    break
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("change") in ("move", "new", "floating", "title", "focus"):
                    sync_windows(args.gap, args.pad_top, args.pad_bottom, args.pad_right, launch_lock_until)
            else:
                # Also catch floating mouse-drags that don't emit a Sway window event.
                sync_windows(args.gap, args.pad_top, args.pad_bottom, args.pad_right, launch_lock_until)
    except KeyboardInterrupt:
        pass
    finally:
        sub.terminate()
        try:
            sub.wait(timeout=2)
        except subprocess.TimeoutExpired:
            sub.kill()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
