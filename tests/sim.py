"""Runs packages/ev_load_mgmt.yaml against a simulated house and car. Not a full Home Assistant."""
import ast
import datetime as dt
import functools
import pathlib
from types import SimpleNamespace as NS

import yaml
from jinja2 import Environment

PKG = pathlib.Path(__file__).parents[1] / "packages" / "ev_load_mgmt.yaml"
PHASES = ["sensor.phase_a_current", "sensor.phase_b_current", "sensor.phase_c_current"]
TESLA = ["switch.charge", "number.charge_current", "sensor.charging", "binary_sensor.status", "sensor.battery_level",
         "number.charge_limit", "binary_sensor.charge_cable", "device_tracker.location"]
BLE = {"charging": "switch.tesla_ble_charging", "state": "sensor.tesla_ble_charging_state",
       "current": "number.tesla_ble_charging_amps", "battery": "sensor.tesla_ble_battery",
       "limit": "number.tesla_ble_charge_limit", "cable": "binary_sensor.tesla_ble_charge_cable_connected",
       "asleep": "binary_sensor.tesla_ble_asleep", "home": "device_tracker.tesla_ble_location"}
T0 = dt.datetime(2026, 1, 15, 23, 0).timestamp()


class CommandFailed(Exception):
    """The action raised an error, or a wait timed out. Home Assistant ends the run there."""


def slug(name):
    out = "".join(c if c.isalnum() else "_" for c in name.lower())
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")


