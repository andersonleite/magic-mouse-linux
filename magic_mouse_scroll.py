#!/usr/bin/env python3
"""magic-mouse-scroll: smooth, inertial scrolling for the Apple Magic Mouse on Linux.

The kernel driver (hid_magicmouse) turns every slide of a finger into wheel
steps, with no dead zone and no momentum. This daemon takes scrolling over:
it reads the touches the driver already reports on the mouse's event device
and scrolls through a virtual high-resolution wheel, adding

  - a dead zone, larger while the mouse itself is moving, so shifting fingers
    do not scroll;
  - rest detection: a finger that has been lying on the surface does not
    scroll, and nothing scrolls while a button is held (dragging, selecting);
  - an axis lock;
  - speed-dependent gain (slow is precise, fast covers distance);
  - output smoothing between the mouse's reports;
  - momentum after the finger lifts, stopped by touching the surface again.

The kernel's own wheel emulation must be off while this runs
(hid_magicmouse emulate_scroll_wheel=0); if it is on, the daemon only adds the
momentum and leaves the direct scrolling to the kernel.
"""

import math
import os
import select
import signal
import sys
import time
import tomllib
from collections import deque
from dataclasses import dataclass, fields

NAME = "magic-mouse-scroll"
DEVICE_NAME = "Magic Mouse Scroll"
# (vendor, product): Apple reports 05ac or 004c depending on model and connection.
MICE = {(v, p) for v in (0x004C, 0x05AC) for p in (0x030D, 0x0269, 0x0323)}
KERNEL_PARAM = "/sys/module/hid_magicmouse/parameters/emulate_scroll_wheel"
CONFIG = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), NAME, "config.toml")
NOTCH = 120  # high-resolution units in one wheel notch


@dataclass
class Settings:
    # Direction: true scrolls like macOS and a phone (content follows the finger).
    natural: bool = True
    # Wheel units (120 = one notch) per touch unit at slow speed. ~40 touch units are 1 mm.
    speed: float = 0.9
    # Extra gain at speed: gain = speed * (1 + acceleration * (v / accel_ref) ** accel_power), v in touch units/s.
    acceleration: float = 1.0
    accel_ref: float = 2500.0
    accel_power: float = 1.0
    max_gain: float = 5.5
    # Horizontal scrolling, and its speed relative to vertical.
    horizontal: bool = True
    horizontal_speed: float = 0.8
    # A finger starts scrolling after moving this far (touch units) within `start_window` seconds.
    start_distance: float = 36.0
    start_window: float = 0.18
    # The same, while the mouse itself is moving (fingers shift on the surface as the hand pushes it).
    moving_start_distance: float = 150.0
    # A finger that has been on the surface this long without scrolling is resting, and does not scroll
    # until it is lifted and put down again (0: any finger can start a scroll at any time).
    rest_time: float = 0.35
    # The mouse travelling this many counts within `pointer_window` ends a scroll: the finger is sliding
    # because the hand is pushing the mouse. That finger scrolls again after it is lifted (0: never).
    pointer_cancels_scroll: float = 40.0
    # A scrolling finger that moved no more than `settle_distance` touch units in `settle_time` seconds has
    # stopped. It scrolls again only after moving `resume_distance` from where it stopped, so the contact
    # shifting as the finger lifts (or presses) does not scroll, and lifting then has no glide (0: off).
    settle_time: float = 0.10
    settle_distance: float = 8.0
    resume_distance: float = 36.0
    # Scroll while a mouse button is held (false: dragging and selecting text never scroll).
    scroll_while_pressed: bool = False
    # The mouse counts as moving when it travelled this many counts in the last `pointer_window` seconds.
    pointer_moving: float = 12.0
    pointer_window: float = 0.12
    # To start (or switch to) horizontal, sideways travel must be this many times the vertical travel.
    horizontal_ratio: float = 1.8
    # Output smoothing between the mouse's reports, seconds (0 turns it off).
    smoothing: float = 0.022
    # Momentum.
    momentum: bool = True
    # Seconds for the momentum speed to fall to 37%: larger glides longer.
    glide: float = 0.42
    # Below this speed at lift (wheel units/s) there is no momentum; and where a glide ends.
    min_fling: float = 350.0
    stop_speed: float = 24.0
    max_fling: float = 12000.0
    # Momentum gain: the glide starts at lift speed times this.
    fling_gain: float = 0.8
    # A finger that paused this long before lifting does not fling.
    fling_pause: float = 0.07
    # Flicking again during a glide adds this share of the glide's remaining speed.
    flick_boost: float = 0.7
    # Moving the mouse this many counts stops a glide, so it does not carry into another pane or window (0: never).
    pointer_stops_glide: float = 40.0
    # Emission rate of smoothing and momentum, Hz.
    rate: float = 125.0


