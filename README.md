# Calibre reMarkable Tools

Calibre plugins for local reMarkable export and scoped Cloud access. The Cloud plugin ZIP bundles its platform-specific Rust adapter, so Calibre users install and configure one plugin without a separate adapter build.

## Plugins

| Plugin | Version | Purpose |
| --- | --- | --- |
| Paper Pro folder driver | 0.1.0 | Virtual device, EPUB/PDF |
| Paper Pro Move folder driver | 0.1.0 | Virtual device, EPUB/PDF |
| reMarkable Smart Export | 0.1.33 | EPUB-first export, offline help, Cloud sync, duplicate review, device-format column and opt-in automatic tag additions |
| reMarkable Cloud | 0.2.29 | Calibre-owned account onboarding, bundled Cloud adapter, device view, original EPUB/PDF download, upload and recoverable trash |

Minimum declared Calibre version is 9.18.0. The local export plugins declare macOS, Linux and Windows. The Cloud driver declares macOS, Linux and Windows; live Calibre verification is currently on macOS, while Linux and Windows package builds run in GitHub Actions.

## Installation

Prebuilt bundles for Calibre users are published on the [GitHub Releases page](https://github.com/smallouki/calibre-remarkable-tools/releases). Download the bundle matching the computer running Calibre (`macos-arm64` for Apple Silicon, `linux-x86_64` for 64-bit Linux, or `windows-x86_64` for 64-bit Windows), extract it, and install the Cloud driver and Smart Export plugin ZIPs from its `plugins/` directory. No Rust toolchain is needed on the Calibre computer.

1. Download and extract the platform-matching bundle from GitHub Releases.
2. In Calibre, open Preferences → Plugins → Load plugin from file. Install `remarkable_cloud_driver_*.zip` and `remarkable_smart_export_*.zip` from the extracted `plugins/` directory, then restart Calibre.
3. Use **Bei reMarkable anmelden** from the Smart Export menu to connect the account and select the Cloud folder.
4. Select books in the library and invoke **reMarkable Smart Export**, rather than the standard Send to device action. Add the action to the toolbar in Preferences if necessary.
5. Confirm any EPUB conversions. Keep the same library and Cloud device connected while conversions run.

For source builds, run `python3 build.py` from the repository root. Building requires Rust/Cargo and creates bundles for the current OS and architecture. The separate Paper Pro and Paper Pro Move folder drivers are included in the bundle for users who prefer local export folders; those exports must be imported into the official reMarkable application manually.

## Help in Calibre

Open the **reMarkable Smart Export** menu and choose **Hilfe zu reMarkable Smart Export** for the offline guide. It explains the export choices, Cloud reconciliation, tags, reading data and duplicate review. The guide is bundled in the plugin and works without an Internet connection.

For an individual setting or button, choose **Kontexthilfe (Umschalt+F1)** from the same menu, then click the control. Short tooltips are also available by hovering over supported controls. On macOS keyboards that capture F1 for brightness, use the menu item instead of the keyboard shortcut.

## Cloud device

The download bundle contains the platform-matching `remarkable_cloud_driver`
ZIP under `plugins/`. It
contains both the Calibre driver and the native Cloud adapter. In Calibre,
customize the **reMarkable Cloud** device plugin, load the available folders,
choose a folder such as `/Bücher`, and enable the connection. For a fresh
connection, click **Mit reMarkable verbinden …** in
the driver settings. Calibre opens reMarkable's device-connect page; enter the
one-time code shown there into Calibre. The account password stays on
reMarkable's website. Calibre stores the resulting device token in a private
file in its own configuration directory, then loads the folder list. Calibre
uses only this Calibre-owned token. [Cloud adapter setup](remarkable-tagger/README.md#install-in-the-existing-project)

The device view includes EPUBs and PDFs in the selected folder and its active
descendants. Calibre's **Add books to library** action prepares source files
through the device driver. Document tags appear in the device metadata. The
driver supports reading, downloading, uploading selected books and moving
selected Cloud documents to the recoverable Trash. Smart Export provides the
reviewed book reconciliation, tag sync and reading-state actions.

The managed Calibre text column `#remarkable_cloud_formats` (`reMarkable-Formate`)
lists active remote formats such as `EPUB, PDF` for each linked Calibre book.
For libraries with a verified Cloud mapping, startup creates the column once
and then refreshes it automatically from the same in-memory Cloud inventory used by the device
driver. It does not make a second Cloud inventory request. A manual refresh is
also available in the menu. Calibre requires a restart after first creating the
column; add it to the book list through **Add your own columns** if it is hidden.

In Calibre's device view, **Remove books from device** moves selected Cloud
documents to reMarkable's recoverable Trash. The driver validates each selected
Cloud ID, format, revision and configured-folder scope immediately before the
change. It does not permanently purge files.

Open **Abgleich prüfen** from the **reMarkable Smart Export** toolbar menu to
review the first tag reconciliation. Select a matching local report generated by
`remarkable_tools.cloud_mapping`. The preview rechecks Calibre and Cloud file
hashes, then shows which tags each side can add. **Abgleich anwenden** applies
the reviewed additions after confirmation. The adapter verifies Cloud
revisions, commits the Cloud changes against the checked generation, and
verifies both sides before the plugin saves the common tag baseline. Tag
removals and unsupported labels remain visible for review.

After the first manually confirmed baseline, **Tags jetzt abgleichen** starts a
visible Calibre job. The same additive reconciliation can run at startup when
**Bestätigte Tags beim Calibre-Start automatisch ergänzen** is enabled in Smart
Export preferences. It only uses confirmed book links, verifies the Cloud
revision and original-file hash before applying, and never propagates deletions.
Skipped links, removed tags and unsupported values are written to a per-run
report. The setting is off by default.

Unresolved Cloud books can be handled in the same preview: leave a case open,
import it as a separate book, add its format to a selected Calibre book, or
manually link it to a Calibre book. Manual links preserve existing files and
require a separate confirmation; duplicate imports are explicitly labeled.
The same Calibre book may be linked once per format, so separate EPUB and PDF
Cloud documents can belong to one Calibre entry. Conflicting Cloud documents
are identified per book and excluded from the current batch while other valid
actions continue. After import, the dialog refreshes the inventory and tag
preview automatically, reusing already downloaded source files. Tag changes
can be applied to verified links while unresolved or stale books remain
excluded. Cloud revisions and selected Calibre targets are rechecked before any write.

## Export policy

- Existing EPUB: send EPUB without format conversion.
- No EPUB but supported non-PDF source (e.g. AZW3 or MOBI): convert to EPUB even when a PDF exists.
- PDF with no supported non-PDF source: send PDF without conversion.
- No supported format: report the book as unavailable.

Converted EPUBs are added to the Calibre library; original formats remain. Calibre may update metadata during normal device transfer, so unconverted does not imply byte-identical. The Smart Export action uses the tablet output profile to avoid unnecessary image downscaling where possible; conversion fidelity depends on the source and Calibre. DRM-protected books are not supported by this workflow.

## Development

From the repository root, with Python 3.10 or later:

```sh
python3 -B -m unittest discover -s tests -v
python3 -B build.py
python3 -B build.py --output-dir /tmp/remarkable-plugins
```

Unit tests use the Python standard library. Building the Cloud ZIP additionally requires Rust/Cargo and packages a native adapter for the build machine's OS and architecture. Create release ZIPs on each supported platform; do not distribute a platform-mismatched Cloud ZIP. If Calibre CLI tools are available on `PATH` or in `/Applications/calibre.app`, the test suite also creates disposable libraries. Plugin installation and virtual folder transfer tests require Calibre 9.18.0 or later. These tests use an isolated Calibre configuration. The Smart Export test exercises the action with GUI and job-manager boundaries substituted.

GitLab CI runs the Python suite, compares two independent Linux builds byte for byte and publishes the four plugin ZIPs plus the single-download bundle as job artifacts. Calibre integration tests skip on runners without Calibre. ZIP entries use fixed timestamps and permissions. The Smart Export ZIP embeds the common export policy.

GitHub Actions runs the unit suite, builds reproducible macOS ARM64, Linux x86_64 and Windows x86_64 bundles, and exposes each bundle as a downloadable workflow artifact for 30 days. Pushing a `calibre-*` tag runs the same checks and publishes all three bundles as persistent assets on the matching GitHub Release.

## Library Inventory

Run from the repository root on macOS or Linux with Python 3.10+ and Calibre's `calibre-debug` installed. Automatic discovery uses the active and recently used paths saved by local Calibre. For libraries absent from those settings, supply each path explicitly.

```sh
python3 -B -m remarkable_tools inventory --output-dir ./inventory-output
python3 -B -m remarkable_tools inventory \
  --library "$HOME/Calibre Library" --library "/path/to/another library" \
  --sha256 --output-dir ./inventory-with-hashes
python3 -B -m remarkable_tools inventory --help
```

| Option | Behavior |
| --- | --- |
| `--library PATH` | Select a local library. Repeat to select more. Explicit paths replace auto-discovery. |
| `--config-dir PATH` | Override the discovery configuration directory. By default uses `CALIBRE_CONFIG_DIRECTORY` if set, otherwise the platform's Calibre configuration directory. |
| `--calibre-debug PATH` | Override the Calibre binary found on `PATH` or in the standard macOS app bundle. |
| `--output-dir PATH` | Choose an output directory outside every Calibre library. The default is `inventory-output`. Existing report files are protected. Use a new directory for another run. |
| `--sha256` | Read format files locally in 1 MiB chunks to compute hashes. Without this option, only filesystem metadata is read for formats. Hashing adds throughput proportional to the total file size. |
| `--no-progress` | Suppress progress messages on stderr. Errors and the terminal summary remain visible. |

The CLI emits a versioned `catalog.json` with book metadata, per-format file sizes and optional hashes, a compact `statistics.json` with counts and possible tag variants, and a readable `report.md` with the most frequent entries. Reports contain local paths and book metadata. Store them somewhere appropriate for that data. Exit status `0` means a complete run, `1` means reports were produced with errors or discovery warnings, and `2` means the request or report generation failed.

Inventory reads a disposable copy of `metadata.db` through Calibre's [documented database API](https://manual.calibre-ebook.com/en/db_api.html). It passes no library paths to a network client and has no AI or credential setup. For a consistent scan, close Calibre and pause external changes to the library. An active SQLite journal or a database change during copying is reported as a library error. Format matching uses Calibre's book directory and registered formats. Missing or ambiguous files are reported without guessing. Book keys combine Calibre's persistent library ID and numeric book ID. A simultaneous scan of libraries with the same ID reports a potential clone conflict and inventories the first path in sorted order. The CLI cannot distinguish a sole library copy from its original using the copied ID alone.

## Bibliographic metadata lookup

```sh
python3 -B -m remarkable_tools metadata-lookup inventory-output/catalog.json --limit 20
```

The command reads an existing inventory and emits JSON proposals to stdout. Only
validated ISBNs are sent to Open Library. Equivalent ISBN-10 and ISBN-13 values
share a lookup. The limit counts distinct ISBNs and defaults to 20.

An edition must confirm the ISBN before it can provide a title, publisher,
publication year or languages. Each proposed field includes its inventory value
and a status: `unchanged`, `missing` (current value absent) or `review`.
When an edition links to one work, the report also includes that work's Open
Library subjects and genre proposals based on explicit subject matches. Each
genre proposal lists its matching subjects. Work lookup failures are reported
alongside the edition fields.
The inventory and Calibre libraries remain unchanged. The command exits with
1 for inventory or source errors including timeouts, 2 for invalid input, and
0 for completed runs including books without an ISBN or a matching edition.

To store reviewed genres separately in Calibre, create a custom column with
lookup name `genre` (field `#genre`), heading `Genre`, and the type for
comma-separated text shown in the Tag Browser. This allows multiple genres per
book.

## reMarkable Cloud folder

The Smart Export plugin preferences let you select a Cloud folder from a read-only Cloud inventory. The plugin saves the folder UUID. The scoped inventory includes the selected folder and its active descendants. See the [Cloud inventory instructions](remarkable-tagger/README.md#cloud-inventory) for generating the folder list and passing the plugin preferences to the inventory command.

**Komplettabgleich: Bücher, Lesestand & Anmerkungen** runs the safe Cloud-to-Calibre reconciliation first, opens the per-book review dialog for unresolved or skipped books, then imports reading positions and annotation archives for valid links. Calibre remains authoritative; this does not automatically upload books or write reading state back to the Cloud. Tag synchronization is a separate, additive action; its optional automatic mode is described above.

When sending selected books, Smart Export asks per book whether it should create and send an EPUB if no EPUB exists but another supported format can be converted. If a PDF is also available, the user can instead send that PDF unchanged or skip the book. Original formats are preserved.

The Smart Export menu also provides **Calibre-Dubletten prüfen**. The scan runs as a visible, cancellable Calibre job with progress. Candidate groups are based on normalized title/author matches and byte-level SHA-256 format hashes. The table shows each Calibre ID. Rows are preselected to merge into the lowest Calibre book ID when normalized title and authors match, every format hash was read, at least one format is byte-identical across books, and no same-format conflict exists; unique extra formats are copied into the target. That target row remains in the library. Other candidates need a per-row action in the final table column, whose merge choices name the target ID and title. The confirmation lists the chosen targets and sources. Selected records can be moved to Calibre's recoverable trash. Cleanup runs as a visible Calibre job after rechecking the affected records against the scan snapshot. Conflicting target formats are kept; conflicting new formats from multiple sources require a clearer plan. The detector is heuristic and does not decide whether editions or translations are interchangeable.

**Lesestand und Anmerkungen abrufen** runs as a visible Calibre job for linked EPUB/PDF documents. It stores PDF page positions exactly when the linked bytes still match; EPUB progress is an approximate percentage. Text highlights are archived as revision-specific HTML/JSON extra files and do not alter book formats. **Lesestand und Anmerkungen senden** is available for selected Calibre books: it first creates a dry-run, then asks for confirmation, checks the current folder, revision and body hash again, updates the last-read page and additively restores text highlights with valid page anchors and geometry. Existing reMarkable highlights are preserved. Freehand strokes are archived when readable but are not reconstructed or written back. The write-back is disabled by default under Smart Export preferences and should only be enabled for an isolated test folder until Paper Pro/Move live tests pass. The first run creates a dedicated Calibre text column and asks for a restart before the sync can proceed.

Cloud-to-Calibre reconciliation is available as **Cloud-Bücher im Hintergrund abgleichen**. It imports only EPUB/PDF documents inside the selected Cloud folder, uses byte-level SHA-256 to link exact local files, adds missing formats without replacing existing ones, and leaves uncertain matches in a per-run report. Downloads default to a 2048 MiB limit; zero disables downloads. Automatic startup reconciliation is optional and disabled by default in Smart Export preferences. This job does not upload Calibre books; uploads still require explicit user selection.

## Repository structure

- `drivers/` and `smart-export/` contain the four Calibre plugins.
- `remarkable_tools/core/` contains the GUI-independent Python rules.
- `remarkable_tools/inventory/` contains the inventory CLI and local Calibre adapter.
- `tests/` contains unit tests, build checks and optional Calibre integration tests.
- [Architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md) track design decisions and verification.

## Limitations

The driver screen metadata is not an implemented PDF conversion profile. Device-specific PDF pagination, margins, fonts and color optimization are future work. Existing PDFs are not automatically reformatted. The Smart Export plugin relies on Calibre GUI internals; upgrades to Calibre may require compatibility changes. The tests cover installed folder-driver APIs and exercise Smart Export with substituted GUI and job-manager boundaries. A complete interactive Calibre GUI session is a separate manual check.

## Licensing

No distribution license has been selected for this repository yet. The repository owner should choose and review a suitable license (including compatibility with Calibre's licensing) before public distribution. See `LICENSE-NOTICE.md`.
