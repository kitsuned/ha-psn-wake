# PSN Wake

> **AI slop disclaimer:** This integration was written by AI, not by a human. Use at your own risk.

Wake your **PlayStation 5 from rest mode over the internet** from Home Assistant.
Uses PlayStation Network, so Home Assistant and the console can be on different networks,
including behind NAT/CGNAT. No console IP, MAC address or port forwarding required.

One wake button per console, multiple PSN accounts, and automatic token refresh.
Real PS5 cloud wake has been confirmed in manual testing. PS4 is not supported.

## Requirements

- Home Assistant **2026.3+**.
- Enable **Settings → System → Remote Play → Enable Remote Play** on your PS5.
- Under **System → Power Saving → Features Available in Rest Mode**, enable
  **Stay Connected to the Internet** and **Enable Turning On PS5 from Network**.
- The console must be in rest mode and accessible through your PSN account.

## Installation

Copy `custom_components/playstation_cloud_wake` into your Home Assistant
`config/custom_components/` directory, then restart Home Assistant.

In HACS, add [this repository](https://github.com/kitsuned/ha-psn-wake) as a custom
repository of type **Integration**.

## Setup

1. Open **Settings → Devices & services → Add integration → PSN Wake**.
2. Follow the Sony sign-in link. Your password and 2FA are entered only on Sony's website.
3. Copy the complete resulting URL beginning with
   `https://remoteplay.dl.playstation.net/remoteplay/redirect`, including `code` and `state`.
4. Paste it into Home Assistant. Available PS5 consoles will be added automatically.

Tokens are stored by Home Assistant and refreshed automatically. If authorization is
revoked, Home Assistant will ask you to sign in again. Reload the integration to discover
new consoles. Keep Home Assistant configuration backups private: they contain PSN tokens.

## Usage

Press the console's **Wake up** button, or call it from an automation:

```yaml
action: button.press
target:
  entity_id: button.playstation_5_wake_up
```

Entity IDs depend on the console name and Home Assistant language. Alternatively,
select the console device in the **PSN Wake: Wake up** action:

```yaml
action: playstation_cloud_wake.wake_up
target:
  device_id: YOUR_DEVICE_ID
```

These actions can also be called by automations using Home Assistant's Telegram Bot integration.

Success means the command was submitted, not that console power was independently verified.
This integration cannot shut down the console or wake it from a fully powered-off state.
It uses private Sony APIs, which may change; avoid blindly retrying failed wake commands.

[Development and tests](docs/development.md) · [Protocol and sources](docs/protocol.md) ·
[AGPL-3.0 license](LICENSE) · [Attribution](NOTICE)

Independent project; not affiliated with Sony Interactive Entertainment.