def load_settings(path=CONFIG):
    s = Settings()
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return s
    except (OSError, tomllib.TOMLDecodeError) as err:
        print(f"{NAME}: {path}: {err}; using defaults", file=sys.stderr)
        return s
    for f in fields(Settings):
        if f.name in data:
            try:
                setattr(s, f.name, f.type(data[f.name]) if f.type is not bool else bool(data[f.name]))
            except (TypeError, ValueError):
                print(f"{NAME}: {path}: bad value for {f.name}", file=sys.stderr)
    return s


class Touch:
    __slots__ = ("x", "y", "trail", "born", "moved_at", "spent")

    def __init__(self, x, y, now):
        self.x, self.y = x, y
        self.trail = deque([(now, x, y)])  # recent positions, for the start test
        self.born = now
        self.moved_at = now
        self.spent = False  # cannot start a scroll any more: it rested, or its scroll was cancelled


class Engine:
    """Touch frames in, wheel units out. No I/O: `emit(dx, dy)` gets integer high-resolution units."""

    def __init__(self, settings, emit, direct=True):
        self.s = settings
        self.emit = emit
        self.direct = direct  # False: the kernel scrolls, this only adds momentum
        self.touches = {}
        self.driver = None  # id of the touch that scrolls
        self.axis = None  # "y" or "x"
        self.pending = [0.0, 0.0]  # wheel units waiting to be smoothed out (x, y)
        self.carry = [0.0, 0.0]  # fractions not emitted yet
        self.fling = None  # [vx, vy] wheel units/s
        self.fling_travel = 0.0  # pointer counts moved during the glide
        self.fling_at = 0.0
        self.residual = None  # (time, vx, vy) of a glide a touch stopped
        self.samples = deque()  # (time, out_x, out_y) of the driver's recent output
        self.speed = 0.0  # smoothed finger speed, touch units/s
        self.pointer = deque()  # (time, counts) of recent mouse movement
        self.last_tick = None
        self.held = False  # a button is down and scrolling is off meanwhile
        self.started = 0.0  # when the driver began, or resumed, scrolling
        self.settled = None  # (x, y) where the driver stopped moving, while it stays stopped

    # -- input -----------------------------------------------------------------------------

    def frame(self, now, touches, pointer=0.0, click=False, held=False):
        """One report from the mouse: {id: (x, y)} of the fingers down, counts the mouse moved, a button press,
        and whether a button is down."""
        s = self.s
        self.held = held and not s.scroll_while_pressed
        if pointer:
            self.pointer.append((now, pointer))
            if self.fling and s.pointer_stops_glide > 0 and now - self.fling_at > 0.06:  # not the jolt of the lift itself
                self.fling_travel += pointer
                if self.fling_travel > s.pointer_stops_glide:
                    self.stop_fling(now, keep=False)
        while self.pointer and now - self.pointer[0][0] > s.pointer_window:
            self.pointer.popleft()
        if click:
            self.stop_fling(now, keep=False)
        if self.driver is not None and (self.held or (
                s.pointer_cancels_scroll > 0 and sum(c for _, c in self.pointer) >= s.pointer_cancels_scroll)):
            self.cancel()

        for tid in [t for t in self.touches if t not in touches]:
            if tid == self.driver:
                self.lift(now)
            del self.touches[tid]

        for tid, (x, y) in touches.items():
            touch = self.touches.get(tid)
            if touch is None:
                # A finger landing stops a glide, as on a trackpad.
                self.stop_fling(now, keep=True)
                self.touches[tid] = Touch(x, y, now)
                continue
            dx, dy = x - touch.x, y - touch.y
            dt = now - touch.trail[-1][0]
            touch.x, touch.y = x, y
            touch.trail.append((now, x, y))
            while now - touch.trail[0][0] > s.start_window:
                touch.trail.popleft()
            if dx or dy:
                touch.moved_at = now
            if self.driver is None:
                if not self.held:
                    self.try_start(now, tid, touch)
            elif tid == self.driver:
                self.scroll(now, dx, dy, dt, touch)

    def try_start(self, now, tid, touch):
        s = self.s
        if touch.spent:
            return
        if s.rest_time > 0 and now - touch.born > s.rest_time:
            touch.spent = True  # resting
            return
        _, x0, y0 = touch.trail[0]
        tx, ty = touch.x - x0, touch.y - y0
        moving = sum(c for _, c in self.pointer) >= s.pointer_moving
        need = s.moving_start_distance if moving else s.start_distance
        sideways = s.horizontal and abs(tx) > s.horizontal_ratio * abs(ty)
        travel = abs(tx) if sideways else abs(ty)
        if travel < need:
            return
        self.driver, self.axis = tid, "x" if sideways else "y"
        self.started, self.settled = now, None
        self.samples.clear()
        self.speed = 0.0
        # The travel past the dead zone is scrolled, so the start has no jump and no loss.
        extra = math.copysign(travel - need, tx if sideways else ty)
        self.scroll(now, extra if sideways else 0.0, 0.0 if sideways else extra, 0.0, touch)

    def scroll(self, now, dx, dy, dt, touch):
        s = self.s
        if self.axis == "y" and s.horizontal:
            # A clear turn sideways (or back) switches the axis.
            _, x0, y0 = touch.trail[0]
            tx, ty = abs(touch.x - x0), abs(touch.y - y0)
            if tx > s.start_distance and tx > 2.5 * s.horizontal_ratio * ty:
                self.axis = "x"
                self.samples.clear()
        elif self.axis == "x":
            _, x0, y0 = touch.trail[0]
            tx, ty = abs(touch.x - x0), abs(touch.y - y0)
            if ty > s.start_distance and ty > 2.5 * tx:
                self.axis = "y"
                self.samples.clear()
        d = dx if self.axis == "x" else dy
        if s.settle_time > 0:
            i = 1 if self.axis == "x" else 2
            if self.settled is None and now - self.started >= s.settle_time:
                recent = [p[i] for p in touch.trail if now - p[0] <= s.settle_time]
                if max(recent) - min(recent) <= s.settle_distance:
                    self.settled = (touch.x, touch.y)
                    self.samples.clear()
                    self.speed = 0.0
            if self.settled is not None:
                travel = (touch.x, touch.y)[i - 1] - self.settled[i - 1]
                if abs(travel) < s.resume_distance:
                    return
                # Moving again: as at the start, only the travel past the threshold is scrolled.
                d = math.copysign(abs(travel) - s.resume_distance, travel)
                dt = 0.0
                self.started, self.settled = now, None
        if dt > 0:
            v = abs(d) / dt
            k = min(1.0, dt / 0.04)
            self.speed += (v - self.speed) * k
        gain = min(s.max_gain, s.speed * (1 + s.acceleration * (self.speed / s.accel_ref) ** s.accel_power))
        out = d * gain
        # Touch y grows toward the wrist; a wheel's positive is "up/away" and "right".
        if self.axis == "x":
            ox, oy = out * s.horizontal_speed * (-1 if s.natural else 1), 0.0
        else:
            ox, oy = 0.0, out * (1 if s.natural else -1)
        self.samples.append((now, ox, oy))
        while self.samples and now - self.samples[0][0] > 0.12:
            self.samples.popleft()
        if self.direct:
            self.pending[0] += ox
            self.pending[1] += oy
            if s.smoothing <= 0:
                self.flush()

    def lift(self, now):
        """The scrolling finger left: glide on at the speed it had."""
        s = self.s
        touch = self.touches[self.driver]
        self.driver = None
        samples, self.samples = self.samples, deque()
        settled, self.settled = self.settled, None
        if settled is not None:
            return  # it had stopped: nothing more to scroll
        if not s.momentum or now - touch.moved_at > s.fling_pause or len(samples) < 3:
            return
        # Speed over the last moments, without the final report: a lifting finger's last one is unreliable.
        recent = [x for x in samples if now - x[0] <= 0.09]
        if len(recent) >= 4:
            recent = recent[:-1]
        if len(recent) < 2:
            return
        span = recent[-1][0] - recent[0][0]
        if span <= 0:
            return
        vx = sum(x[1] for x in recent[1:]) / span * s.fling_gain
        vy = sum(x[2] for x in recent[1:]) / span * s.fling_gain
        if self.residual and now - self.residual[0] < 0.8:
            _, rx, ry = self.residual
            if rx * vx > 0:
                vx += rx * s.flick_boost
            if ry * vy > 0:
                vy += ry * s.flick_boost
        self.residual = None
        speed = math.hypot(vx, vy)
        if speed < s.min_fling:
            return
        if speed > s.max_fling:
            vx, vy = vx * s.max_fling / speed, vy * s.max_fling / speed
        self.fling = [vx, vy]
        self.fling_travel = 0.0
        self.fling_at = now

    def cancel(self):
        """End the scroll at once, with no glide; its finger must be lifted before it scrolls again."""
        touch = self.touches.get(self.driver)
        if touch:
            touch.spent = True
        self.driver = None
        self.settled = None
        self.samples.clear()
        self.pending = [0.0, 0.0]

    def stop_fling(self, now, keep):
        if self.fling:
            self.residual = (now, self.fling[0], self.fling[1]) if keep else None
            self.fling = None

    # -- output ----------------------------------------------------------------------------

    def active(self):
        return bool(self.fling) or abs(self.pending[0]) >= 0.5 or abs(self.pending[1]) >= 0.5

    def tick(self, now):
        """Called at `rate` while active: lets out the smoothed scroll and the glide."""
        s = self.s
        dt = now - self.last_tick if self.last_tick is not None else 1.0 / s.rate
        self.last_tick = now
        dt = min(dt, 0.05)
        share = 1.0 if s.smoothing <= 0 else 1 - math.exp(-dt / s.smoothing)
        for i in (0, 1):
            part = self.pending[i] * share
            self.pending[i] -= part
            self.carry[i] += part
            if abs(self.pending[i]) < 0.5:
                self.carry[i] += self.pending[i]
                self.pending[i] = 0.0
        if self.fling:
            decay = math.exp(-dt / s.glide)
            for i in (0, 1):
                # The distance covered in dt by a speed that decays exponentially.
                self.carry[i] += self.fling[i] * s.glide * (1 - decay)
                self.fling[i] *= decay
            if math.hypot(*self.fling) < s.stop_speed:
                self.fling = None
        self.send()
        if not self.active():
            self.last_tick = None

    def flush(self):
        for i in (0, 1):
            self.carry[i] += self.pending[i]
            self.pending[i] = 0.0
        self.send()

    def send(self):
        dx, dy = int(self.carry[0]), int(self.carry[1])
        if dx or dy:
            self.carry[0] -= dx
            self.carry[1] -= dy
            self.emit(dx, dy)


