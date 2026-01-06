#!/usr/bin/env python3
#!/usr/bin/env python3
"""
Title: Mouse Test GUI (Linux evdev/udev Diagnostic Tool)
Author: Dr. Eric O. Flores
Date: 2026-01-06
Version: 1.0

License: MIT License

Copyright (c) 2026 Dr. Eric O. Flores

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

mouse_test_gui.py — Mouse Test GUI (Linux)
Tkinter + evdev + pyudev

- Lists mouse-like evdev devices (/dev/input/event*)
- Shows identity + udev/sysfs chain
- Live test: movement, scroll, buttons
- Best-effort LED list/toggle via /sys/class/leds

Run:
  sudo -E python3 mouse_test_gui.py

Deps:
  sudo apt install python3-tk python3-evdev
  pip3 install --user pyudev
"""

import os
import sys
import time
import threading
import queue
from dataclasses import dataclass
from typing import Optional, Dict, List, Tuple

import tkinter as tk
from tkinter import ttk, messagebox

import pyudev
from evdev import InputDevice, list_devices, ecodes


# ----------------------------- Helpers -----------------------------

def is_root() -> bool:
    return os.geteuid() == 0

def read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return ""

def read_int(path: str) -> Optional[int]:
    s = read_text(path)
    if not s:
        return None
    try:
        return int(s, 10)
    except ValueError:
        try:
            return int(s, 16)
        except ValueError:
            return None

def hex4(n: Optional[int]) -> str:
    return "????" if n is None else f"{n:04x}"

def udev_device_from_file(ctx: pyudev.Context, device_file: str):
    if hasattr(pyudev, "Devices") and hasattr(pyudev.Devices, "from_device_file"):
        return pyudev.Devices.from_device_file(ctx, device_file)
    return pyudev.Device.from_device_file(ctx, device_file)


@dataclass
class Candidate:
    event_path: str
    name: str
    phys: str
    uniq: str
    vendor: Optional[int]
    product: Optional[int]


def enumerate_mouse_like_devices() -> List[Candidate]:
    out: List[Candidate] = []
    for p in list_devices():
        try:
            dev = InputDevice(p)
            caps = dev.capabilities(verbose=False)
            rel = caps.get(ecodes.EV_REL, [])
            if ecodes.REL_X not in rel or ecodes.REL_Y not in rel:
                dev.close()
                continue

            info = dev.info
            out.append(Candidate(
                event_path=p,
                name=dev.name or "",
                phys=dev.phys or "",
                uniq=dev.uniq or "",
                vendor=getattr(info, "vendor", None),
                product=getattr(info, "product", None),
            ))
            dev.close()
        except Exception:
            continue
    return out


def udev_usb_summary_for_event(event_path: str) -> Dict[str, str]:
    ctx = pyudev.Context()
    dev = udev_device_from_file(ctx, event_path)

    info: Dict[str, str] = {
        "event_path": event_path,
        "udev_sys_path": getattr(dev, "sys_path", "") or "",
        "usb_found": "no",
    }

    p = dev
    usb = None
    while p is not None:
        if getattr(p, "device_type", None) == "usb_device":
            usb = p
            break
        p = getattr(p, "parent", None)

    if usb is None:
        return info

    base = usb.sys_path
    info["usb_found"] = "yes"
    info["usb_sys_path"] = base
    info["idVendor"] = read_text(os.path.join(base, "idVendor"))
    info["idProduct"] = read_text(os.path.join(base, "idProduct"))
    info["manufacturer"] = read_text(os.path.join(base, "manufacturer"))
    info["product"] = read_text(os.path.join(base, "product"))
    info["serial"] = read_text(os.path.join(base, "serial"))
    info["bcdDevice"] = read_text(os.path.join(base, "bcdDevice"))
    info["version"] = read_text(os.path.join(base, "version"))
    info["speed"] = read_text(os.path.join(base, "speed"))

    for k in ["ID_VENDOR_ID", "ID_MODEL_ID", "ID_VENDOR", "ID_MODEL", "ID_SERIAL", "ID_USB_INTERFACES"]:
        try:
            v = usb.properties.get(k, "")
            if v:
                info[k] = v
        except Exception:
            pass

    return info


def list_leds() -> List[str]:
    try:
        return sorted(os.listdir("/sys/class/leds"))
    except Exception:
        return []

def led_brightness_paths(name: str) -> Tuple[str, str]:
    base = os.path.join("/sys/class/leds", name)
    return (os.path.join(base, "brightness"), os.path.join(base, "max_brightness"))

