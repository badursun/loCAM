![loCAM, a self-hosted NVR that records Tapo and RTSP security cameras to a NAS](loCAM.png)

# loCAM: a lightweight self-hosted NVR for Tapo and RTSP cameras

**Local + Camera.** loCAM is a network video recorder (NVR) that saves your security cameras to a small NAS you already own, such as a WD My Cloud. There is no cloud, no subscription and no PC that has to stay on.

It is a single Python process that uses only the standard library, plus `ffmpeg`. It records six cameras around the clock on a WD My Cloud with a 32-bit ARM processor and 512 MB of RAM.

> **Status:** early, in daily use on one installation. The interface is in Turkish and the time zone is fixed to Istanbul (UTC+3) for now. See the [roadmap](#roadmap).

- [What it does](#what-it-does)
- [Compatibility](#compatibility)
- [Installation](#installation)
- [How it works](#how-it-works)
- [Settings](#settings)
- [Where things are stored](#where-things-are-stored)
- [Security and privacy](#security-and-privacy)
- [Development](#development)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

## What it does

**Recording**
- Records continuously, or only around motion, per camera.
- Copies the video without re-encoding it, so quality is untouched and the processor stays mostly idle.
- Writes ordinary MP4 files with readable names: `Kameralar/Entrance/2026-12-18/2026-12-18_14-30_Entrance.mp4`
- Reconnects by itself, and finds a camera again by MAC address when its IP changes.
- Deletes the oldest recordings when the space you set aside is full. Recordings you choose to keep are never deleted automatically.

**Finding footage**
- Search by camera and time range, grouped by day and hour.
- Filter by motion or person, as detected by the camera itself.
- Play in the browser, or download a selection as a ZIP. The ZIP includes a text file with the start time, end time and SHA-256 hash of every recording.

**Watching live**
- One camera or all of them at once, with a high-quality and full-screen view.
- A privacy curtain that pixelates every picture on screen while recording goes on.

**Managing cameras**
- Finds cameras on the network and shows their model where the camera reports it.
- Changes resolution and bitrate from the panel, with presets.
- Estimates how many days of footage fit, before you save a change.
- Keeps a history of motion, people, disconnections and setting changes.

## Compatibility

### Cameras

A camera needs **RTSP** to record. **ONVIF** is needed for motion events, model names and quality settings. The stream addresses are currently the ones Tapo uses (`/stream1` and `/stream2`), so other brands need code changes.

| Camera | Recording | Motion and person events | Quality settings |
|---|---|---|---|
| Tapo C220 (firmware 1.4.4) | Works | Works, see note 1 | Resolution works, bitrate not tested |
| Tapo C225 (firmware 1.3.2) | Works | Connects, no event seen yet | Resolution only, see note 2 |
| Tapo C510W (firmware 1.3.4) | Works | Works | Not tested |
| Other wired Tapo models | Expected to work | Not tested | Not tested |
| Battery-powered Tapo models | Most do not offer RTSP | No | No |

1. The C220 drops most event requests. loCAM keeps asking on the same subscription, so an event can arrive some seconds late.
2. The C225 accepts a bitrate change without applying it. loCAM detects this and offers resolution only.

### Recording device

| Device | Status |
|---|---|
| WD My Cloud, single bay, My Cloud OS 5 (ARMv7, 512 MB RAM) | In daily use |
| Other Linux devices with root access and Python 3.9 or newer | Expected to work, paths need adjusting |

### Browsers

Any current browser can search, play and download. Live view needs Media Source Extensions: current desktop browsers have it, iPhones need iOS 17.1 or newer.

Tried something else? Please open a [camera report](../../issues/new/choose).

## Installation

You need:
- root SSH access to the device
- Python 3.9 or newer on the device
- static `ffmpeg` and `ffprobe` builds for its processor
- an RTSP account on each camera. In the Tapo app: **camera settings > Advanced Settings > Camera Account**

In short:
1. Copy `ffmpeg`, `ffprobe` and the files in `app/` to the device.
2. Create a one-time setup code and start the panel.
3. Open `http://kamera.local:8090`, choose a password and add your cameras.
4. Schedule the start script, so loCAM comes back after a restart.

The full guide, including how to survive a restart on My Cloud OS 5, is in [docs/INSTALL.md](docs/INSTALL.md).

## How it works

```
Camera ──RTSP──> ffmpeg ──> 10-minute parts ──> MP4 + thumbnail ──> disk
   │                                                  │
   └──ONVIF events──> SQLite <────────────────────────┘
                         │
                     web panel ──> browser
```

- **Recorder.** One `ffmpeg` per camera copies the video and converts the sound to AAC. Parts are written as MPEG-TS, which survives a power cut, and become MP4 when complete.
- **Motion-only recording.** The stream is still received all the time, in 2-minute parts. A part is kept if there was an event during it or just before or after. If the camera's events cannot be read, **everything is kept**.
- **Events.** Detection runs on the camera. loCAM listens and marks the matching recordings.
- **Live view.** The stream is repackaged, not re-encoded. All cameras share one connection, and the work stops when nobody is watching.
- **Database.** SQLite holds the recording list, events and camera details. The video files are the source of truth: the list can be rebuilt from them at any time. The database is backed up daily and the last 7 backups are kept.

### Load on the device

Measured on the WD My Cloud with six cameras. Percentages are of one of its two cores.

| Work | Processor |
|---|---|
| Recording six cameras with sound | about 46% |
| Panel and event listening | about 2% |
| Live view, per camera | 2 to 3%, or about 7% in high quality |

Six cameras used about 53 GB per day in one 19-hour measurement. Your number depends on resolution, bitrate and how much moves in the picture.

## Settings

### Per camera

| Setting | What it does |
|---|---|
| Name and folder | Used in file names. Folders can be nested, such as `Entrance/Door` |
| Address and account | IP address and the camera's RTSP account |
| Recording | Continuous, or only around motion |
| Sound | On or off |
| Keep for | Number of days, or as long as there is space |
| Quality | Resolution and bitrate limit, or a preset: Best, Balanced, Longest |

Changing the name, folder or retention does not interrupt recording.

### Whole system

| Setting | Default | What it does |
|---|---|---|
| Space for recordings | 3000 GB | The oldest recordings are deleted above this |
| Retention goal | 30 days | The planner warns when the estimate falls below it |
| Motion and person events | On | Turn off to reduce load. New recordings are then not marked |
| Thumbnails | On | Turn off to reduce load |
| Database | Daily backup | Back up, restore, check and repair, or rescan the files |

loCAM also always leaves 150 GB of the disk free.

### Environment variables

| Variable | Default | What it does |
|---|---|---|
| `KP_ROOT` | `/mnt/HD/HD_a2` | Data disk. Recordings go to `Kameralar` inside it |
| `KP_BASE` | `$KP_ROOT/.kamera` | Program, settings, database and thumbnails |
| `KP_PORT` | `8090` | Panel port |

`device/baslat.sh` has its own copy of these paths at the top.

## Where things are stored

| Path | Contents |
|---|---|
| `Kameralar/<folder>/<date>/` | Recordings |
| `Kameralar/_Saklananlar/` | Recordings you chose to keep |
| `.kamera/ayar.json` | Settings and camera passwords, readable by root only |
| `.kamera/locam.db` | Recording list, events and camera details |
| `.kamera/yedek/` | Database backups |
| `.kamera/onizleme/` | Thumbnails |
| `.kamera/panel.log` | Log |

## Security and privacy

- The panel uses plain HTTP. **Do not expose it to the internet.** For remote access use a VPN such as Tailscale or WireGuard.
- The panel password is stored as a salted scrypt hash, and repeated wrong attempts are blocked for a few minutes.
- Camera passwords are stored on the device in a file only root can read. They are never shown in the panel, written to the log or passed on a command line.
- loCAM sends nothing to any outside service.
- Recording people, and sound in particular, is regulated in many countries. Following the rules where you live is your responsibility.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Development

```bash
python3 -m unittest discover tests   # needs no camera or ffmpeg
scripts/deploy.sh --dry-run          # shows what would change on the device
scripts/deploy.sh                    # tests, uploads, restarts and verifies
```

| Path | Contents |
|---|---|
| `app/panel.py` | Web server, recorder, live view and clean-up |
| `app/depo.py` | Database |
| `app/onvif.py` | Camera details, quality settings and events |
| `app/panel.html` | The whole interface, with no external files |
| `device/baslat.sh` | Start script for the device |

A change to `panel.html` alone is uploaded without restarting. A change to the Python files interrupts recording for about 20 seconds. If the new version does not start, the script goes back to the previous one.

## Roadmap

**Planned first**
1. **Xiaomi camera support.** Many Xiaomi models do not offer RTSP, so the first step is finding out which can be reached locally.
2. **Mobile app** for watching, searching and notifications.

**Next**
- Notifications when a camera stops recording, a person is seen outside working hours, or the disk reports a problem
- Timeline of the day with motion and people marked on it
- Smart retention that deletes uneventful footage first
- Settings suggested from a retention goal
- English interface, and a configurable time zone, local address and stream paths

Nothing here has a date. If something matters to you, say so in an issue.

## Contributing

Bug reports, camera reports and pull requests are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first. It explains what a useful report contains and what is expected of a pull request.

## License

[MIT](LICENSE). `ffmpeg` is not included and has its own license.

loCAM is an independent project. It is not affiliated with TP-Link, Tapo, Western Digital or Xiaomi.
