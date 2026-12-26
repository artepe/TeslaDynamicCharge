# Wireless EV Charging Load Management for Home Assistant (Tesla Fleet)

Control a Tesla's charging **entirely wirelessly** from Home Assistant — no
wallbox, no RS485, no CT clamp on the car cable. It uses the official
[Tesla Fleet](https://www.home-assistant.io/integrations/tesla_fleet/)
integration (cloud API with command signing) plus your existing whole-house
energy meter, and adds three independent, individually switchable control modes:

| Mode | What it does | Toggle |
|------|--------------|--------|
| **Dynamic load balancing** | Keeps the largest phase current below your main fuse by trimming the charge current in real time | `input_boolean.evc_loadbalance_enable` |
| **Spot-price control** | Only charges while the spot price is at or below your ceiling | `input_boolean.evc_spot_enable` |
| **Time window** | Only charges inside a start…end window (e.g. night tariff) | `input_boolean.evc_window_enable` |

A single **master switch** (`input_boolean.evc_master_enable`) arms the whole
thing. Everything ships **off by default** — nothing touches the car until you
turn it on.

> ⚠️ **Not a hardware safety device.** Load balancing is a *soft* cap enforced
> over a cloud API, so it reacts in seconds, not milliseconds. Keep a sensible
> margin and rely on a correctly sized fuse/breaker as the real protection.

---

## How it works

```
        ┌──────────────────────┐        spot price (Nord Pool)
        │  Home Assistant       │◀───────────────────────────────
        │                       │
 phase  │  sensor.house_max_    │        ┌───────────────────────┐
 meter ─▶  phase_current        │  set   │  Tesla Fleet API      │
(Shelly) │                      │  amps  │  (signed commands)    │
        │  automation:          │───────▶│                       │───▶ 🚗
        │  "EV charge controller"        │  number.charge_current │
        └──────────────────────┘        └───────────────────────┘
```

The controller runs every 20 s. The target charge current is computed
incrementally and is self-correcting, because the phase-current reading already
includes the car's own draw:

```
target = charge_current_now + (fuse_limit − margin − max_phase_current)
         clamped to [min_amps, max_amps]
```

It lowers current immediately when a phase approaches the fuse, and raises it
only within a deadband so it does not oscillate. Commands are skipped while the
car is asleep/offline (no wake spamming); a wake is attempted only when a
charge session should actually start.

---

## Requirements

- Home Assistant with the **Tesla Fleet** integration configured (see setup).
- A **Tesla Developer** account (free) and a public key hosted somewhere HTTPS —
  this guide uses [FleetKey.net](https://fleetkey.net), which hosts it for you.
- A **virtual key** paired to the vehicle (required for command signing on
  Model 3 / Y / newer S / X).
- A whole-house energy meter exposing **per-phase current** (e.g. Shelly Pro
  3EM) — only needed for the load-balancing mode.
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
1. Open <https://fleetkey.net>, which generates a key pair for you.
2. Register your domain / paste the generated **public key**, then create it.
   FleetKey serves it at `/.well-known/appconfig/com.tesla.3p.public-key.pem`.
3. In the Tesla Developer app, register that same domain.

### 3. Add the integration in Home Assistant
1. **Settings → Devices & Services → Add Integration → Tesla Fleet.**
2. When asked, add an **Application Credential** with your Client ID and Secret.
3. Complete the Tesla OAuth login in the browser.
4. Finish the domain registration step when prompted.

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
| `evc_min_a` | Pause below this current | 5 A |
| `evc_max_a` | Cap (respect the charger's own circuit!) | ≤ charging-circuit fuse |
| `evc_spot_threshold_c` | Charge at/below this price | 10 c/kWh |
| `evc_window_start/end` | Charging window | 22:00 → 07:00 |

> **Charger circuit vs. main fuse are two different limits.** If your charging
> socket is on a 16 A circuit, set `evc_max_a` to ~15 A to stay off the limit of
> *that* fuse; `evc_fuse_limit_a` protects the whole-house main fuse separately.

---

## Location logger

[`packages/tesla_location_logger.yaml`](packages/tesla_location_logger.yaml)
exposes the car's last known location, speed and odometer as a sensor and logs
each location change to the Logbook. Home Assistant's recorder keeps the history,
and a Map card shows the trail. Edit the `device_tracker` / sensor names at the
top of that file to match your vehicle.

---

## Files

```
packages/ev_load_mgmt.yaml          the three-mode charge controller
packages/tesla_location_logger.yaml location logging + map helpers
dashboards/ev_load_mgmt.yaml        Lovelace cards
```

## License

MIT — see [LICENSE](LICENSE). Not affiliated with or endorsed by Tesla, Inc.
"Tesla" is a trademark of Tesla, Inc.
