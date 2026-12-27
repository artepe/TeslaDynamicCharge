import pathlib
import re
import sys
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from sim import PKG, T0, TESLA, World, slug  # noqa: E402

ROOT = PKG.parents[1]
EXTERNAL = {
    "sensor.phase_a_current", "sensor.phase_b_current", "sensor.phase_c_current", "sensor.nordpool",
    "number.charge_current", "number.charge_limit", "switch.charge", "sensor.charging", "sensor.battery_level",
    "binary_sensor.charge_cable", "binary_sensor.status", "device_tracker.location", "sensor.speed", "sensor.odometer",
    "binary_sensor.tesla_wall_connector_contactor_closed",
}
SERVICES = {"input_boolean.turn_on", "input_boolean.turn_off", "input_datetime.set_datetime", "input_number.set_value",
            "number.set_value", "switch.turn_on", "switch.turn_off"}


class References(unittest.TestCase):
    def test_every_referenced_entity_exists(self):
        made = set()
        for f in (ROOT / "packages").glob("*.yaml"):
            p = yaml.safe_load(f.read_text())
            for d in ("input_boolean", "input_number", "input_datetime"):
                made |= {f"{d}.{k}" for k in p.get(d, {})}
            for b in p.get("template", []):
                made |= {f"{k}.{slug(i['name'])}" for k, items in b.items() for i in items}
        rx = r"\b(?:input_boolean|input_number|input_datetime|binary_sensor|sensor|number|switch|device_tracker|button)\.[a-z0-9_]+"
        for f in [*(ROOT / "packages").glob("*.yaml"), *(ROOT / "dashboards").glob("*.yaml")]:
            code = "\n".join(line.split("#")[0] for line in f.read_text().splitlines())
            self.assertEqual(set(re.findall(rx, code)) - made - EXTERNAL - SERVICES, set(), f.name)


class Balancing(unittest.TestCase):
    def test_start_current_leaves_room_for_the_house(self):
        w = World(house=15, car_a=16).run(120)          # old setpoint 16 A, room for 8 A
        self.assertEqual(w.commands[:2], [(10, "set_value", 8), (12, "turn_on", None)])
        self.assertEqual(w.over, 0)

    def test_load_step_is_cut_quickly(self):
        w = World(house=5, car_a=16, charging=True).run(60)
        self.assertEqual(w.commands, [])
        w.house = 14                                     # 30 A on a 25 A fuse
        w.run(120)
        self.assertLessEqual(w.over, 30)
        self.assertLessEqual(w.total(), 23)
        self.assertTrue(w.real_on)

    def test_pauses_when_minimum_does_not_fit_and_resumes_later(self):
        w = World(house=5, car_a=16, charging=True)
        w.house = 20
        w.run(300)
        self.assertFalse(w.real_on)
        w.house = 5
        w.run(240)
        self.assertFalse(w.real_on)                      # not before 5 minutes of room
        w.run(200)
        self.assertTrue(w.real_on)

    def test_raises_once_after_two_minutes_of_room(self):
        w = World(house=14, car_a=9, charging=True).run(300)
        self.assertEqual(w.commands, [])
        w.house = 5
        w.run(100)
        self.assertEqual(w.commands, [])
        w.run(500)
        self.assertEqual([c[1:] for c in w.commands], [("set_value", 16)])
        self.assertLessEqual(w.total(), 23)

    def test_short_dips_in_house_load_do_not_raise(self):
        w = World(house=14, car_a=9, charging=True)
        for _ in range(10):
            w.house = 5
            w.run(90)
            w.house = 14
            w.run(60)
        self.assertEqual(w.commands, [])

    def test_steady_house_sends_no_commands(self):
        self.assertEqual(World(house=7, car_a=16, charging=True).run(1800).commands, [])

    def test_silent_meter_drops_to_minimum_then_stops(self):
        w = World(house=5, car_a=16, charging=True)
        w.meter_ok = False
        w.run(60)
        self.assertEqual(w.commands[0][1:], ("set_value", 5))
        w.run(180)
        self.assertFalse(w.real_on)
        w.run(1200)
        self.assertEqual(len(w.commands), 2)             # no restart on old data


