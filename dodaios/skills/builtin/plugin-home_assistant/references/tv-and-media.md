# TVs and media players

Use this reference when the person asks about a TV, soundbar or streaming box: what it is showing, its volume or input, sound and picture modes, or a change to any of them. It is generic; facts about one installation belong in a personal skill, never here.

## What a TV looks like in Home Assistant

A TV is one **device** with several **entities**. The one to read and command is the `media_player.*` entity (`device_class: tv`). Integrations usually add a `remote.*` entity for raw remote-control keys and sometimes sensors or switches.

| Integration | How it talks to the TV | What it reports |
| --- | --- | --- |
| `samsungtv` (built in) | Local WebSocket remote API, UPnP | On/off, mute, source list. Usually no volume level, current app or modes. |
| `samsungtv_smart` (community, HACS) | Local WebSocket plus SmartThings cloud | Adds volume level, current source, running app, sound mode and picture mode when SmartThings sees the TV online. |
| `smartthings` (built in) | SmartThings cloud only | Volume, input and modes; no local key presses. |
| `webostv`, `androidtv_remote`, `cast`, `roku`, `braviatv` | Vendor protocols | Varies; always read the entity instead of assuming. |

Find the TV with `list_entities domain_filter=media_player` (or `query=tv`), then `get_state full_attributes=true`. `search_related` shows its device, area and any automation, script or scene that uses it.

## Reading the state

| Field | Meaning |
| --- | --- |
| `state` | `on`, `off`, `idle`, `playing`, `paused`, `standby` or `unavailable`. Many TVs report only `on`/`off`. |
| `volume_level` | 0.0 to 1.0. Say it as a percentage (0.75 → 75%). |
| `is_volume_muted` | Mute flag; independent of the volume level. |
| `source` / `source_list` | Current input and the inputs the integration offers. `source` can be a value outside `source_list` (for example a combined "TV/HDMI"). |
| `app_id`, `app_name`, `media_title` | The running app. An ID like `org.tizen.netflix-app` means the Netflix app on a Samsung Tizen TV. Name the app, not the ID, when answering. |
| `media_content_type` | `video`, `music`, `app`, `channel`… |
| `sound_mode` / `sound_mode_list` | Audio preset and the presets the TV accepts. |
| `picture_mode` / `picture_mode_list` | Picture preset; an integration-specific attribute, changed through that integration's own service. |
| `supported_features` | Bitmask of the `media_player` services this entity accepts (see below). |

A missing attribute means the integration does not report it. Never say "volume is 0" or "nothing is playing" because a field is absent; say the integration does not expose it.

## Decoding `supported_features`

Add up the flags that are set (for example 24509 = 16384 + 4096 + 2048 + 1024 + 512 + 256 + 128 + 32 + 16 + 8 + 4 + 1).

| Flag | Service | Flag | Service |
| --- | --- | --- | --- |
| 1 | `media_pause` | 2048 | `select_source` |
| 2 | `media_seek` | 4096 | `media_stop` |
| 4 | `volume_set` | 8192 | `clear_playlist` |
| 8 | `volume_mute` | 16384 | `media_play` |
| 16 | `media_previous_track` | 32768 | `shuffle_set` |
| 32 | `media_next_track` | 65536 | `select_sound_mode` |
| 128 | `turn_on` | 131072 | `browse_media` |
| 256 | `turn_off` | 262144 | `repeat_set` |
| 512 | `play_media` | 524288 | `join` / `unjoin` (grouping) |
| 1024 | `volume_up` / `volume_down` | | |

Shuffle, repeat and grouping are speaker features; a TV not offering them is normal, not a fault. A flag says the integration accepts the call, not that this TV model will act on it.

## Two integrations on one TV

Adding a second integration for the same TV usually attaches it to the same device, so the TV appears twice (for example `media_player.tv_x` and `media_player.room_tv_x`). Prefer the entity with the larger feature set and richer attributes, tell the person which one you used, and suggest disabling the poorer duplicate in Settings → Entities; the connector cannot disable entities.

## Commands