def number(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        if default is None:
            raise
        return default


def is_number(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


class World:
    def __init__(self, house=5.0, car_a=16, charging=False, awake=True, home=True, soc=50, price=0.05,
                 on=("master", "loadbalance"), fuse=25, margin=2, min_a=5, max_a=16, fail=(), car_max=16, budget=0.15, keep=False,
                 ble=False, fleet=True):
        self.t, self.s, self.house, self.fail = T0, {}, house, set(fail)
        self.draw = float(car_a) if charging else 0.0
        self.real_a, self.real_on, self.awake = float(car_a), charging, awake
        self.meter_ok, self.commands, self.pending, self.over, self.rejected = True, [], [], 0, 0
        self.pkg = yaml.safe_load(PKG.read_text())
        self.auto = self.pkg["automation"][0]
        self.refresh = next(a for a in self.pkg["automation"] if a["id"] == "evc_refresh")
        self.events, self.waiting, self.notes = [], [], []
        self.state_autos = [a for a in self.pkg["automation"] if any(t["trigger"] == "state" for t in a["triggers"])]
        self.online, self.saved, self.refreshes = True, {}, 0
        # Bluetooth: the link is up, commands get no answer, the car cannot be read, seconds until it answers
        self.ble, self.link, self.ble_lost, self.ble_deaf, self.ble_delay, self.ble_commands = ble, ble, False, False, 2, []
        self.fleet, self.soc, self.car_max, self.ble_refreshes = fleet, soc, car_max, 0
        self.ble_read = self.idle_since = T0
        self.env = Environment()
        self._jinja()
        for k in ("master", "loadbalance", "spot", "window"):
            self.set(f"input_boolean.evc_{k}_enable", "on" if k in on else "off")
        for k, v in dict(fuse_limit_a=fuse, margin_a=margin, min_a=min_a, max_a=max_a, spot_threshold_c=10).items():
            self.set(f"input_number.evc_{k}", str(float(v)))
        self.set("input_boolean.evc_keep_charging", "on" if keep else "off")
        self.set("input_datetime.evc_window_start", "22:00:00", timestamp=22 * 3600)
        self.set("input_datetime.evc_window_end", "07:00:00", timestamp=7 * 3600)
        self.set("input_datetime.evc_last_command", "x", timestamp=T0 - 9999)
        self.set("input_datetime.evc_meter_silent", "x", timestamp=T0 - 9999)
        for k in ("manual_stop", "own_stop"):
            self.set(f"input_boolean.evc_{k}", "off")
        self.set("input_datetime.evc_last_attempt", "x", timestamp=T0 - 9999)
        for k, v in dict(api_budget_day=budget, api_cost_today=0, failures=0).items():
            self.set(f"input_number.evc_{k}", str(v))
        self.set("sensor.nordpool", str(price))
        self.set("number.charge_current", str(car_a), max=car_max)
        self.set("switch.charge", "on" if charging else "off")
        self.set("binary_sensor.charge_cable", "on")
        self.set("device_tracker.location", "home" if home else "not_home")
        self.set("sensor.battery_level", str(soc))
        self.set("number.charge_limit", "80")
        self.poll(force=True)
        if not fleet:
            for e in TESLA:
                self.s.pop(e, None)
        if ble:
            self.ble_poll()
        self.meter()
        self.delay = {}
        self.templates(first=True)
        for s in self.s.values():
            s.last_changed = T0 - 9999

    # --- Home Assistant pieces
    def set(self, e, state, **attrs):
        old = self.s.get(e)
        if old and old.state != state and hasattr(self, "events"):
            self.events.append((e, old.state, state))
        self.s[e] = NS(state=state, attributes={**(old.attributes if old else {}), **attrs}, last_reported=self.t,
                       last_changed=self.t if not old or old.state != state else old.last_changed)

    def _jinja(self):
        w = self

        class States:
            def __call__(self, e):
                return w.s[e].state if e in w.s else "unknown"

            def __getitem__(self, e):
                return w.s.get(e)

        states = States()
        def ts(x):
            return x.timestamp() if hasattr(x, "timestamp") else float(x)
        def rnd(v, n=0, method="common"):
            v = float(v)
            return float(v // 1) if method == "floor" else round(v, n)
        self.env.globals.update(
            states=states, is_state=lambda e, v: e in w.s and w.s[e].state == v,
            state_attr=lambda e, a: w.s[e].attributes.get(a) if e in w.s else None,
            now=lambda: dt.datetime.fromtimestamp(w.t), as_timestamp=ts, is_number=is_number,
            today_at=lambda x: dt.datetime.fromtimestamp(w.t).replace(hour=int(x[:2]), minute=int(x[3:5]), second=0,
                                                                     microsecond=0))
        self.env.filters.update(float=number, int=lambda v, d=0: int(number(v, d)), round=rnd, states=states)
        self.env.tests["is_number"] = is_number
        self.compile = functools.lru_cache(None)(self.env.from_string)

    def render(self, x, v=None):
        if not isinstance(x, str) or ("{{" not in x and "{%" not in x):
            return x
        out = self.compile(x).render(**(v or {})).strip()
        try:
            return ast.literal_eval(out)
        except (ValueError, SyntaxError):
            return out

    def templates(self, first=False):
        for block in self.pkg["template"]:
            for kind, items in block.items():
                for i in items:
                    e = f"{kind}.{slug(i['name'])}"
                    v = {"this": self.s.get(e) or NS(state="unknown", attributes={})}
                    if "availability" in i and self.render(i["availability"], v) is not True:
                        self.set(e, "unavailable")
                        continue
                    val = self.render(i["state"], v)
                    attrs = {k: self.render(x, v) for k, x in i.get("attributes", {}).items()}
                    if kind == "binary_sensor":
                        d = i.get("delay_on")
                        if val is True and d and not first:
                            since = self.delay.setdefault(e, self.t)
                            h, m, s = map(int, d.split(":"))
                            val = self.t - since >= h * 3600 + m * 60 + s
                        elif val is not True:
                            self.delay.pop(e, None)
                        elif first:
                            self.delay[e] = self.t - 9999
                        val = "on" if val is True else "off"
                    self.set(e, str(val), **attrs)

    # --- car and house
    def poll(self, force=False):
        """Tesla Fleet polls every 10 minutes; a sleeping car keeps its old values."""
        if not self.fleet:
            return
        if not self.online:
            for e in TESLA:
                if self.s[e].state != "unavailable":
                    self.saved[e] = self.s[e].state
                    self.set(e, "unavailable")
            return
        for e, v in self.saved.items():
            self.set(e, v)
        self.saved = {}
        self.set("binary_sensor.status", "on" if self.awake else "off")
        if self.awake or force:
            self.set("sensor.charging", "charging" if self.real_on else "stopped")
            self.set("switch.charge", "on" if self.real_on else "off")
            self.set("number.charge_current", str(int(self.real_a)))
        for e in TESLA:
            self.set(e, self.s[e].state)                 # every entity is written again, changed or not

    def ble_poll(self):
        """Tesla BLE reads the car."""
        self.ble_read = self.t
        self.ble_values = dict(
            charging="on" if self.real_on else "off", state="Charging" if self.real_on else "Stopped",
            current=str(int(self.real_a)), battery=str(self.soc), limit="80", cable="on",
            asleep="off" if self.awake else "on", home="home")
        self.ble_show()

    def ble_show(self):
        """The entities are unavailable without the link. After that they first show the last values."""
        for k, e in BLE.items():
            if self.link:
                self.set(e, self.ble_values[k], stale=self.t - self.ble_read > 120, max=self.car_max)
            else:
                self.set(e, "home" if k == "home" else "unavailable")

    def ble_tick(self):
        """A charging car is read every 10 s and an idle one every 30 s. After 11 idle minutes it is
        read only every 11 minutes, so that it can fall asleep."""
        if self.ble_values["charging"] == "on":
            self.idle_since = self.t
        every = 10 if self.idle_since == self.t else 30 if self.t - self.idle_since < 660 else 660
        if self.awake and self.t - self.ble_read >= every and not self.ble_deaf:
            self.ble_poll()
        else:
            self.ble_show()

    def bluetooth(self, link):
        """The Bluetooth link goes down or comes back. The car is read 2 s after that."""
        self.link = link
        if link:
            self.pending.append((self.t + 2, self.ble_poll))
        self.ble_show()
        self.templates()

    def app(self, on):
        """The user starts or stops charging in the Tesla app; the wall connector sync tells at once."""
        self.real_on = on
        self.poll()
        if self.link:
            self.ble_poll()
        self.templates()

    def total(self):
        return self.house + self.draw

    def meter(self):
        if self.meter_ok:
            for i, p in enumerate(PHASES):
                self.set(p, f"{self.total() - i * 0.5:.2f}")

    def advance(self, seconds):
        for _ in range(int(seconds)):
            self.t += 1
            for p in [p for p in self.pending if p[0] <= self.t]:
                self.pending.remove(p)
                p[1]()
            goal = self.real_a if self.real_on else 0.0
            self.draw += max(-4, min(2, goal - self.draw))
            self.over = self.over + 1 if self.total() > number(self.s["input_number.evc_fuse_limit_a"].state) else self.over
            if int(self.t - T0) % 5 == 0:
                self.meter()
            if int(self.t - T0) % 600 == 0:
                self.poll()
            if self.link:
                self.ble_tick()
            self.templates()
            if int(self.t - T0) % 60 == 0:
                self.fire(self.refresh, "outage")
            self.state_triggers()

    def fire(self, auto, trigger_id, **trigger):
        v = {"trigger": NS(id=trigger_id, **trigger)}
        if all(self.render(c["value_template"], v) is True for c in auto.get("conditions", [])):
            self.sequence(auto["actions"], v)

    def state_triggers(self):
        """Runs the automations that listen to state changes, including "for"."""
        hit = lambda want, got: want is None or got == want or (isinstance(want, list) and got in want)
        events, self.events = self.events, []
        for e, old, new in events:
            for a in self.state_autos:
                for t in a["triggers"]:
                    if t["trigger"] == "state" and t["entity_id"] == e and hit(t.get("from"), old) and hit(t.get("to"), new):
                        h, m, s = map(int, t.get("for", "0:0:0").split(":"))
                        self.waiting.append((self.t + h * 3600 + m * 60 + s, e, new, self.s[e].last_changed, a, t["id"]))
        for w in [w for w in self.waiting if w[0] <= self.t]:
            self.waiting.remove(w)
            if self.s[w[1]].state == w[2] and self.s[w[1]].last_changed == w[3]:
                self.fire(w[4], w[5])

    def call(self, a, v):
        name = a["action"]
        if name.startswith("persistent_notification"):
            self.notes.append((name.split(".")[1], a["data"]["notification_id"]))
            return
        if name == "homeassistant.update_entity":
            self.refreshes += 1
            self.poll()
            self.templates()
            return
        target = self.render(a["target"]["entity_id"], v)
        if name == "button.press":
            self.ble_refreshes += 1
            self.ble_poll()
            self.templates()
            return
        if name.startswith("input_boolean."):
            self.set(target, "on" if name.endswith("on") else "off")
            return
        if name == "input_datetime.set_datetime":
            self.set(target, "x", timestamp=float(self.render(a["data"]["timestamp"], v)))
            return
        value = self.render(a["data"]["value"], v) if "data" in a else None
        if name == "input_number.set_value":
            self.set(target, str(float(value)))
            return
        if name == "number.set_value" and value > self.s[target].attributes["max"]:
            self.rejected += 1                           # Home Assistant refuses it, nothing is sent
            raise CommandFailed(name)
        if target in BLE.values():
            self.ble_call(name, value)
            return
        self.commands.append((int(self.t - T0), name.split(".")[1], value))
        self.advance(2 if self.awake else 20)
        if name in self.fail:
            raise CommandFailed(name)
        self.awake = True
        if name == "number.set_value":
            assert isinstance(value, int) and 0 <= value <= 48, value
            self.pending.append((self.t + 1, lambda: setattr(self, "real_a", float(value))))
            self.set(target, str(value))
        else:
            on = name == "switch.turn_on"
            self.pending.append((self.t + 1, lambda: setattr(self, "real_on", on)))
            self.set(target, "on" if on else "off")
        self.templates()

    def ble_call(self, name, value):
        """Returns at once. The car obeys a little later, and its data is read again after that."""
        if not self.link:
            raise CommandFailed(name)
        self.ble_commands.append((int(self.t - T0), name.split(".")[1], value))
        if self.ble_lost:
            return
        if name == "number.set_value":
            assert isinstance(value, int) and 0 <= value <= 48, value

        def obey():
            self.awake, self.idle_since = True, self.t
            if name == "number.set_value":
                self.real_a = float(value)
            else:
                self.real_on = name == "switch.turn_on"
        when = self.t + self.ble_delay + (0 if self.awake else 15)
        self.pending += [(when, obey), (when + 2, self.ble_poll)]

    def sequence(self, steps, v):
        for a in steps:
            if "condition" in a:
                if self.render(a["value_template"], v) is not True:
                    return False
            elif "if" in a:
                self.sequence(a["then"] if self.render(a["if"], v) is True else a.get("else", []), v)
            elif "choose" in a:
                for c in a["choose"]:
                    if self.render(c["conditions"], v) is True:
                        self.sequence(c["sequence"], v)
                        break
                else:
                    self.sequence(a.get("default", []), v)
            elif "delay" in a:
                h, m, s = map(int, a["delay"].split(":"))
                self.advance(h * 3600 + m * 60 + s)
            elif "wait_template" in a:
                assert a["continue_on_timeout"] is False
                end = self.t + float(self.render(a["timeout"]["seconds"], v))
                while self.render(a["wait_template"], v) is not True:
                    if self.t >= end:
                        raise CommandFailed("timeout")
                    self.advance(1)
            else:
                self.call(a, v)
        return True

    def run(self, seconds):
        end = self.t + seconds
        while self.t < end:
            self.advance(10 - int(self.t - T0) % 10)
            v = {}
            for k, x in self.auto["variables"].items():
                v[k] = self.render(x, v)
            try:
                self.sequence(self.auto["actions"], v)
            except CommandFailed:
                pass
        return self