class NeverPause(unittest.TestCase):
    def test_minimum_current_is_kept_when_it_does_not_fit(self):
        w = World(house=17.5, car_a=8, charging=True, margin=5, keep=True).run(1800)
        self.assertTrue(w.real_on)
        self.assertEqual([c[1:] for c in w.commands], [("set_value", 5)])

    def test_same_load_pauses_without_the_option(self):
        self.assertFalse(World(house=17.5, car_a=8, charging=True, margin=5).run(600).real_on)

    def test_current_returns_when_there_is_room(self):
        w = World(house=22, car_a=10, charging=True, max_a=10, keep=True).run(300)
        self.assertEqual((w.real_on, w.real_a), (True, 5))
        w.house = 10
        w.run(180)
        self.assertEqual(w.real_a, 10)

    def test_silent_meter_keeps_the_minimum(self):
        w = World(house=5, car_a=16, charging=True, keep=True)
        w.meter_ok = False
        w.run(900)
        self.assertEqual((w.real_on, w.real_a), (True, 5))

    def test_start_uses_the_margin_but_not_more_than_the_fuse(self):
        w = World(house=18, margin=5, keep=True).run(120)
        self.assertEqual((w.real_on, w.real_a, w.over), (True, 5, 0))
        self.assertEqual(World(house=20, margin=5, keep=True).run(900).commands, [])

    def test_price_still_stops(self):
        w = World(charging=True, price=0.30, keep=True, on=("master", "loadbalance", "spot")).run(60)
        self.assertFalse(w.real_on)


class Lowering(unittest.TestCase):
    def test_lowers_only_as_much_as_needed(self):
        w = World(house=10, car_a=15, charging=True).run(120)      # 25 A, limit 23 A
        self.assertEqual([c[1:] for c in w.commands], [("set_value", 12)])


class ManualStop(unittest.TestCase):
    def test_stop_in_the_app_is_respected_until_started_again(self):
        w = World(house=5, car_a=16, charging=True).run(1200)
        w.app(False)
        w.run(4 * 3600)
        self.assertEqual(w.commands, [])
        self.assertIn(("create", "evc_manual"), w.notes)
        w.app(True)
        w.run(60)
        self.assertEqual(w.s["input_boolean.evc_manual_stop"].state, "off")
        w.house = 15
        w.run(60)
        self.assertTrue(w.commands)                      # balancing works again

    def test_stop_in_home_assistant_is_respected(self):
        w = World(house=5, car_a=16, charging=True).run(1200)
        w.real_on = False
        w.set("switch.charge", "off")
        self.assertEqual(w.run(3600).commands, [])

    def test_unplugging_or_master_switch_allows_a_new_start(self):
        for e, states in (("binary_sensor.charge_cable", ("off", "on")), ("input_boolean.evc_master_enable", ("off", "on"))):
            w = World(house=5, car_a=16, charging=True).run(1200)
            w.app(False)
            w.run(600)
            for state in states:
                w.set(e, state)
                w.run(30)
            w.run(600)
            self.assertTrue(w.real_on, e)

    def test_own_stop_is_not_taken_for_a_manual_one(self):
        w = World(house=5, car_a=16, charging=True, price=0.30, on=("master", "loadbalance", "spot")).run(1300)
        self.assertFalse(w.real_on)
        self.assertEqual(w.s["input_boolean.evc_manual_stop"].state, "off")
        w.set("sensor.nordpool", "0.05")
        self.assertTrue(w.run(120).real_on)

    def test_stop_soon_after_an_automatic_start_is_respected(self):
        w = World(house=5).run(120)
        self.assertTrue(w.real_on)
        n = len(w.commands)
        w.app(False)
        self.assertEqual(len(w.run(3600).commands), n)

    def test_failed_start_is_tried_again(self):
        w = World(house=5)
        w.run(20)
        w.real_on, w.pending = False, []                 # the car accepted the start but did nothing
        w.run(900)
        self.assertTrue(w.real_on)

    def test_full_battery_is_not_a_manual_stop(self):
        w = World(house=5, car_a=16, charging=True).run(1200)
        w.real_on = False
        w.set("switch.charge", "off")
        w.set("sensor.charging", "complete")
        w.run(60)
        self.assertEqual(w.s["input_boolean.evc_manual_stop"].state, "off")


