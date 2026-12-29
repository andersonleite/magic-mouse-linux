"""Engine behaviour with synthetic touches: `python3 -m unittest discover -s tests`."""
import os, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from magic_mouse_scroll import Engine, Settings

DT = 0.011  # the mouse reports about 90 times a second


class Rig:
    def __init__(self, **over):
        self.s = Settings(**over)
        self.out = []
        self.e = Engine(self.s, lambda dx, dy: self.out.append((self.now, dx, dy)))
        self.now = 0.0

    def step(self, touches, pointer=0.0, click=False, held=False):
        self.now += DT
        self.e.frame(self.now, touches, pointer, click, held)
        if self.e.active():
            self.e.tick(self.now)

    def idle(self, seconds):
        end = self.now + seconds
        while self.now < end:
            self.now += 0.008
            if self.e.active():
                self.e.tick(self.now)

    def swipe(self, per_frame, frames, tid=1, x=0, y=0, axis="y", pointer=0.0, lift=True):
        self.step({tid: (x, y)}, pointer)
        for _ in range(frames):
            if axis == "y": y += per_frame
            else: x += per_frame
            self.step({tid: (x, y)}, pointer)
        if lift:
            self.step({}, pointer)
        return x, y

    def total(self, i=2):
        return sum(o[i] for o in self.out)


