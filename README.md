# Hager EGN400 Home Assistant custom component

This repository contains a Home Assistant custom component that controls a
Hager EGN400 4-channel Bluetooth relay. It was built by reverse-engineering the
Hager Mood APK and verifying the protocol against `btsnoop_hci.log`.

It uses Home Assistant's Bluetooth stack and creates native switch entities.
No add-on, Docker image, or MQTT broker is needed.

## Layout

- `custom_components/hager_egn400/`
  - `manifest.json` – integration metadata, Bluetooth matcher, requirements
  - `__init__.py` – setup and unload
  - `config_flow.py` – config flow, Bluetooth discovery flow, options flow
  - `coordinator.py` – persistent BLE connection, polling and commands
  - `device.py` – BLE connection, pairing handshake, DTS authentication, channel I/O
  - `bluez.py` – temporary BlueZ Just Works pairing agent for local adapters
  - `protocol.py` – Hager CoAP-like frame encoding/parsing and CBOR payloads
  - `switch.py` – four native switch entities
  - `const.py`, `helpers.py` – constants and validation helpers
  - `translations/en.json` – UI strings
- `tests/` – protocol, helper and fake-BLE device tests

## Requirements

- Home Assistant with the **Bluetooth** integration configured.
- A connectable Bluetooth adapter or an ESPHome Bluetooth proxy that can reach
  the relay.
- Python dependencies `bleak`, `bleak-retry-connector`, and `dbus-fast`.
  Home Assistant already installs these with its Bluetooth integration; they
  are also listed in `manifest.json`.

## Installation

1. Copy the `custom_components/hager_egn400` folder into your Home Assistant
   configuration directory at `/config/custom_components/hager_egn400`.
2. Restart Home Assistant.
3. Go to **Settings -> Devices & services -> Add integration** and choose
   **Hager EGN400**.
4. Enter the relay Bluetooth address, a name, and the 6-character
   authentication key. Leave the key empty to generate a random key.
5. A Hager device advertising manufacturer ID `0x0506` is also offered through
   Bluetooth discovery. Confirm the discovered relay and its key.

## Options

Open the integration's **Configure** dialog to change:

- Authentication key (6 characters).
- Number of channels (1-4, default 4).
- Poll interval (5-3600 seconds, default 15).
- Physical button timeout (5-120 seconds, default 30).

Changing options reloads the integration.

## Pairing and authentication

- On the first connection to a local adapter, the component registers a
  temporary BlueZ `NoInputNoOutput` agent so Just Works LE pairing can finish,
  then connects with `pair=True`. The agent is removed after the connection
  attempt.
- If the relay accepts the stored authentication key, the component reads and
  writes the four output states.
- If the relay answers `4.01` or `4.12`, the component blinks the relay LED,
  sends a Home Assistant persistent notification, and waits for a physical
  button press on the relay. Press a button within the configured timeout.
  After confirmation, localization is switched off and normal operation starts.
- The connection stays open between polls. The Hager Mood phone app cannot use
  the relay at the same time while Home Assistant is connected.

## Protocol summary

- GATT service: `aa6310aa-2fdd-11e7-93ae-92361f002671`
  - RX / write: `aa6310aa-2fdd-11e7-93ae-92361f002672`
  - TX / indicate: `aa6310aa-2fdd-11e7-93ae-92361f002673`
- CoAP-like frames without a token:
  - Request `42 <code> <msgid:2> <options> [ff <payload>]`
  - Response `62 <code> <msgid:2> <options> [ff <payload>]`
  - Option 11 = 2-byte resource id, option 12 = content format,
    option 15 = query.
- Output state resource `0x1080`: GET query `00 <channel>` returns CBOR
  `81 <state>`; PUT query `00 <channel>` with CBOR `01`/`00` switches ON/OFF.
  States 1, 3, 5 are ON; states 0, 2, 4 are OFF.
- Authentication resource `0x0024` takes CBOR text of the 6-byte key.
  Physical flow uses resource `0x000F` (localize) and resource `0x0022`
  (physical action, query `00 <timeout:uint16>`).

## Tests

The tests do not need Home Assistant or a relay. They need `bleak`, `dbus-fast`
and `cbor2`:

```bash
python3 -m unittest discover -s tests -v
```

## Limitations

- The protocol and device tests pass against captured frames and a fake BLE
  client, but the component has not been run against a real EGN400 relay in
  this development environment.
- Test and example data use demo values (address `02:00:00:00:00:01`, key
  `abc123`). Do not use these values with a real relay.
- Local pairing depends on BlueZ and its D-Bus API. Pairing through an ESPHome
  Bluetooth proxy depends on the proxy firmware supporting pairing.
- If pairing fails, power-cycle the relay or remove its old bond from the phone
  or Bluetooth settings and try again.