Before any change, read the state, confirm the services with `list_services domain=media_player` (and the integration's own domain, for example `samsungtv_smart`), name the exact entity and value, and ask. Change one thing at a time, then read the entity back.

| Want | Service and data |
| --- | --- |
| Set volume | `media_player.volume_set` with `volume_level` 0.0–1.0 |
| Step volume | `media_player.volume_up` / `volume_down` |
| Mute / unmute | `media_player.volume_mute` with `is_volume_muted: true/false` |
| Change input | `media_player.select_source` with a value from `source_list` |
| Sound preset | `media_player.select_sound_mode` with a value from `sound_mode_list` |
| Picture preset | the integration's service, for example `samsungtv_smart.select_picture_mode` with `picture_mode` from `picture_mode_list` |
| Open an app | `media_player.play_media` with `media_content_type: app` and the app's name from the integration's app list or its Tizen app ID (table below) |
| Play a YouTube video | `media_player.play_media` with `media_content_type: url`, `media_content_id: https://www.youtube.com/watch?v=<id>`, `enqueue: play` (`samsungtv_smart`; needs YouTube in its app list) |
| Remote key | `remote.send_command` with a key such as `KEY_HOME`, `KEY_RETURN`, `KEY_MUTE`, `KEY_VOLUP` (Samsung key names) |
| Off | `media_player.turn_off` |
| On | `media_player.turn_on`; on a Samsung TV in network standby, `remote.send_command` with `KEY_POWER` is faster and more reliable (only when the TV reads `off`: the same key turns a running TV off) |

Rules specific to media:

- **Volume is the risky one.** Never raise the volume by more than the person asked, never set a high level late at night without an explicit request, and prefer steps or a stated percentage over guesses.
- **Turning off interrupts whoever is watching.** Confirm even when the request is clear.
- **`turn_on` often fails.** A TV in network standby still answers on the network but reports `off`; `media_player.turn_on` can then time out, and Wake-on-LAN sent from Home Assistant in a Docker container does not reach the LAN. Sending the power key through the remote (`remote.send_command` with `KEY_POWER`) usually wakes a Samsung TV from network standby. Read the state back and report a non-response as unverified, never as success.
- **YouTube videos** on `samsungtv_smart`: `play_media` with `media_content_type: url`, a `youtube.com/watch?v=…` link and `enqueue: play` casts the video, but only when the YouTube app is in the integration's app list (options → advanced → app list, for example `YouTube: 111299001912`); otherwise the log says "Youtube app ID not available" and nothing plays. A channel page cannot be cast; play one of the channel's videos instead.
- **One call, then read back.** `turn_on` and `play_media` can block for a minute or return 200 at once without effect. Do not resend while the first call may still be running; read the state after about 5 seconds.
- **Art mode** (`set_art_mode` in `samsungtv_smart`) only works on Samsung The Frame models.

## Apps and YouTube

Tizen app IDs that launch these apps (checked on a 2023 Samsung TV; an app can have two IDs, and only the launch ID works in an app list):

| App | ID |
| --- | --- |
| YouTube | `111299001912` (shown running as `9Ur5IzDKqV.TizenYouTube`) |
| Netflix | `3201907018807` (SmartThings reports it running as `org.tizen.netflix-app`, which does not launch it) |
| Prime Video | `3201910019365` |
| Disney+ | `3201901017640` |
| Spotify | `3201606009684` |
| Samsung TV Plus | `HEPsqFNie0.tvplusstandalone` (often the app right after power-on) |

- **A channel cannot be cast, only a video.** For "put channel X on", play the channel's newest video unless the person names another. The channel's public feed `https://www.youtube.com/feeds/videos.xml?channel_id=<UC…>` lists its newest uploads; the first `<yt:videoId>` after the channel's own entry is the latest. Tell the person which video you chose.
- After a cast, `app_id` shows YouTube but `media_title` does not carry the video title; ask the person whether it started instead of claiming it plays.
- **Dead ends, do not retry them:** DIAL launch on port 8080 answers 403 on recent Samsung TVs; launching YouTube with a `v=` deep link through `run_app_remote` opens the app without playing; Wake-on-LAN sent from Home Assistant inside Docker does not reach the LAN.
- The connector cannot edit integration options or disable entities. Give the person the path: Settings → Devices & services → the integration → Configure (for `samsungtv_smart`: show advanced options → App list), or Settings → Entities → the entity → Enabled.

## Diagnosing

| Symptom | Likely cause | Check |
| --- | --- | --- |
| State flips on/off every few seconds | The TV sleeps its network in standby or the integration's ping is unreliable | `get_history`; suggest a reserved DHCP address and the TV's network-standby setting |
| `unavailable` | TV fully off, address changed, or integration not loaded | `get_overview`, `get_logs` |
| Volume, app or modes disappeared, local commands still work | The cloud link failed: device offline in SmartThings, or an expired SmartThings personal access token (newer tokens are short-lived, 24 h) | `get_logs` for SmartThings errors; recommend linking through the official SmartThings integration instead of a personal token |
| `samsungtv_smart` setup says the SmartThings TV ID is "not found" although the ID is correct | The integration checks the device health first; the TV shows OFFLINE in SmartThings | Get the TV online in SmartThings (signed in to the Samsung account, power-cycled), then retry |
| Command accepted, nothing changed | The TV ignored it in its current mode, or the cloud state lags | Read back after a few seconds; check `get_logbook` |
| `play_media` returns 200, nothing plays, log says "Youtube app ID not available" | YouTube is missing from the `samsungtv_smart` app list | `get_logs`; ask the person to add `YouTube: 111299001912` to the app list |
| `turn_on` call hangs, TV stays `off` | Network standby, no working Wake-on-LAN path | `get_state`; then `KEY_POWER` through the remote |
| `remote.*` entity is `unknown` | Normal until the first key is sent | No action |

Sources: [media player entity](https://developers.home-assistant.io/docs/core/entity/media-player/), [Samsung Smart TV integration](https://www.home-assistant.io/integrations/samsungtv/), [SmartThings integration](https://www.home-assistant.io/integrations/smartthings/), [SamsungTV Smart](https://github.com/ollo69/ha-samsungtv-smart).
