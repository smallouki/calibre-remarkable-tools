# Calibre reMarkable Tools

Three independent Calibre plugins for managing a reMarkable export workflow with local folders. No direct cloud API, no modification of reMarkable's internal document store and no additional Python packages.

## Plugins

| Plugin | Version | Purpose |
| --- | --- | --- |
| Paper Pro folder driver | 0.1.0 | Virtual device, EPUB/PDF |
| Paper Pro Move folder driver | 0.1.0 | Virtual device, EPUB/PDF |
| reMarkable Smart Export | 0.1.0 | EPUB-first export and conversion |

Minimum declared Calibre version: 9.18.0. The plugin metadata declares macOS, Linux and Windows; the workflow was manually verified by the user on macOS, not independently tested here on all platforms.

## Installation

1. Run `python3 build.py` from the repository root.
2. In Calibre, open Preferences → Plugins → Load plugin from file. Install the three ZIPs in `dist/` and restart Calibre.
3. Create local export folders for Paper Pro and Move. Use Connect/share → Connect to folder, selecting the matching virtual device type.
4. Select books in the library and invoke **reMarkable Smart Export**, rather than the standard Send to device action. Add the action to the toolbar in Preferences if necessary.
5. Confirm any EPUB conversions. Keep the same library and target device connected while conversions run.
6. Import exported files into the official reMarkable application manually. Connect handles device synchronization separately.

## Export policy

- Existing EPUB: send EPUB without format conversion.
- No EPUB but supported non-PDF source (e.g. AZW3 or MOBI): convert to EPUB even when a PDF exists.
- PDF with no supported non-PDF source: send PDF without conversion.
- No supported format: report the book as unavailable.

Converted EPUBs are added to the Calibre library; original formats remain. Calibre may update metadata during normal device transfer, so unconverted does not imply byte-identical. The Smart Export action uses the tablet output profile to avoid unnecessary image downscaling where possible; conversion fidelity depends on the source and Calibre. DRM-protected books are not supported by this workflow.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 build.py
```

The build script reads plugin versions from their metadata and generates deterministic ZIP archives with plugin files at the archive root. No Calibre installation is needed for these unit/static tests or builds. Running the actual plugins requires Calibre. GitLab CI runs tests and publishes the three ZIPs as job artifacts.

## Repository structure

```text
drivers/paper-pro/       Paper Pro plugin source
drivers/paper-pro-move/  Move plugin source
smart-export/            Action plugin and export policy
tests/                   Unit and static metadata tests
build.py                 Plugin packaging
.gitlab-ci.yml           CI pipeline
CHANGELOG.md             Version history
```

## Limitations

The driver screen metadata is not an implemented PDF conversion profile. Device-specific PDF pagination, margins, fonts and color optimization are future work. Existing PDFs are not automatically reformatted. The Smart Export plugin relies on Calibre GUI internals; upgrades to Calibre may require compatibility changes. Tests here do not execute Calibre GUI or device APIs. The original plugin sources are preserved unchanged from the working 0.1.0 archives.

## Licensing

No distribution license has been selected for this repository yet. The repository owner should choose and review a suitable license (including compatibility with Calibre's licensing) before public distribution. See `LICENSE-NOTICE.md`.