class SlowMeter(unittest.TestCase):
    def world(self, every, **kw):
        class Slow(World):
            def meter(self):
                if int(self.t - T0) % every == 0 or not hasattr(self, "delay"):
                    super().meter()
        return Slow(**kw)

    def test_no_swinging_with_a_slow_meter(self):
        self.assertEqual(self.world(40, house=5, car_a=16, charging=True).run(3600).commands, [])
        w = self.world(120, house=5, car_a=16, charging=True).run(3600)
        self.assertLessEqual(len(w.commands), 10)

    def test_same_overload_is_cut_only_once(self):
        w = self.world(40, house=5, car_a=16, charging=True).run(120)
        w.house = 10                                     # 26 A, limit 23 A
        w.run(300)
        self.assertEqual([c[1:] for c in w.commands], [("set_value", 12)])


class Outage(unittest.TestCase):
    def outage(self, seconds, **kw):
        """Internet fails just before a poll while the car charges at 15 A, then the house load rises."""
        w = World(house=5, car_a=15, charging=True, margin=5, max_a=15, **kw).run(590)
        w.online = False
        w.run(20)
        w.house = 14
        w.run(seconds)
        w.online, w.over = True, 0
        return w

    def test_current_is_cut_soon_after_the_connection_returns(self):
        w = self.outage(120)
        self.assertEqual(w.s["switch.charge"].state, "unavailable")
        w.run(120)
        self.assertLessEqual(w.total(), 20)
        self.assertLessEqual(w.over, 90)                 # was up to 10 minutes
        self.assertTrue(w.real_on)

    def test_no_refresh_when_data_is_there_or_master_is_off(self):
        self.assertEqual(World(house=7, charging=True).run(900).refreshes, 0)
        self.assertEqual(self.outage(900, on=("loadbalance",)).refreshes, 0)

    def test_refresh_stops_after_an_hour(self):
        self.assertLessEqual(self.outage(3 * 3600).refreshes, 60)


class Gates(unittest.TestCase):
    def test_master_off_sends_nothing(self):
        self.assertEqual(World(on=("loadbalance",), charging=True, house=30).run(300).commands, [])

    def test_away_from_home_sends_nothing(self):
        w = World(home=False, charging=True, price=1.0, on=("master", "loadbalance", "spot"), house=30)
        self.assertEqual(w.run(600).commands, [])

    def test_unknown_car_after_a_restart_sends_nothing(self):
        w = World()
        for e in TESLA:
            w.set(e, "unknown")
        w.poll = lambda force=False: None
        self.assertEqual(w.run(900).commands, [])

    def test_expensive_price_stops_once(self):
        w = World(charging=True, price=0.30, on=("master", "loadbalance", "spot")).run(900)
        self.assertEqual([c[1] for c in w.commands], ["turn_off"])

    def test_unknown_price_does_not_start(self):
        self.assertEqual(World(price="unavailable", on=("master", "spot")).run(300).commands, [])

    def test_window_closed(self):
        w = World(on=("master", "window"))
        w.set("input_datetime.evc_window_start", "01:00:00", timestamp=3600)
        self.assertEqual(w.run(300).commands, [])

    def test_full_battery_does_not_start(self):
        self.assertEqual(World(soc=80).run(300).commands, [])

    def test_without_load_balancing_uses_maximum(self):
        w = World(car_a=6, on=("master",), max_a=13).run(60)
        self.assertEqual(w.commands[0][1:], ("set_value", 13))
        self.assertTrue(w.real_on)