class EngineTest(unittest.TestCase):
    def test_resting_finger_does_not_scroll(self):
        r = Rig()
        for k in range(300):  # 3 s of jitter and slow creep
            r.step({1: (k % 3, k * 0.1)})
        self.assertEqual(r.out, [])

    def test_small_slip_while_mouse_moves_does_not_scroll(self):
        r = Rig()
        r.swipe(8, 12, pointer=6.0)  # 96 units (~2.4 mm) while pushing the mouse
        r.idle(1)
        self.assertEqual(r.out, [])

    def test_same_slip_with_mouse_still_scrolls(self):
        r = Rig()
        r.swipe(8, 12, lift=False)
        self.assertNotEqual(r.out, [])

    def test_direction_natural_and_traditional(self):
        r = Rig(momentum=False)
        r.swipe(20, 20)  # finger toward the wrist
        self.assertGreater(r.total(), 0)  # natural: wheel "up", content follows the finger down
        r = Rig(momentum=False, natural=False)
        r.swipe(20, 20)
        self.assertLess(r.total(), 0)

    def test_slow_drag_has_no_momentum(self):
        r = Rig()
        r.swipe(2, 150)
        r.idle(0.1)
        n = len(r.out)
        r.idle(1)
        self.assertEqual(len(r.out), n)

    def test_flick_glides_and_decays(self):
        r = Rig()
        r.swipe(40, 12)
        at_lift = r.total()
        r.idle(3)
        glide = r.total() - at_lift
        self.assertGreater(glide, at_lift)  # the glide carries farther than the stroke
        self.assertFalse(r.e.active())
        speeds = [abs(o[2]) for o in r.out if o[0] > r.now - 2.9]
        self.assertGreater(speeds[0], speeds[-1])

    def test_pause_before_lift_has_no_momentum(self):
        r = Rig()
        x, y = r.swipe(40, 12, lift=False)
        for _ in range(12):
            r.step({1: (x, y)})
        r.step({})
        r.idle(0.2)
        n = len(r.out)
        r.idle(1)
        self.assertEqual(len(r.out), n)

    def test_touch_stops_glide(self):
        r = Rig()
        r.swipe(40, 12)
        r.idle(0.1)
        r.step({2: (0, 0)})
        r.idle(0.1)
        n = len(r.out)
        for _ in range(60):
            r.step({2: (0, 0)})
        self.assertEqual(len(r.out), n)

    def test_click_stops_glide(self):
        r = Rig()
        r.swipe(40, 12)
        r.idle(0.1)
        r.step({}, click=True)
        r.idle(0.1)
        n = len(r.out)
        r.idle(1)
        self.assertEqual(len(r.out), n)

    def test_moving_the_mouse_stops_glide(self):
        r = Rig()
        r.swipe(40, 12)
        r.idle(0.1)
        for _ in range(6):
            r.step({}, pointer=10.0)
        n = len(r.out)
        r.idle(1)
        self.assertEqual(len(r.out), n)

    def test_jolt_at_lift_does_not_stop_glide(self):
        r = Rig()
        r.swipe(40, 12)
        for _ in range(4):
            r.step({}, pointer=20.0)  # within 60 ms of the lift
        n = len(r.out)
        r.idle(0.5)
        self.assertGreater(len(r.out), n)

    def test_repeated_flicks_build_speed(self):
        one = Rig(); one.swipe(40, 12); one.idle(3)
        two = Rig(); two.swipe(40, 12); two.idle(0.15); two.swipe(40, 12, tid=2); two.idle(3)
        self.assertGreater(two.total(), 1.6 * one.total())

    def test_axis_lock(self):
        r = Rig(momentum=False)
        r.step({1: (0, 0)})
        x = y = 0
        for _ in range(30):
            x += 6; y += 20  # mostly vertical, drifting sideways
            r.step({1: (x, y)})
        self.assertEqual(r.total(1), 0)
        self.assertGreater(r.total(2), 0)

    def test_horizontal(self):
        r = Rig(momentum=False)
        r.swipe(20, 20, axis="x")
        self.assertEqual(r.total(2), 0)
        self.assertLess(r.total(1), 0)  # natural: content follows the finger right
        r = Rig(momentum=False, horizontal=False)
        r.swipe(20, 20, axis="x")
        self.assertEqual(r.out, [])

    def test_resting_second_finger_is_ignored(self):
        r = Rig(momentum=False)
        y = 0
        r.step({1: (0, 0), 2: (300, 100)})
        for _ in range(20):
            y += 20
            r.step({1: (0, y), 2: (300, 100)})
        self.assertGreater(r.total(), 0)

    def test_fast_is_farther_than_slow_for_same_distance(self):
        slow = Rig(momentum=False); slow.swipe(4, 100)
        fast = Rig(momentum=False); fast.swipe(40, 10)
        self.assertGreater(fast.total(), 1.5 * slow.total())

    def test_kernel_scrolling_leaves_only_momentum(self):
        r = Rig()
        r.e.direct = False
        r.swipe(40, 12, lift=False)
        self.assertEqual(r.out, [])
        r.step({})
        r.idle(1)
        self.assertNotEqual(r.out, [])

    def test_finger_that_rested_does_not_scroll_until_lifted(self):
        r = Rig()
        for _ in range(60):  # 0.66 s lying still
            r.step({1: (0, 0)})
        y = 0
        for _ in range(30):  # then a clear slide
            y += 20
            r.step({1: (0, y)})
        r.step({})
        r.idle(1)
        self.assertEqual(r.out, [])
        r.swipe(20, 30)  # lifted and put down again: scrolls
        self.assertNotEqual(r.out, [])

    def test_rest_time_zero_lets_a_rested_finger_scroll(self):
        r = Rig(rest_time=0)
        for _ in range(60):
            r.step({1: (0, 0)})
        y = 0
        for _ in range(30):
            y += 20
            r.step({1: (0, y)})
        self.assertNotEqual(r.out, [])

    def test_other_finger_scrolls_while_one_rests(self):
        r = Rig()
        for _ in range(60):
            r.step({1: (-300, 0)})
        y = 0
        r.step({1: (-300, 0), 2: (200, 0)})
        for _ in range(30):
            y += 20
            r.step({1: (-300, 0), 2: (200, y)})
        self.assertNotEqual(r.out, [])

    def test_no_scroll_while_a_button_is_held(self):
        r = Rig()
        y = 0
        r.step({1: (0, 0)}, click=True, held=True)
        for _ in range(30):  # dragging a selection, the finger slides
            y += 20
            r.step({1: (0, y)}, pointer=3.0, held=True)
        r.step({})
        r.idle(1)
        self.assertEqual(r.out, [])

    def test_press_ends_a_scroll_without_glide(self):
        r = Rig()
        x, y = r.swipe(20, 20, lift=False)
        n = len(r.out)
        self.assertGreater(n, 0)
        for _ in range(20):
            y += 20
            r.step({1: (x, y)}, held=True)
        r.step({})
        r.idle(1)
        self.assertLessEqual(len(r.out), n + 1)

    def test_moving_the_mouse_ends_a_scroll(self):
        r = Rig()
        x, y = r.swipe(20, 20, lift=False)
        n = len(r.out)
        for _ in range(40):  # the hand pushes the mouse, the finger keeps sliding
            y += 20
            r.step({1: (x, y)}, pointer=15.0)
        r.step({})
        r.idle(1)
        self.assertLessEqual(len(r.out), n + 4)

    def test_small_mouse_wobble_does_not_end_a_scroll(self):
        r = Rig()
        x, y = r.swipe(20, 10, lift=False)
        n = len(r.out)
        for _ in range(30):
            y += 20
            r.step({1: (x, y)}, pointer=1.0)  # ~90 counts/s of wobble
        self.assertGreater(len(r.out), n + 20)

    def test_stopped_finger_does_not_scroll_as_it_lifts(self):
        r = Rig()
        x, y = r.swipe(-25, 20, lift=False)
        for _ in range(15):                      # the finger stops
            r.step({1: (x, y)})
        before = r.total()
        for wobble in (4, 9, 15, 6):             # the contact shifts as it lifts
            r.step({1: (x, y + wobble)})
        r.step({})
        r.idle(1.0)
        self.assertEqual(r.total(), before)

    def test_stopped_finger_scrolls_again_when_it_moves_on(self):
        r = Rig()
        x, y = r.swipe(-25, 20, lift=False)
        for _ in range(15):
            r.step({1: (x, y)})
        before = r.total()
        for _ in range(12):
            y -= 25
            r.step({1: (x, y)})
        self.assertGreater(abs(r.total() - before), 150)

    def test_slow_steady_scroll_is_not_taken_for_a_stop(self):
        r = Rig()
        x, y = r.swipe(-4, 150, lift=False)     # about 9 mm/s
        self.assertGreater(abs(r.total()), 0.8 * (150 * 4 - 36) * r.s.speed)

    def test_settling_off_keeps_the_old_behaviour(self):
        r = Rig(settle_time=0.0)
        x, y = r.swipe(-25, 20, lift=False)
        for _ in range(15):
            r.step({1: (x, y)})
        before = r.total()
        r.step({1: (x, y + 15)})
        r.step({1: (x, y + 15)})
        self.assertNotEqual(r.total(), before)


if __name__ == "__main__":
    unittest.main()
