<p align="center">
  <img src="docs/banner.png" alt="GHOSTGRID: offline AI photo geolocation & OSINT" width="100%">
</p>

<p align="center">
  <b>Drop in a photo. Get a map pin.</b><br>
  Offline image geolocation &amp; OSINT terminal for Linux. The AI runs on your own GPU.
</p>

<p align="center">
  <a href="https://ghostgrid.ghostgrid-site.workers.dev"><b>Website</b></a> ·
  <a href="https://ghostgrid.ghostgrid-site.workers.dev/dl/ghostgrid-1.0.0-1-any.pkg.tar.zst"><b>Download for Arch Linux</b></a> ·
  <a href="#install">Install</a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="https://ko-fi.com/metalmike17"><b>Support</b></a>
</p>

---

GHOSTGRID works out where a photo or video was taken. Four AI engines and a deep metadata reader each make their own
guess, then vote on a single answer shown on a map. Everything runs on your machine: photos are never uploaded.

<p align="center"><img src="docs/screenshots/scan.jpg" alt="A finished scan: every engine's guess on a map of Paris and a 100% exact verdict" width="100%"></p>

## Features

| | |
|---|---|
| 🛰 **AI location engines** | **GeoCLIP** predicts coordinates, **StreetCLIP** names the country and city, and a local **vision LLM** (Qwen2.5-VL) explains the clues it sees. A consensus score shows how far they agree. |
| 🧬 **Deep metadata** | **ExifTool** reads GPS, the direction the camera faced, the true capture time, editing software and hidden preview images that reveal a crop. Sweep whole folders to CSV/JSON, or scrub metadata from copies before you share. |
| 🔤 **Sign reader** | OCR pulls street names, phone numbers, web addresses and shop names from the picture and detects the language. |
| 🔍 **Zoom & enhance** | Box any sign or building, upscale and sharpen it, then scan just that region. |
| 🗺 **Compare view** | Check a guess against nearby street-level imagery (Mapillary) or satellite view: side by side, swipe or overlay, with the camera's view cone drawn on the map. |
| 🏙 **Street match** | Ranks every candidate pin by how closely nearby Mapillary street photos resemble your image, so a dozen guesses become one shortlist. |
| 🧪 **Forensics** | Is the photo real? Error-level analysis, cloned-region detection, JPEG quality and traces left by AI generators and editors (C2PA, Stable Diffusion, Photoshop…), with an optional AI-image classifier. |
| ☀️ **Sun & weather** | Measure a shadow and see where the sun sat at that angle, or test whether a claimed time and place fit. The weather check pulls the historical weather at each candidate (Open-Meteo) and rules out places where the sky, rain or snow can't match the photo. |
| 🎞 **Video** | Picks the sharpest frames from a clip, skips blurry and near-duplicate ones, and reads the GPS inside phone videos. |
| 🎯 **Duel** | A geography game against your own AI: five Mapillary street photos, 60 seconds each, closest pin wins. Famous cities, the whole world, or your own area. |
| 📁 **Case files** | Save images, results, notes and map markers, then export an HTML/PDF report. A **timeline** lines up every timestamp in the case (camera clock, GPS UTC, video, your assumed time) and flags clashes like a wrong camera clock. |
| 🕵️ **OSINT tools** | One-click installs for Sherlock, Maigret, Holehe, theHarvester, dnstwist and more, plus a Hunter.io company email panel, an IP & phone number lookup (phone parsing is fully offline) and an Instagram gallery. |
| 🔒 **Advanced OSINT (opt-in)** | **GHunt** (a Google account lookup) is off by default and hidden until you switch it on in SETTINGS. The server refuses it while it's off. |

## Screenshots

### Boot & home

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/boot.jpg" alt="Boot screen with the GHOSTGRID logo and system checks"></td>
    <td width="50%"><img src="docs/screenshots/home.jpg" alt="Home screen: drop zone, engines and world map"></td>
  </tr>
  <tr>
    <td align="center"><sub>The boot intro checks your GPU, AI engines and API keys</sub></td>
    <td align="center"><sub>Drop images or a video, pick engines, run the scan</sub></td>
  </tr>
</table>

### Image search

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/metadata.jpg" alt="Metadata panel: camera heading, capture time, editing software, hidden preview"></td>
    <td width="50%"><img src="docs/screenshots/sign-reader.jpg" alt="Sign reader finding Lisbon from a shop sign"></td>
  </tr>
  <tr>
    <td align="center"><sub>Deep metadata: heading cone, true UTC time, edits and a hidden preview that exposes a crop</sub></td>
    <td align="center"><sub>Sign reader: the street name, phone prefix and web domain point to Lisbon</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/zoom-enhance.jpg" alt="Zoom and enhance on a sign"></td>
    <td><img src="docs/screenshots/compare.jpg" alt="Compare view with satellite image and camera view cone"></td>
  </tr>
  <tr>
    <td align="center"><sub>Zoom &amp; enhance a region, then scan only that part</sub></td>
    <td align="center"><sub>Compare against satellite or street-level imagery</sub></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/sun-shadow.jpg" alt="Sun and shadow tool"></td>
    <td><img src="docs/screenshots/video-frames.jpg" alt="Video frame picker with blurry frames flagged"></td>
  </tr>
  <tr>
    <td align="center"><sub>Sun &amp; shadow: does the claimed time fit the light?</sub></td>
    <td align="center"><sub>Video frame picker: sharpest distinct frames chosen automatically</sub></td>
  </tr>