# -- devices -----------------------------------------------------------------------------------

def find_mouse():
    import evdev
    for path in sorted(evdev.list_devices()):
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        if (dev.info.vendor, dev.info.product) in MICE and evdev.ecodes.EV_ABS in dev.capabilities():
            return dev
        dev.close()
    return None


def kernel_scrolls():
    try:
        with open(KERNEL_PARAM) as f:
            return f.read().strip() in ("Y", "1")
    except OSError:
        return False


class Wheel:
    """The virtual device. It declares pointer axes and buttons only so that it is taken for a mouse;
    it never moves the pointer or clicks."""

    def __init__(self):
        from evdev import UInput, ecodes as e
        self.e = e
        self.ui = UInput({
            e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL, e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES],
            e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
        }, name=DEVICE_NAME, vendor=0x1D6B, product=0x4D53, version=1)
        self.notch = [0, 0]

    def emit(self, dx, dy):
        e, ui = self.e, self.ui
        for i, value, hires, low in ((0, dx, e.REL_HWHEEL_HI_RES, e.REL_HWHEEL), (1, dy, e.REL_WHEEL_HI_RES, e.REL_WHEEL)):
            if not value:
                continue
            ui.write(e.EV_REL, hires, value)
            self.notch[i] += value
            steps = int(self.notch[i] / NOTCH)
            if steps:
                self.notch[i] -= steps * NOTCH
                ui.write(e.EV_REL, low, steps)
        ui.syn()

    def close(self):
        self.ui.close()