def toggle_led(name: str) -> Tuple[bool, str]:
    bpath, mpath = led_brightness_paths(name)
    mx = read_int(mpath)
    cur = read_int(bpath)
    if mx is None or cur is None:
        return (False, "Not readable")

    newv = 0 if cur > 0 else mx
    try:
        with open(bpath, "w", encoding="utf-8") as f:
            f.write(str(newv))
        return (True, f"Toggled to {newv}")
    except PermissionError:
        return (False, "Permission denied (run as sudo)")
    except Exception as e:
        return (False, f"Failed: {e}")


# ----------------------------- Live Test Thread -----------------------------

class LiveTester(threading.Thread):
    def __init__(self, event_path: str, outq: queue.Queue, grab: bool = True):
        super().__init__(daemon=True)
        self.event_path = event_path
        self.outq = outq
        self.grab = grab
        self._stop = threading.Event()

        # Counters
        self.count_move = 0
        self.count_wheel = 0
        self.count_btn = 0
        self.btn_counts: Dict[int, int] = {}
        self.wheel_counts: Dict[int, int] = {}

        # ✅ PATCH: add lock so Reset can safely modify counters while run() is reading events
        self._lock = threading.Lock()

    def stop(self):
        self._stop.set()

    # ✅ PATCH: restore Reset behavior by adding a thread-safe reset method
    def reset_counters(self):
        with self._lock:
            self.count_move = 0
            self.count_wheel = 0
            self.count_btn = 0
            self.btn_counts.clear()
            self.wheel_counts.clear()

        # Push an immediate refresh to GUI
        self.outq.put(("counts", self.snapshot()))
        self.outq.put(("status", "Counters reset."))

    def run(self):
        dev = None
        grabbed = False
        try:
            dev = InputDevice(self.event_path)
            if self.grab:
                try:
                    dev.grab()
                    grabbed = True
                except Exception:
                    grabbed = False

            self.outq.put(("status", f"Listening on {self.event_path} | grab={'yes' if grabbed else 'no'}"))

            while not self._stop.is_set():
                ev = dev.read_one()
                if ev is None:
                    time.sleep(0.01)
                    continue

                # Update counters under lock
                with self._lock:
                    if ev.type == ecodes.EV_REL:
                        if ev.code in (ecodes.REL_X, ecodes.REL_Y):
                            self.count_move += 1
                        elif ev.code in (ecodes.REL_WHEEL, ecodes.REL_HWHEEL):
                            self.count_wheel += 1
                            self.wheel_counts[ev.code] = self.wheel_counts.get(ev.code, 0) + 1

                    elif ev.type == ecodes.EV_KEY:
                        if ecodes.BTN_MOUSE <= ev.code <= ecodes.BTN_TASK:
                            self.count_btn += 1
                            self.btn_counts[ev.code] = self.btn_counts.get(ev.code, 0) + 1

                    total = self.count_move + self.count_wheel + self.count_btn

                if total % 25 == 0:
                    self.outq.put(("counts", self.snapshot()))

        except OSError:
            self.outq.put(("status", "Device read error / disconnected."))
        finally:
            try:
                if dev and grabbed:
                    dev.ungrab()
            except Exception:
                pass
            try:
                if dev:
                    dev.close()
            except Exception:
                pass
            self.outq.put(("status", "Stopped."))

    def snapshot(self) -> Dict[str, object]:
        with self._lock:
            return {
                "move": self.count_move,
                "wheel": self.count_wheel,
                "buttons": self.count_btn,
                "btn_detail": dict(self.btn_counts),
                "wheel_detail": dict(self.wheel_counts),
            }


# ----------------------------- GUI -----------------------------

class MouseTestGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Mouse Test GUI (Linux: evdev/udev)")
        self.geometry("980x640")

        self.candidates: List[Candidate] = []
        self.selected_event: Optional[str] = None

        self.outq: queue.Queue = queue.Queue()
        self.tester: Optional[LiveTester] = None

        self._build_ui()
        self.refresh_devices()
        self.refresh_leds()
        self.after(50, self._poll_queue)

        if not is_root():
            messagebox.showwarning(
                "Permissions",
                "Run with sudo for full access to /dev/input and LED writes:\n\n  sudo -E python3 mouse_test_gui.py"
            )

    def _build_ui(self):
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill="both", expand=True)

        left = ttk.Frame(outer)
        left.pack(side="left", fill="y")

        right = ttk.Frame(outer)
        right.pack(side="right", fill="both", expand=True)

        ttk.Label(left, text="Mouse-like input devices").pack(anchor="w")
        self.device_list = tk.Listbox(left, width=44, height=20)
        self.device_list.pack(fill="y", pady=(6, 6))
        self.device_list.bind("<<ListboxSelect>>", self.on_select_device)

        btnrow = ttk.Frame(left)
        btnrow.pack(fill="x", pady=(0, 6))
        ttk.Button(btnrow, text="Refresh", command=self.refresh_devices).pack(side="left", fill="x", expand=True)
        ttk.Button(btnrow, text="Inspect", command=self.inspect_selected).pack(side="left", fill="x", expand=True, padx=(6, 0))

        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True)

        self.tab_info = ttk.Frame(self.nb, padding=10)
        self.tab_test = ttk.Frame(self.nb, padding=10)
        self.tab_leds = ttk.Frame(self.nb, padding=10)

        self.nb.add(self.tab_info, text="Connection Info")
        self.nb.add(self.tab_test, text="Live Test")
        self.nb.add(self.tab_leds, text="LEDs")

        self.info_text = tk.Text(self.tab_info, wrap="word")
        self.info_text.pack(fill="both", expand=True)

        top = ttk.Frame(self.tab_test)
        top.pack(fill="x")
        self.lbl_status = ttk.Label(top, text="Select a device to begin.")
        self.lbl_status.pack(side="left", anchor="w")

        ctrls = ttk.Frame(self.tab_test)
        ctrls.pack(fill="x", pady=(10, 8))
        ttk.Label(ctrls, text="Exclusive grab:").pack(side="left")

        # ✅ Exclusive grab default OFF (Option A)
        self.var_grab = tk.BooleanVar(value=False)

        ttk.Checkbutton(ctrls, variable=self.var_grab).pack(side="left", padx=(6, 20))
        ttk.Button(ctrls, text="Start", command=self.start_test).pack(side="left")
        ttk.Button(ctrls, text="Stop", command=self.stop_test).pack(side="left", padx=(8, 0))
        ttk.Button(ctrls, text="Reset Counters", command=self.reset_counters).pack(side="left", padx=(16, 0))

        grid = ttk.Frame(self.tab_test)
        grid.pack(fill="x", pady=(8, 8))

        self.var_move = tk.StringVar(value="0")
        self.var_wheel = tk.StringVar(value="0")
        self.var_btn = tk.StringVar(value="0")

        ttk.Label(grid, text="Movement events (REL_X/REL_Y):").grid(row=0, column=0, sticky="w", padx=(0, 10))
        ttk.Label(grid, textvariable=self.var_move).grid(row=0, column=1, sticky="w")
        ttk.Label(grid, text="Wheel events (REL_WHEEL/HWHEEL):").grid(row=1, column=0, sticky="w", padx=(0, 10))
        ttk.Label(grid, textvariable=self.var_wheel).grid(row=1, column=1, sticky="w")
        ttk.Label(grid, text="Button events (BTN_*):").grid(row=2, column=0, sticky="w", padx=(0, 10))
        ttk.Label(grid, textvariable=self.var_btn).grid(row=2, column=1, sticky="w")

        self.detail_text = tk.Text(self.tab_test, height=14, wrap="word")
        self.detail_text.pack(fill="both", expand=True)

        led_top = ttk.Frame(self.tab_leds)
        led_top.pack(fill="x")
        ttk.Button(led_top, text="Refresh LEDs", command=self.refresh_leds).pack(side="left")
        ttk.Button(led_top, text="Toggle Selected", command=self.toggle_selected_led).pack(side="left", padx=(8, 0))
        self.led_list = tk.Listbox(self.tab_leds, height=18)
        self.led_list.pack(fill="both", expand=True, pady=(8, 0))

    def refresh_devices(self):
        self.candidates = enumerate_mouse_like_devices()
        self.device_list.delete(0, tk.END)
        for c in self.candidates:
            label = f"{c.event_path} | {c.name} | {hex4(c.vendor)}:{hex4(c.product)}"
            self.device_list.insert(tk.END, label)

        self.selected_event = None
        self.info_text.delete("1.0", tk.END)
        self.info_text.insert(tk.END, "Select a device and click Inspect.\n")

    def on_select_device(self, _evt=None):
        idxs = self.device_list.curselection()
        if not idxs:
            return
        idx = idxs[0]
        self.selected_event = self.candidates[idx].event_path

    def inspect_selected(self):
        if not self.selected_event:
            messagebox.showinfo("Select device", "Select a device first.")
            return

        idxs = self.device_list.curselection()
        cand = self.candidates[idxs[0]] if idxs else None
        info = udev_usb_summary_for_event(self.selected_event)

        lines = []
        lines.append("=== Selected Input Device ===")
        if cand:
            lines.append(f"Event:         {cand.event_path}")
            lines.append(f"Name:          {cand.name}")
            lines.append(f"Phys:          {cand.phys}")
            lines.append(f"Uniq:          {cand.uniq}")
            lines.append(f"evdev VID:PID: {hex4(cand.vendor)}:{hex4(cand.product)}")
        else:
            lines.append(f"Event:         {self.selected_event}")

        lines.append("")
        lines.append("=== Udev / Sysfs Chain ===")
        lines.append(f"Udev sys path: {info.get('udev_sys_path','')}")

        if info.get("usb_found") == "yes":
            lines.append("")
            lines.append("=== Parent USB Device ===")
            lines.append("(For Bluetooth mice, this is typically your BT controller.)")
            lines.append(f"USB sys path:  {info.get('usb_sys_path','')}")
            lines.append(f"VID:PID:       {info.get('idVendor','????')}:{info.get('idProduct','????')}")
            if info.get("manufacturer"):
                lines.append(f"Manufacturer:  {info.get('manufacturer')}")
            if info.get("product"):
                lines.append(f"Product:       {info.get('product')}")
            lines.append(f"Serial:        {info.get('serial') or '(not exposed)'}")
            if info.get("version"):
                lines.append(f"USB version:   {info.get('version')}")
            if info.get("speed"):
                lines.append(f"Speed (Mb/s):  {info.get('speed')}")
        else:
            lines.append("")
            lines.append("USB parent: (not found)")

        self.info_text.delete("1.0", tk.END)
        self.info_text.insert(tk.END, "\n".join(lines))

    def refresh_leds(self):
        self.led_list.delete(0, tk.END)
        leds = list_leds()
        if not leds:
            self.led_list.insert(tk.END, "(No /sys/class/leds entries found)")
            return
        for name in leds:
            b, m = led_brightness_paths(name)
            cur = read_int(b)
            mx = read_int(m)
            self.led_list.insert(tk.END, f"{name}  brightness={cur} max={mx}")

    def toggle_selected_led(self):
        sel = self.led_list.curselection()
        if not sel:
            messagebox.showinfo("Select LED", "Select an LED entry first.")
            return
        line = self.led_list.get(sel[0])
        name = line.split()[0]
        ok, msg = toggle_led(name)
        if not ok:
            messagebox.showwarning("LED toggle", msg)
        self.refresh_leds()

    def start_test(self):
        if not self.selected_event:
            messagebox.showinfo("Select device", "Select a device first.")
            return
        if self.tester and self.tester.is_alive():
            messagebox.showinfo("Running", "Test is already running.")
            return

        self.detail_text.delete("1.0", tk.END)
        self.var_move.set("0")
        self.var_wheel.set("0")
        self.var_btn.set("0")

        self.tester = LiveTester(self.selected_event, self.outq, grab=bool(self.var_grab.get()))
        self.tester.start()
        self.lbl_status.config(text="Running… move mouse, click buttons, scroll wheel.")

    def stop_test(self):
        if self.tester:
            self.tester.stop()

    # ✅ RESTORED: Reset Counters now resets even while the test is running
    def reset_counters(self):
        # If the tester exists and is running, reset its internal counters safely.
        if self.tester and self.tester.is_alive():
            try:
                self.tester.reset_counters()
            except Exception as e:
                messagebox.showwarning("Reset", f"Failed to reset running test counters: {e}")
            return

        # If no test is running, just reset the UI fields.
        self.detail_text.delete("1.0", tk.END)
        self.var_move.set("0")
        self.var_wheel.set("0")
        self.var_btn.set("0")
        self.lbl_status.config(text="Counters reset.")

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.outq.get_nowait()
                if kind == "status":
                    self.lbl_status.config(text=str(payload))
                elif kind == "counts":
                    snap = payload
                    self.var_move.set(str(snap.get("move", 0)))
                    self.var_wheel.set(str(snap.get("wheel", 0)))
                    self.var_btn.set(str(snap.get("buttons", 0)))

                    btn_detail = snap.get("btn_detail", {})
                    wheel_detail = snap.get("wheel_detail", {})

                    lines = []
                    if btn_detail:
                        lines.append("Buttons observed:")
                        for code, n in sorted(btn_detail.items()):
                            nm = ecodes.KEY.get(code, f"KEY_{code}")
                            lines.append(f"  {nm:<20} count={n}")
                    if wheel_detail:
                        lines.append("Scroll observed:")
                        for code, n in sorted(wheel_detail.items()):
                            nm = ecodes.REL.get(code, f"REL_{code}")
                            lines.append(f"  {nm:<20} count={n}")

                    if lines:
                        self.detail_text.delete("1.0", tk.END)
                        self.detail_text.insert(tk.END, "\n".join(lines) + "\n")
        except queue.Empty:
            pass

        self.after(50, self._poll_queue)


def main():
    app = MouseTestGUI()
    app.mainloop()


if __name__ == "__main__":
    main()