</table>

### Cases & reports

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/cases.jpg" alt="Case files tab"></td>
    <td width="50%"><img src="docs/screenshots/report.jpg" alt="Printable case report"></td>
  </tr>
  <tr>
    <td align="center"><sub>Every investigation saved locally</sub></td>
    <td align="center"><sub>One-click report with verdict, maps and evidence (print to PDF)</sub></td>
  </tr>
</table>

### OSINT

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/osint.jpg" alt="OSINT tab with installable tools, terminal and Hunter.io panel"></td>
    <td width="50%"><img src="docs/screenshots/instagram.jpg" alt="Instagram gallery tab"></td>
  </tr>
  <tr>
    <td align="center"><sub>Tool arsenal with a built-in terminal, plus Hunter.io company lookups</sub></td>
    <td align="center"><sub>Preview a public profile's posts as a gallery, download only what you pick</sub></td>
  </tr>
</table>

## Requirements

- Linux — the universal installer supports Debian/Ubuntu/Mint, Fedora, Arch/CachyOS/EndeavourOS/Manjaro and openSUSE (a native Arch package is also provided)
- **Full install:** an NVIDIA GPU is strongly recommended (CPU works, but slowly), and about 10 GB of free disk space for the AI libraries and models
- **Lite install:** any PC, about 1.3 GB. Everything except the AI engines (GeoCLIP, StreetCLIP, sign reading, street match, AI-image classifier): metadata, forensics, sun & weather, video, cases, maps, OSINT and the vision LLM via Ollama

## Install

**Arch-based (Arch, CachyOS, EndeavourOS, Manjaro)** — download the package from the [website](https://ghostgrid.ghostgrid-site.workers.dev) or the
[Releases](../../releases) page, then:

```bash
sudo pacman -U ghostgrid-*-any.pkg.tar.zst
```

**Any other distro (Debian/Ubuntu/Mint, Fedora, openSUSE):** grab the source and run the universal
installer. It installs a few small system tools for your distro, then sets things up exactly like the package:

```bash
git clone https://github.com/metalmike17/ghostgrid.git && cd ghostgrid
sudo packaging/install.sh            # tip: add --dry-run first to preview, change nothing
```

To remove it later: `sudo packaging/uninstall.sh`.

**Build the Arch package from source:**

```bash
git clone https://github.com/metalmike17/ghostgrid.git && cd ghostgrid
packaging/build-source.sh
cd packaging && makepkg -si
```

Open **GHOSTGRID** from your app menu (or run `ghostgrid`). The **first launch** opens a setup window that downloads
the libraries, one time: the **full** install (~8 GB) if it finds an NVIDIA GPU, the **lite** install (~1.3 GB) if not.
Switch any time with `ghostgrid --setup --full` or `ghostgrid --setup --lite`. Model weights download on the first scan.

Optional, for the vision LLM:

```bash
sudo pacman -S ollama-cuda       # or: ollama   (no NVIDIA GPU)
ollama pull qwen2.5vl:7b
```

## Usage

| Command | |
|---|---|
| `ghostgrid` | open the app window |
| `ghostgrid --browser` | run it in your web browser instead |
| `ghostgrid --setup` | repair / update the environment |
| `ghostgrid --setup --lite` | switch to the lite install (no AI models, runs on any PC) |
| `ghostgrid --setup --full` | switch to the full install (AI engines, NVIDIA GPU) |

API keys (Mapillary, Hunter.io, Shodan, ...) are optional and go in **SETTINGS → API KEYS**. They are stored only on
your machine in `~/.config/ghostgrid/keys.json`.

Your data lives in `~/GHOSTGRID/` (cases, downloads, OSINT reports in `~/GHOSTGRID/osint`) and `~/.config/ghostgrid/` (settings).

Tests (no models or network needed): `uv run --with pytest --no-project pytest tests`

## Support

GHOSTGRID is free and open, and always will be. If it saved you time or you just want to see it keep
improving, you can **[leave a tip on Ko-fi](https://ko-fi.com/metalmike17)** ☕ — it funds development
time and running costs. Starring the repo, reporting bugs and testing on other distros help just as much.

## Built with

[GeoCLIP](https://github.com/VicenteVivan/geo-clip) ·
[StreetCLIP](https://huggingface.co/geolocal/StreetCLIP) ·
[Qwen2.5-VL](https://ollama.com/library/qwen2.5vl) via [Ollama](https://ollama.com) ·
[ExifTool](https://exiftool.org) ·
[Mapillary](https://www.mapillary.com) ·
[Open-Meteo](https://open-meteo.com) ·
[OpenCV](https://opencv.org) ·
[EasyOCR](https://github.com/JaidedAI/EasyOCR) ·
[Leaflet](https://leafletjs.com) ·
[FastAPI](https://fastapi.tiangolo.com) ·
[Qt WebEngine (PySide6)](https://doc.qt.io/qtforpython-6/)

## Use it responsibly

GHOSTGRID is for verifying images, research, and finding places, not people. Don't use it to track, locate or
identify private individuals. The Advanced OSINT tools are for yourself, people who have given consent, and authorised
engagements only.

## License

GHOSTGRID is free for personal and non-commercial use under the
[PolyForm Non-Commercial License 1.0.0](License). You can use, share and modify it, but selling it or
using it as part of a paid product is not permitted. If it's useful, a [tip on Ko-fi](https://ko-fi.com/metalmike17) is always appreciated.
