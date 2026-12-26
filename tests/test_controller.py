import pathlib
import re
import sys
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from sim import PKG, World, slug  # noqa: E402

ROOT = PKG.parents[1]
EXTERNAL = {
    "sensor.phase_a_current", "sensor.phase_b_current", "sensor.phase_c_current", "sensor.nordpool",
    "number.charge_current", "number.charge_limit", "switch.charge", "sensor.charging", "sensor.battery_level",
    "binary_sensor.charge_cable", "binary_sensor.status", "device_tracker.location", "sensor.speed", "sensor.odometer",
}
SERVICES = {"input_datetime.set_datetime", "number.set_value", "switch.turn_on", "switch.turn_off"}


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

    def test_raises_slowly(self):
        w = World(house=5, car_a=6, charging=True).run(600)
        ups = [c for c in w.commands if c[1] == "set_value"]
        self.assertEqual([c[2] for c in ups], [8, 10, 12, 14, 16])
        self.assertTrue(all(b[0] - a[0] >= 60 for a, b in zip(ups, ups[1:])))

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


class Gates(unittest.TestCase):
    def test_master_off_sends_nothing(self):
        self.assertEqual(World(on=("loadbalance",), charging=True, house=30).run(300).commands, [])

    def test_away_from_home_sends_nothing(self):
        w = World(home=False, charging=True, price=1.0, on=("master", "loadbalance", "spot"), house=30)
        self.assertEqual(w.run(600).commands, [])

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

    def test_sleeping_car_starts(self):
        self.assertTrue(World(awake=False).run(120).real_on)


if __name__ == "__main__":
    unittest.main()