class CommandEconomy(unittest.TestCase):
    def test_start_is_sent_once_although_status_is_polled_every_ten_minutes(self):
        w = World(house=7).run(1500)
        self.assertEqual([c[1] for c in w.commands].count("turn_on"), 1)

    def test_failed_current_command_never_starts_charging(self):
        w = World(house=15, fail=("number.set_value",)).run(1200)
        self.assertNotIn("turn_on", [c[1] for c in w.commands])
        self.assertLessEqual(len(w.commands), 4)         # one try per 5 minutes

    def test_sleeping_car_is_tried_every_15_minutes_at_most(self):
        w = World(awake=False, fail=("number.set_value",))
        w.run(1700)
        self.assertLessEqual(len(w.commands), 2)

    def test_retries_back_off_when_every_command_fails(self):
        w = World(house=8, car_a=15, charging=True, margin=5, fail=("number.set_value",)).run(3600)
        self.assertLessEqual(len(w.commands), 9)         # was 360
        self.assertGreaterEqual(len(w.commands), 5)      # but it keeps trying
        self.assertGreater(float(w.s["input_number.evc_failures"].state), 2)

    def test_one_lost_command_is_repeated_within_half_a_minute(self):
        w = World(house=5, car_a=16, charging=True, fail=("number.set_value",))
        w.house = 14
        while not w.commands:
            w.run(10)
        w.fail.clear()
        w.run(40)
        self.assertLess(w.real_a, 16)
        self.assertEqual(float(w.s["input_number.evc_failures"].state), 0)

    def test_current_never_exceeds_what_the_car_allows(self):
        w = World(house=2, car_a=10, car_max=13).run(600)
        self.assertTrue(w.real_on)
        self.assertEqual((w.real_a, w.rejected), (13, 0))

    def test_budget_blocks_starts_and_raises_but_not_lowering_or_stopping(self):
        def spent(**kw):
            w = World(car_a=9, budget=0.05, **kw)
            w.set("input_number.evc_api_cost_today", "0.05")
            w.set("input_datetime.evc_last_attempt", "x", timestamp=w.t - 60)
            return w
        self.assertEqual(spent(house=5).run(900).commands, [])
        w = spent(house=5, charging=True).run(900)
        self.assertEqual(w.commands, [])
        w.house = 15                                     # 24 A, limit 23 A
        w.run(60)
        self.assertEqual(w.commands[0][1], "set_value")
        self.assertLess(w.real_a, 9)
        w.house = 22
        w.run(300)
        self.assertFalse(w.real_on)

    def test_budget_starts_again_the_next_day(self):
        w = World(budget=0.05)
        w.set("input_number.evc_api_cost_today", "0.05")
        w.set("input_datetime.evc_last_attempt", "x", timestamp=w.t - 60)      # 23:00
        self.assertEqual(w.run(3500).commands, [])
        self.assertTrue(w.run(300).real_on)
        self.assertLess(float(w.s["input_number.evc_api_cost_today"].state), 0.01)

    def test_cost_counts_commands_and_wake_ups(self):
        w = World(house=7, awake=False).run(300)
        self.assertEqual([c[1] for c in w.commands], ["set_value", "turn_on"])
        self.assertAlmostEqual(float(w.s["input_number.evc_api_cost_today"].state), 0.022)

    def test_car_that_never_charges_stays_within_the_budget(self):
        class Refuses(World):
            def advance(self, seconds):
                super().advance(seconds)
                self.real_on = False
        w = Refuses(house=2, budget=0.05)
        w.run(3 * 3600)                                  # 23:00-02:00, two calendar days
        self.assertLessEqual(len(w.commands) * 0.001, 0.05 * 2 + 0.004)

    def test_sleeping_car_starts(self):
        self.assertTrue(World(awake=False).run(120).real_on)


if __name__ == "__main__":
    unittest.main()
