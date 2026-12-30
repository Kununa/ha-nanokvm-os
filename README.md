<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/nanokvm_os/brand/dark_icon@2x.png">
    <img src="custom_components/nanokvm_os/brand/icon@2x.png" alt="Icon: a monitor connected to a small box" width="128">
  </picture>
</p>

# NanoKVM OS for Home Assistant

[![Tests](https://github.com/Kununa/ha-nanokvm-os/actions/workflows/tests.yml/badge.svg)](https://github.com/Kununa/ha-nanokvm-os/actions/workflows/tests.yml)
[![Validate](https://github.com/Kununa/ha-nanokvm-os/actions/workflows/validate.yml/badge.svg)](https://github.com/Kununa/ha-nanokvm-os/actions/workflows/validate.yml)

> **Vibe coded, and only partly tested on a real device.** This integration was
> written almost entirely by an AI (Claude Code) from the NanoKVM OS API
> description and source code. Discovery, setup and the sensors were tried on a
> NanoKVM PCIe. The buttons,
> the camera, the switches, disk activity, typing, the video settings and firmware updates have only run against simulated answers. Use it at your own risk, and expect rough edges.

Monitors a NanoKVM that runs [NanoKVM OS](https://github.com/dormancygrace/NanoKVM-OS), the community firmware, shows the screen of the computer behind it, and presses its power and reset buttons.

**Using Sipeed's stock firmware?** This integration won't work with it. Use [homeassistant-nanokvm](https://github.com/chiconws/homeassistant-nanokvm) instead.

## Requirements

- Home Assistant 2026.10 or newer.
- A NanoKVM running NanoKVM OS. The API was checked against version 6.0.0.
- For the computer's power state and buttons: the ATX cable, including the power LED.

## Installation

### HACS

1. In HACS, open the menu and choose **Custom repositories**. Add `https://github.com/Kununa/ha-nanokvm-os` as an **Integration**.
2. Install **NanoKVM OS**, then restart Home Assistant.

### Manual

1. Copy `custom_components/nanokvm_os` to `/config/custom_components/nanokvm_os` on your Home Assistant host.
2. Restart Home Assistant.

## Setup

1. On the NanoKVM, go to **Settings → System → Users and security → Users → API tokens → Create a token** (`https://<your NanoKVM>/#/settings/system-users`). The token is shown only once.
2. In Home Assistant, go to **Settings → Devices & services**. If your NanoKVM is listed under **Discovered**, choose **Add**. Otherwise choose **Add integration → NanoKVM OS**. Then enter:
   - **Address** (not asked for a discovered device): for example `nanokvm.local`. HTTPS is used unless you type `http://`.
   - **API token**: starts with `nkt_`.
   - **Verify the TLS certificate**: off by default, because most devices use their own self-signed certificate. The connection is still encrypted, but Home Assistant can't tell whether it's talking to the real device, so only leave it off on a network you trust. Turn it on if your device has a trusted certificate.

Avoid `http://`: anyone on the way can read the token.

### If it isn't discovered

The NanoKVM announces itself through mDNS as `_nanokvm._tcp`. Check that:

- mDNS is on, on the NanoKVM under **Settings → Network → General**.
- Both devices are on the same network. Across VLANs, your router has to forward mDNS, including this service type.

You can always add it by its address instead.

### Which role to choose

| Role of the token | What you get |
|---|---|
| Viewer | Sensors, without the computer's power state, and the camera |
| **User** | Also the computer's power state and disk activity, typing text, its power switch, its power and reset buttons, and *Reset HDMI* |
| Administrator | Also the HDMI switch, the mouse jiggler, the video settings, firmware updates, *Reset USB* and *Restart NanoKVM* |

Pick the lowest role that does what you need.

## Entities

| Entity | Type | Notes |
|---|---|---|
| Computer power | Binary sensor | From the power LED. Unknown if **Host LEDs** is off on the NanoKVM |
| Disk activity | Binary sensor | From the disk LED, if it's connected. Goes on at once, and off after 30 seconds without activity. Unknown if **Host LEDs** is off on the NanoKVM |
| HDMI signal | Binary sensor | Unknown while HDMI capture is off, or may have stopped because nobody is watching |
| Num Lock, Caps Lock, Scroll Lock | Binary sensors | Unknown until the computer has reported them |
| Power button | Button | Short press |
| Force power off | Button | Holds the power button for 5 seconds. Disabled by default, because it cuts the power without a shutdown |
| Reset button | Button | |
| Reset HDMI | Button | Restarts HDMI capture |
| Reset USB | Button | Reconnects the emulated keyboard, mouse and other USB devices |
| Restart NanoKVM | Button | Restarts the NanoKVM, not the computer |
| IP address, CPU temperature, CPU usage, memory used, last boot | Sensors | Of the NanoKVM |
| System storage used, data storage used | Sensors | The `/` and `/data` partitions |
| Input resolution | Sensor | Size of the computer's picture. Unknown without an HDMI signal |
| Stream frame rate, stream bitrate, viewers | Sensors | Measured now. The bitrate covers H.264 and H.265 |
| Token role | Sensor | Role of the API token: Viewer, User or Administrator. Read when the integration starts |
| Power switch | Switch | Starts the computer, or asks it to shut down. See [below](#power-switch) |
| Firmware | Update | Shows and installs updates of NanoKVM OS. See [below](#firmware-updates) |
| Restart needed | Binary sensor | On if an installed update waits for a restart of the NanoKVM |
| HDMI capture | Switch | Turns HDMI capture on and off |
| Mouse jiggler | Switch | Moves the mouse a little when nobody uses it, so the computer stays awake. The interval and schedule are set on the NanoKVM |

### Camera

The *Screen* camera shows the computer's screen, with any role. Everyone who can use your Home Assistant can then see that screen, so disable the entity if you don't want that.

- **Live video** is WebRTC, without sound. It goes from the NanoKVM straight to your browser or app, so that has to reach the NanoKVM: away from home you need a VPN, for example.
- **The codec** is the NanoKVM's, shared by everyone who watches. If your browser can't play H.265 over WebRTC, set the codec to H.264.
- **Dashboard pictures** are small, at most 640x360. The `camera.snapshot` action takes a full-size picture, except while the computer sends 4K: then it's the small one.
- There's no picture while HDMI capture is off or the computer sends no signal.

You can't control the computer through the camera.

### Power switch

The switch presses the power button briefly, and only if the power LED says that the computer isn't in the wanted state yet.

- **Off** is a normal shutdown, never a forced one. The switch stays on until the computer is really off, and stays on if the computer ignores the button.
- It needs the power LED, so **Host LEDs** has to be on in the NanoKVM. If the state is unknown, nothing is pressed.
- What a short press does is set in the computer's operating system. It can also be sleep. If the power LED blinks during sleep, the state isn't reliable then.
- "Turn off everything" in an automation, a dashboard or a voice command can include this switch. Disable it, or hide it from your voice assistant, if you don't want that.

### Firmware updates

These need an Administrator token.

- **The NanoKVM looks for updates itself, once a day.** Home Assistant only reads the result. The state is unknown if this check is turned off on the NanoKVM, or hasn't run yet.
- **Between releases,** single packages can have updates. The version is then shown as, for example, `6.0.0 + 2 package updates`.
- **Installing** installs all available updates, including those of Alpine Linux packages, which can take several minutes. The connection can drop meanwhile. Don't cut the NanoKVM's power.
- **There's no undo from Home Assistant.** If **Install updates on trial** is on in the NanoKVM, Home Assistant refuses to install: such an update has to be confirmed on the NanoKVM within 15 minutes.
- **The NanoKVM isn't restarted by itself.** If *Restart needed* is on afterwards, press *Restart NanoKVM*.

### Typing text

The action `nanokvm_os.type_text` types a text on the computer's keyboard, for example from an automation. It needs a token with the role User or Administrator.

```yaml
action: nanokvm_os.type_text
data:
  text: |
    echo hello
  layout: de
```

- The text goes to whatever has the focus on the computer. A line break presses Enter.
- `layout` must match the computer's keyboard layout: `en_us` (default), `en_gb`, `de`, `fr`, `es`, `it`, `ru` or `ja`.
- `slow: true` helps if the computer misses keys.
- With several NanoKVMs, choose one with `config_entry_id`.
- It fails while someone controls the computer in a browser.
- Every user of your Home Assistant can call it. Automations store their text and show it in their traces, so be careful with passwords.

### Video settings

These need an Administrator token. They're the settings of the NanoKVM itself, shared by everyone who watches.

| Entity | Type | Notes |
|---|---|---|
| Monitor resolution | Select | What the NanoKVM's monitor offers the computer. Changing it briefly reconnects HDMI. Unknown while a portrait mode is set |
| Stream resolution | Select | Upper limit of the video sent to viewers |
| Frame rate | Select | Usually also sets the monitor's refresh rate, which can briefly reconnect HDMI |
| Bitrate | Select | Upper limit for H.264 and H.265 |
| Codec | Select | H.264 or H.265. H.264 can't be used for pictures larger than 2560x1440, such as 4K. Unknown until one was chosen or a stream runs |
| Transport | Select | Direct, WebRTC or MJPEG. Browsers can use their own choice |
| MJPEG quality | Number | |
| HDMI idle timeout | Number | Minutes without viewers until capture stops. 0 means never |

The selects only offer what your NanoKVM supports. On models that must be unplugged after a monitor change, Home Assistant refuses the change: make it on the NanoKVM's own settings page.

The device is polled every 30 seconds. The power and reset buttons are refused while someone controls the computer in a browser.

## Not included

There's no sound, live keyboard or mouse control, or control of other settings such as portrait modes, SSH and virtual drives.

## Changing the address or token

Use **Reconfigure** on the integration. If the token is revoked or expires, Home Assistant asks for a new one. After changing to a token with a different role, delete entities you no longer need.

## Development

Home Assistant doesn't run on Windows, so the tests run in a Linux container:

```sh
docker build -f Dockerfile.test -t nanokvm-os-test .
docker run --rm -v "${PWD}:/src:ro" nanokvm-os-test
```

On Linux or macOS you can also run them directly:

```sh
pip install -r requirements_test.txt
pytest
```

**Releasing:** GitHub → *Actions* → *Release* → *Run workflow*, enter the new version (e.g. `0.2.0`). The workflow runs the tests, sets the version in `manifest.json`, tags it, and publishes a release with `nanokvm_os.zip`, which HACS installs.

The PNGs in `custom_components/nanokvm_os/brand/` are generated from [`brand-src/icon.svg`](brand-src/icon.svg) with [`brand-src/make_brand.py`](brand-src/make_brand.py).

## Disclaimer

This is an unofficial project and isn't affiliated with or endorsed by the NanoKVM OS project or Sipeed. *NanoKVM* is a trademark of its respective owner.
