# Wireless EV Charging Load Management for Home Assistant (Tesla Fleet and Bluetooth)

> 🧪 **Beta.** Tested with one car in one house so far (see [Status](#status)). Stay near
> the car for the first charges, and please [report problems](https://github.com/artepe/TeslaDynamicCharge/issues).

> 💶 **This software is free, the Tesla API is not always.** Tesla gives every developer
> account a credit of 10 USD a month. If your use goes over it and you have added a payment
> method, **Tesla bills you**. The bill comes from Tesla, never from the author of this
> project, who receives nothing. You use your own Tesla developer account and are
> responsible for its costs. See [What it costs](#what-it-costs).
> Commands over [Bluetooth](#bluetooth-optional) cost nothing.

Control a Tesla's charging **entirely wirelessly** from Home Assistant — no
wallbox, no RS485, no CT clamp on the car cable. It uses the official
[Tesla Fleet](https://www.home-assistant.io/integrations/tesla_fleet/)
integration (cloud API with command signing) plus your existing whole-house
energy meter. If Home Assistant can hear the car over Bluetooth, the commands go
[straight to the car](#bluetooth-optional) and the cloud is only the backup. It adds
three independent, individually switchable control modes:

| Mode | What it does | Toggle |
|------|--------------|--------|
| **Dynamic load balancing** | Keeps the largest phase current below your main fuse by trimming the charge current in real time | `input_boolean.evc_loadbalance_enable` |
| **Spot-price control** | Only charges while the spot price is at or below your ceiling | `input_boolean.evc_spot_enable` |
| **Time window** | Only charges inside a start…end window (e.g. night tariff) | `input_boolean.evc_window_enable` |

A single **master switch** (`input_boolean.evc_master_enable`) arms the whole
thing. Everything ships **off by default** — nothing touches the car until you
turn it on.

> ⚠️ **Not a hardware safety device.** Load balancing is a *soft* cap enforced
> over Bluetooth or a cloud API, so it reacts in seconds, not milliseconds. Keep a sensible
> margin and rely on a correctly sized fuse/breaker as the real protection.

---

## How it works

```
        ┌──────────────────────┐        spot price (Nord Pool)
        │  Home Assistant      │◀───────────────────────────────
        │                      │
 phase  │  sensor.phase_a/b/c_ │   1.   ┌────────────────────────┐
 meter ─▶  current              │───────▶│  Bluetooth (optional)  │───▶ 🚗
(Shelly)│                      │        └────────────────────────┘
        │  automation:         │   2.   ┌────────────────────────┐
        │  EV charge controller│───────▶│  Tesla Fleet API       │───▶ 🚗
        └──────────────────────┘        │  (signed commands)     │
                                        └────────────────────────┘
```

The controller runs every 10 s. The target charge current is computed
incrementally and is self-correcting, because the phase-current reading already
includes the car's own draw:

```
target = charge_current_now + (fuse_limit − margin − max_phase_current)
         clamped to [min_amps, max_amps]
```

- **Lowering** happens at once. Raising waits for 2 minutes of room for 3 A more.
  Both leave 1 A spare, so small load changes need no new command.
- **The car's own limit** counts: the current never goes above what the car or cable allows.
- **Starting** needs 5 minutes of room for the minimum current. The first current
  is calculated without the car: `fuse_limit − margin − max_phase_current`.
- **Pausing:** if even the minimum current does not fit for a minute, charging
  stops. At or over the fuse limit it stops without that wait.
- **Never pause** (`evc_keep_charging`, off by default): load balancing then only lowers
  the current to the minimum and never stops the charge. Something else in the house has
  to yield, or the fuse stays overloaded. A notification comes after two minutes over the
  limit. Price and time window still stop the charge.
- **Silent meter:** after a minute the current drops to the minimum, after 3 minutes
  charging stops. It does not restart on old data, and the current is raised again only
  15 minutes after the meter was last silent.
- **Stopped by hand:** a charge you stop in the Tesla app, in the car or in Home Assistant
  is not started again until you start it, unplug the cable, or turn the master switch off
  and on. A notification tells about it.
- **Only at home:** nothing is sent unless the car's tracker says `home`, so
  charging elsewhere is left alone. This needs the location scope.
- **Few commands:** Home Assistant polls the car only every 10 minutes. A start is
  tried at most every 5 minutes, or every 15 minutes when the car sleeps.
- **Failed commands** are repeated after 20 s, 1, 2 and 5 minutes, then every 15 minutes.
  After three failures in a row Home Assistant shows a notification.
- **Internet outage:** without Bluetooth nothing can be lowered or stopped while the
  connection is down. With the master switch on, the car's data is fetched again every minute
  for the first hour, so control returns about a minute after the connection does.
- **Daily budget:** when `evc_api_budget_day` is used up, nothing is started or raised
  through the cloud until midnight. Lowering and stopping always work.

While the master switch is on, charging you start by hand is also stopped when the
price or time window does not allow it. Turn the master switch off to override.

---

## Bluetooth (optional)

With the [Tesla BLE](https://github.com/yoziru/ha-tesla-ble) integration Home Assistant talks
to the car directly, without internet, Tesla's cloud or the API bill.

| | Tesla Fleet only | With Bluetooth |
|---|---|---|
| Command | 0.001 USD, wake-up 0.02 USD | free |
| Car's data while charging | every 10 minutes | every 10 seconds |
| Internet or Tesla's cloud down | nothing can be controlled | works |

How the two work together:

- **Bluetooth first.** After each command the controller waits until the car's own data shows
  the change. Without that, the next try goes through the cloud about 20 seconds later.
- **The newest data wins.** When the link is lost, the last values stay in use until the cloud
  has been asked, which happens after a minute. An old cloud value never replaces a newer one.
- **Tesla Fleet is still useful:** it is the backup, and it knows where the car is. Bluetooth
  works without it too, but then nothing can be controlled while the link is down.
- `sensor.ev_car` shows the way in use: `bluetooth`, `cloud` or `offline`.

### What you need

- A Bluetooth adapter in Home Assistant that can connect to the car where it charges. The
  Raspberry Pi's own adapter has been enough at about -80 dBm, with one break of 23 seconds in
  the first charge. If the signal is weaker, move the adapter closer to the car.
- Bluetooth proxies are not a way out yet: Shelly devices cannot connect to the car at all, and
  Tesla BLE 1.1.15 [drops commands](https://github.com/yoziru/ha-tesla-ble/issues/55) sent
  through an ESPHome proxy.
- A key card of the car, and a few minutes in the car.
- One free connection. The car accepts three at a time, and phones and watches use them too.

### Set it up

1. Install **Tesla BLE** from *Settings → Marketplace* (from HACS in Home Assistant 2026.10
   and older) and add your car. Choose **Charging controls** as the key's access: such a key
   cannot unlock or start the car.
2. Sit in the car, start the pairing, put the key card on the centre console and approve the
   new key on the screen. If the connection drops, press **Pair vehicle** and try again. That
   button is disabled by default. The car lists its keys under *Controls → Locks*, and the key
   can be removed there.
3. Walk away and check that the car still **locks itself**. One owner has
   [reported](https://github.com/yoziru/esphome-tesla-ble/issues/312) that it no longer did so
   reliably after a key like this was added.
4. In `packages/ev_load_mgmt.yaml` replace `tesla_ble_` with your car's prefix, for example
   `tesla_123456_`, and reload YAML. In the optional wall connector package too.
5. Check that `binary_sensor.ev_bluetooth_ready` is on and that every value in the `data` of
   `sensor.ev_car` is right.

Home Assistant keeps the private key of this Bluetooth key in its configuration, so it is also
in your backups.

---

## What it costs

Tesla bills API use and gives each account a 10 USD discount every month. Prices in
December 2026 ([developer.tesla.com](https://developer.tesla.com/)): data request 0.002,
command 0.001 and wake-up 0.02 USD.

| Use | Roughly per month |
|-----|-------------------|
| Polling, car awake 11 h a day | 4 USD |
| Polling, car always awake (Sentry Mode) | 9 USD |
| This controller, charging every night | 2 USD, never more than about 31 × `evc_api_budget_day` |
| This controller over Bluetooth | 0 USD, a little if the link drops |

The budget covers only this controller's commands and is an estimate. Polling by Home
Assistant is not included. Check the real usage on the Tesla developer dashboard.

**When the 10 USD credit is used up**, it depends on your Tesla developer account:

- **No payment method** (or a billing limit of 0): Tesla closes the API until the next
  month. You are not billed.
- **Payment method and a higher billing limit:** Tesla bills the excess to you, up to the
  limit you set.

To avoid bills, do not add a payment method, or keep the billing limit at 0. Tesla can
change its prices and credit at any time, so check
[Tesla's billing page](https://developer.tesla.com/docs/fleet-api/billing-and-limits).

> ⚠️ **If Tesla closes the API during a charge** and you do not use Bluetooth, the charge
> continues at its last current, and nothing here can lower or stop it. Use the Tesla app or
> the car.

---

## Status

**Beta.** Tested live with a Model 3, a Gen 3 Wall Connector, a Shelly Pro 3EM and a
3 × 25 A main fuse on Home Assistant 2026.12. The current was lowered in about 15 seconds
in a real overload, and raised again when there was room. Over Bluetooth the new current was
in use 6 to 9 seconds after the command, both when lowering and when raising. With the wall
connector sync, a stop in the Tesla app was noticed in 4 seconds, and the controller left the
charge stopped. The logic is also tested against a simulated house and car.

Not tested with a real car yet: long-term use, price and time window control, starting,
stopping and waking the car over Bluetooth, other models, other meters, and single-phase homes.

**Known limitations**

- Without Bluetooth everything goes through Tesla's cloud, and without internet nothing can be
  controlled.
- Without Bluetooth: if Home Assistant restarts while the car sleeps, the car's data is unknown
  and charging is not started until the car wakes up, for example when you open the Tesla app.
- A charge started in the Tesla app can go unnoticed for about 10 minutes without the optional
  wall connector sync, also with Bluetooth: an idle car is read rarely so that it can fall
  asleep. A stop is noticed in seconds with Bluetooth, otherwise in 10 minutes.
- With solar panels or a battery, many meters show exported current as a positive number.
  The controller then sees load that is not there and lowers the current for no reason.
- One car only.

---

## Requirements

- Home Assistant 2024.10 or newer (tested with 2026.12) with the **Tesla Fleet** integration configured (see setup).
- A **Tesla Developer** account (free) and a public key hosted somewhere HTTPS —
  this guide uses [FleetKey.net](https://fleetkey.net), which hosts it for you.
- A **virtual key** paired to the vehicle (required for command signing on
  Model 3 / Y / newer S / X).
- For Bluetooth, see [what you need](#what-you-need).
- A whole-house energy meter exposing **per-phase current** (e.g. Shelly Pro
  3EM) — only needed for the load-balancing mode. It should report at least every
  10 seconds. A slower meter reacts slower, and one slower than a minute keeps the
  current low. In a single-phase home, use the same
  sensor for all three phases.
- A **spot-price** sensor in EUR/kWh (e.g. the Nord Pool integration) — only
  needed for the spot-price mode.

---

## Setup

### 1. Create a Tesla Developer app
1. Sign in at <https://developer.tesla.com> and create an application.
2. Note the **Client ID** and **Client Secret** (keep the secret private).
3. Add an **Allowed Origin**: `https://fleetkey.net`
4. Add a **Redirect URI**: `https://my.home-assistant.io/redirect/oauth`
5. Enable all scopes you need (vehicle data + vehicle commands).

### 2. Host your public key (FleetKey.net)
1. Open <https://fleetkey.net> and reserve a domain. Keep the page open for step 3.
2. Paste the **public key that Home Assistant shows** during step 3. Home Assistant
   creates the key pair itself (`config/tesla_fleet.key`), and a key from anywhere
   else will not match. FleetKey serves the public key at
   `/.well-known/appspecific/com.tesla.3p.public-key.pem`.
3. In the Tesla Developer app, register that same domain.

### 3. Add the integration in Home Assistant
1. **Settings → Devices & Services → Add Integration → Tesla Fleet.**
2. When asked, add an **Application Credential** with your Client ID and Secret.
3. Complete the Tesla OAuth login in the browser.
4. Enter your domain, copy the public key that is shown to FleetKey, and finish
   the registration.

### 4. Pair the virtual key
Open the virtual-key link for your app on the phone that has the Tesla app
(`https://tesla.com/_ak/<your-domain>`), and approve pairing in the car.
Without this, read-only data works but **commands are rejected**.

### 5. Install this package
1. Make sure your `configuration.yaml` loads packages:
   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```
2. Copy [`packages/ev_load_mgmt.yaml`](packages/ev_load_mgmt.yaml) into your
   `packages/` folder.
3. **Edit the entity names at the top of the file** to match your own meter and
   spot-price sensors (see the `>>> EDIT THESE` block).
4. Reload YAML (Developer Tools → YAML → *Input helpers*, *Template entities*,
   *Automations*) or restart Home Assistant.

### 6. Add the dashboard (optional)
Copy the cards from [`dashboards/ev_load_mgmt.yaml`](dashboards/ev_load_mgmt.yaml)
into a Lovelace view.

### 7. Enable and tune
Set your limits, then flip on the modes you want:

| Helper | Meaning | Suggested start |
|--------|---------|-----------------|
| `evc_fuse_limit_a` | Main fuse size per phase | your main fuse (e.g. 25 A) |
| `evc_margin_a` | Headroom kept below the fuse | 2 A |
| `evc_min_a` | Charging pauses if this does not fit | 5 A |
| `evc_max_a` | Cap (respect the charger's own circuit!) | ≤ charging-circuit fuse |
| `evc_spot_threshold_c` | Charge at/below this price | 10 c/kWh |
| `evc_api_budget_day` | Daily limit for command cost, USD | 0.15 |
| `evc_window_start/end` | Charging window | 22:00 → 07:00 |

> **Charger circuit vs. main fuse are two different limits.** If your charging
> socket is on a 16 A circuit, set `evc_max_a` to ~15 A to stay off the limit of
> *that* fuse; `evc_fuse_limit_a` protects the whole-house main fuse separately.

> **Another controller on the same meter?** Charging fills the phase up to
> `fuse_limit − margin`. If a heat pump controller, for example, only recovers below
> 20 A, choose a margin that leaves the phase under that, or it stays limited for the
> whole charge.

> **Choose `evc_max_a` for an outage too.** The car keeps its last current while the
> connection is down, so a lower maximum leaves more room for the house.

**Test before you trust it:** turn on load balancing, start charging, switch on a
large load and check that the current drops within about half a minute. With Bluetooth,
check also that `evc_api_cost_today` stays at 0: if it grows, commands do not get through
over Bluetooth.

---

## Location logger

[`packages/tesla_location_logger.yaml`](packages/tesla_location_logger.yaml)
exposes the car's last known location, speed and odometer as a sensor and logs
each location change to the Logbook. The recorder keeps the history (10 days by
default), and a Map card shows the trail. Edit the `device_tracker` / sensor names at the
top of that file to match your vehicle.

---

## Files

```
packages/ev_load_mgmt.yaml          the three-mode charge controller
packages/ev_wall_connector_sync.yaml notices charging started in the Tesla app (optional)
packages/tesla_location_logger.yaml location logging + map helpers
dashboards/ev_load_mgmt.yaml        Lovelace cards
tests/                              simulated house and car, reference check
```

Run the tests with `pip install jinja2 pyyaml` and
`python -m unittest discover -s tests`. They run the real package file against a
simulated house and car, which is not the same as a full Home Assistant.

## Reporting problems

Open an [issue](https://github.com/artepe/TeslaDynamicCharge/issues) with your Home
Assistant version, car, meter, and the trace of **EV charge controller** (Settings →
Automations → EV charge controller → Traces). Remove the car's location, VIN and tokens first.

## License

MIT — see [LICENSE](LICENSE). Free to use, without any warranty and at your own risk. Not affiliated with or endorsed by Tesla, Inc.
"Tesla" is a trademark of Tesla, Inc.