def run():
    from evdev import ecodes as e
    settings = load_settings()
    stamp = os.path.getmtime(CONFIG) if os.path.exists(CONFIG) else None
    wheel = Wheel()
    engine = None
    # MMS_TRACE=file records touch frames (F) and the scroll sent (O), to tune the settings against real use.
    trace = open(os.environ["MMS_TRACE"], "a", buffering=1 << 16) if os.environ.get("MMS_TRACE") else None

    def emit(dx, dy):
        wheel.emit(dx, dy)
        if trace and trace.tell() < 40 << 20:
            trace.write(f"{time.monotonic():.4f} O {dx} {dy}\n")
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    said = None
    checked = 0.0

    while running:
        mouse = find_mouse()
        if mouse is None:
            if said != "waiting":
                print(f"{NAME}: waiting for a Magic Mouse", flush=True)
                said = "waiting"
            time.sleep(2)
            continue
        direct = not kernel_scrolls()
        engine = Engine(settings, emit, direct)
        print(f"{NAME}: {mouse.name} ({mouse.path}), " + ("scrolling and momentum" if direct else
              "momentum only: the kernel still scrolls (set hid_magicmouse emulate_scroll_wheel=0)"), flush=True)
        said = None
        slots, slot = {}, 0
        pointer, click, down = 0.0, False, set()
        try:
            while running:
                timeout = 1.0 / settings.rate if engine.active() else 1.0
                ready, _, _ = select.select([mouse.fd], [], [], timeout)
                now = time.monotonic()
                if ready:
                    for ev in mouse.read():
                        if ev.type == e.EV_ABS:
                            if ev.code == e.ABS_MT_SLOT:
                                slot = ev.value
                            elif ev.code == e.ABS_MT_TRACKING_ID:
                                if ev.value < 0:
                                    slots.pop(slot, None)
                                else:
                                    slots[slot] = [ev.value, None, None]
                            elif ev.code == e.ABS_MT_POSITION_X and slot in slots:
                                slots[slot][1] = ev.value
                            elif ev.code == e.ABS_MT_POSITION_Y and slot in slots:
                                slots[slot][2] = ev.value
                        elif ev.type == e.EV_REL and ev.code in (e.REL_X, e.REL_Y):
                            pointer += abs(ev.value)
                        elif ev.type == e.EV_KEY:
                            if ev.value == 1:
                                click = True
                                down.add(ev.code)
                            elif ev.value == 0:
                                down.discard(ev.code)
                        elif ev.type == e.EV_SYN and ev.code == e.SYN_REPORT:
                            touches = {t[0]: (t[1], t[2]) for t in slots.values() if t[1] is not None and t[2] is not None}
                            if trace and (touches or pointer or click or down) and trace.tell() < 40 << 20:
                                fingers = ";".join(f"{k}:{x},{y}" for k, (x, y) in touches.items())
                                trace.write(f"{now:.4f} F {fingers or '-'} {pointer:g} {int(click)} {int(bool(down))}\n")
                            engine.frame(now, touches, pointer, click, bool(down))
                            pointer, click = 0.0, False
                if engine.active() and (engine.last_tick is None or now - engine.last_tick >= 0.8 / settings.rate):
                    engine.tick(now)
                if now - checked > 1.0:
                    checked = now
                    new = os.path.getmtime(CONFIG) if os.path.exists(CONFIG) else None
                    if new != stamp:
                        stamp = new
                        settings = load_settings()
                        engine.s = settings
                        print(f"{NAME}: settings reloaded", flush=True)
                    if (not kernel_scrolls()) != engine.direct:
                        engine.direct = not kernel_scrolls()
        except OSError:
            print(f"{NAME}: the mouse went away", flush=True)
        finally:
            try:
                mouse.close()
            except OSError:
                pass
    wheel.close()
    if trace:
        trace.close()


if __name__ == "__main__":
    run()
