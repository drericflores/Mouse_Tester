# Mouse_Tester
Mouse Tester (Pop!_OS Linux)
## What `mouse_test_gui.py` is for

`mouse_test_gui.py` is a **Linux input-device diagnostic utility** focused on **mouse-class devices** (and anything that behaves like one). It’s designed to answer practical questions like:

* *“Is the mouse actually sending movement/scroll/button events?”*
* *“Which `/dev/input/eventX` node is my mouse?”*
* *“What identity does Linux see (name, MAC/uniq, VID:PID)?”*
* *“Is it connected via USB or Bluetooth (and what’s the parent controller)?”*
* *“Can I observe raw input activity without relying on desktop UI behavior?”*
* *“Does the system expose any LEDs I can toggle (keyboard backlight, airplane LED, etc.)?”*

It’s essentially a **GUI wrapper around `evdev` + `udev/sysfs`** with a live event counter.

---

## What it can do (capabilities)

### 1) Discover mouse-like input devices

It scans `/dev/input/event*` and selects devices that expose:

* `REL_X` and `REL_Y` (relative movement axes)

That’s the classic signature of a mouse or mouse-like device. In your case it correctly found:

* **Razer Orochi Mouse** (VID:PID `1532:0014`)
* Your laptop touchpad’s mouse interface (example: `FTCS1000...`)

### 2) Identify the device as Linux sees it

For the selected device it displays:

* `Name` (human readable)
* `Phys` (often includes transport / bus info; for BT devices it can show adapter + address)
* `Uniq` (often a MAC-like identifier for Bluetooth devices)
* `VID:PID` from evdev when available

This is ideal when multiple mice are present and you need to pick the right one.

### 3) Show the udev/sysfs “connection chain”

It traces from `/dev/input/eventX` → udev device → parent device in sysfs.

Important point (and your output proved it):

* For **Bluetooth mice**, the “USB parent” often becomes the **Bluetooth controller** (e.g., Intel `8087:0036`), not the mouse itself.
* That’s expected: the BT adapter is the USB device; the mouse is a BT HID device behind it.

So this feature is mainly to answer:

* “Am I going through USB? through BT? what’s the parent controller?”

### 4) Live input test (movement / scroll / buttons)

This is the core diagnostic function.

It listens to the selected evdev node and counts:

* **Movement** (`REL_X`, `REL_Y`)
* **Scroll** (`REL_WHEEL`, `REL_HWHEEL`)
* **Buttons** (`BTN_LEFT`, `BTN_RIGHT`, `BTN_MIDDLE`, side buttons, etc.)

It also shows per-button and per-scroll breakdown (counts by event code), which makes it easy to confirm:

* a flaky wheel encoder,
* dead side buttons,
* missing middle-click,
* movement present but jittery, etc.

You already saw it detect movement while the cursor behavior depended on “grab” (exclusive capture).

### 5) LED listing and basic control (system LED subsystem)

It lists `/sys/class/leds` and can toggle brightness where permitted.

This is why it could control:

* System76 keyboard backlight (exposed via the kernel LED class)

Important limitation:

* This does **not** guarantee mouse LED control. Many mice do not expose LED control via `/sys/class/leds`. Those require vendor-specific HID feature reports (hidraw) or dedicated drivers.

---

## Can it test a variety of mice and related devices?

### Yes—anything that appears as a relative pointer device

It can test:

* USB mice
* Bluetooth mice
* 2.4 GHz dongle mice
* Touchpads / trackpoints (often expose a “mouse” interface)
* Some drawing tablets / air mice (if they publish REL_X/REL_Y)

### It can also partially test “mouse-adjacent” devices

If a device exposes itself as:

* a joystick (EV_ABS axes),
* a keyboard,
* a gamepad,
  it won’t show up in the **mouse list** because the filter requires `REL_X/REL_Y`.

So right now it’s **intentionally specialized**: it’s a pointer tester, not a universal input lab.

(If you later want “universal input mode,” the next step is adding EV_ABS support + a device-type selector.)

---

## Important parts of the code (what matters most)

### A) Device discovery (mouse-like heuristic)

This is where the tool decides what shows up in the list:

* It checks for `REL_X` and `REL_Y`
* That keeps the GUI clean and focused

### B) Live test reader thread (`LiveTester`)

This is the reliability backbone:

* Runs in a background thread so the GUI stays responsive
* Reads raw evdev events continuously
* Updates counters and pushes snapshots to the GUI through a queue
* Uses a lock so “Reset Counters” works safely while running

### C) “Exclusive grab” behavior (optional)

When enabled, `dev.grab()` prevents the desktop from receiving mouse events.

* Useful for “pure” testing
* But it freezes cursor movement
* Your current GitHub-ready behavior defaults this OFF, which is user-friendly.

### D) LED control via `/sys/class/leds`

This is intentionally “best-effort” and system-wide:

* Works well for system LEDs (keyboard, airplane, capslock)
* Not guaranteed for mouse LEDs

---

## Summary you can use in your GitHub README

`mouse_test_gui.py` is a lightweight Linux GUI tool that helps identify pointer devices, display their udev/sysfs identity chain, and run a live event test (movement/scroll/buttons) using evdev. It also includes a best-effort LED panel that can toggle any kernel-exposed LED devices (e.g., System76 keyboard backlight). It’s ideal for troubleshooting “mouse connected but not moving,” verifying button/wheel behavior, and distinguishing between multiple event devices.

If you want, I can draft a clean **README.md** section for GitHub (features, requirements, install, usage, troubleshooting, limitations) based on exactly how you’ve tested it on Pop!_OS + System76.
