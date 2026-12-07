# reMarkable Cloud Tagger (v0.6)

**Local update package**, do not overwrite your working project without a backup.

## About the CSV

Created from the original 162-row inventory: 161 books (100 PDF, 61 EPUB) + 1 notebook.
Classification is **based only on titles and previous folder paths**, not OCR or verified contents.
Column `Tags` uses pipe-separated tag names. Edit freely before running.

- Type tags: `Buch`, `Comic`, `Dokument`, `Magazin` (one per book)
- Device tags: `Pro` for 161, provisional `Move` for the 61 EPUB documents
- Topic tags: e.g. `Arabisch`, `IT`, `Astronomie`, `Science-Fiction`, `Philosophie`
- `Strategie Felix` (notebook, ID `77400b76-ef34-40f8-93ae-c43c17a8cfe3`) **excluded** from tagging. Please audit its location!

## Install in the existing project

Do not replace your project's Cargo.lock.

```sh
cp src/main.rs src/main.rs.before-v06
# Copy the files in this bundle into your existing project (Cargo.toml + src/main.rs and data/ CSV)
cargo check
```

## Cloud inventory

From the repository root:

```sh
cargo run --locked --manifest-path remarkable-tagger/Cargo.toml -- \
  inventory --output /path/to/cloud-inventory.json --all-folders
```

Use `--all-folders` explicitly to create the initial folder picker inventory. Then open the inventory from the Calibre Smart Export plugin preferences and select the Cloud folder. A unique top-level `/Bücher` is preselected for confirmation. The plugin saves its UUID in `plugins/remarkable_smart_export.json` inside the Calibre configuration directory.

```sh
cargo run --locked --manifest-path remarkable-tagger/Cargo.toml -- \
  inventory --output /path/to/books-inventory.json \
  --config "$HOME/Library/Preferences/calibre/plugins/remarkable_smart_export.json"
```

On Linux the usual configuration base is `${XDG_CONFIG_HOME:-$HOME/.config}/calibre`. Alternatively, pass `--folder-id UUID`. A scoped report only includes the selected folder and its active descendants. Missing, invalid or trashed folders stop the run. The Cloud API still returns the account metadata to resolve the folder hierarchy. A scoped report reveals no unreadable item IDs, since their membership cannot be proven. The unreadable count still signals that the Cloud inventory may be incomplete.

The destination directory must exist and the report file must be new. Calibre always passes its own Cloud-driver token and never reads `~/.rmapi`. For standalone CLI use without `REMARKABLE_DEVICE_TOKEN_FILE`, the adapter can fall back to the `devicetoken` in `~/.rmapi`. It obtains a session and requests the Cloud index, item metadata and tag records directly through `rmapi-rs`. It neither loads a saved sync queue nor runs the tagger's synchronization path. EPUB/PDF bodies and handwritten layers are not downloaded.

### First Calibre connection

The Calibre Cloud plugin ZIP bundles the native adapter for its target platform. In **Preferences → Plugins → Devices → reMarkable Cloud → Customize plugin**, click **Mit reMarkable verbinden …**. Calibre opens <https://my.remarkable.com/device/desktop/connect>; sign in there and paste the one-time eight-character code into Calibre. The bundled adapter exchanges that code for the long-lived device token. Calibre stores it as a mode-`0600` file under its configuration directory, never in the JSON plugin preferences or the process arguments. It then loads the folder picker inventory. Choose the folder, enable **Cloud-Gerät verbinden**, and save. Later Calibre operations reuse that token; short-lived sessions are renewed by the client as needed.

Calibre keeps its token separate from `~/.rmapi`. Re-registering from Calibre keeps the previous Calibre token in a private backup file. The plugin does not ask for or store the account password.

The versioned JSON includes Cloud IDs, item revision hashes, names, parent folder IDs, document formats, separate document/folder/page tags, and (where supplied by Cloud metadata) last-opened time and page index. Active counts exclude items in trash or with unresolved folder ancestry. Use `active_tag_counts.books` for PDF and EPUB only. The page count is the number of distinct page/tag assignments in the metadata. Exit status `2` means a partial report with unreadable items or unresolved ancestry. Other nonzero statuses indicate a failed run. The report contains private library metadata and is created with mode `0600`.

## Fetch original book files

`fetch-book` reads one file. The Calibre reconciliation dialog uses `fetch-batch`
to reuse one Cloud inventory snapshot for all pending files in that run.

```sh
cargo run -- fetch-book --folder-id FOLDER_UUID --id DOCUMENT_UUID \
  --revision SHA256 --output book.epub
cargo run -- fetch-batch --folder-id FOLDER_UUID --manifest fetch.json --report result.json
```

The batch manifest contains the folder ID and each document's ID, revision, and
new output path. The adapter loads Cloud inventory once, then fetches each body
from that snapshot. It retries failed body reads up to five times with 1, 2, 4,
and 8 second delays, continues after a failed document, and writes a private JSON
report. Revisions changed since the snapshot are skipped for the next reconciliation
run. Original file bytes and formats are preserved.

## Send selected books from Calibre

The Calibre Cloud device driver exposes the configured Cloud folder as a device.
Calibre's native **Send to device** action sends only the selected books. The
driver accepts EPUB/PDF only, carries title, authors and tags, refuses any
same-name item already in the destination folder, and never replaces or deletes
Cloud documents. Tags longer than 20 characters stop the upload. A timeout is
treated as uncertain; refresh the device view before trying again.

If a Cloud file cannot be read after retries, the reconciliation continues and
records the skipped file in a private JSON report under Calibre's
`plugins/remarkable-tag-state/reports/` directory. A skipped book remains an
explicit review item; tag reconciliation remains blocked until it is linked or
otherwise resolved.

The current implementation has local adapter and Calibre integration coverage.
The selected-book upload has not yet been verified against the live Cloud API;
do not use it against a production folder until that isolated test is complete.

## Match existing Calibre books

Append `--with-body-hashes` to a scoped inventory command to include the
original EPUB or PDF hash from the Cloud file index. The inventory reads no
book bodies for this. A Calibre inventory created with `--sha256` can then be
compared with it:

```sh
python3 -B -m remarkable_tools.cloud_mapping --catalog inventory-output/catalog.json \
  --cloud-inventory cloud.json --folder-id FOLDER_UUID --output mapping.json
```

The mapping records library, book and Cloud IDs for one-to-one matches of the
same format with the same SHA-256. It lists exact-title candidates and ambiguous
matches for review. Generating it only writes the new local report.

## Create-only Cloud pilot

`pilot-folder` previews creating the top-level `Calibre-Sync-Test` folder, or
returns its UUID if it exists. Add `--apply` to create it. Use only synthetic
test documents with the pilot upload:

```sh
cargo run -- pilot-upload --folder-id FOLDER_UUID --input test.epub
cargo run -- pilot-upload --folder-id FOLDER_UUID --input test.epub --apply
```

The upload checks the UUID, folder name and top-level location. It creates a new
document with `Quelle:Calibre` and refuses a name already in use in that folder.
These commands have no delete, replace or move operations and do not call the
library sync. The upload records its attempt beside the fixture before writing
to the Cloud. If interrupted, inspect the scoped inventory before another attempt.

The pilot can also apply an additive document-tag plan. Pass the current
document revision from the scoped inventory:

```sh
cargo run -- pilot-tags --folder-id FOLDER_UUID --id DOCUMENT_UUID \
  --revision SHA256 --tags-json '["Calibre-Hin"]'
```

Add `--apply` after reviewing the preview. The command accepts only the pilot
EPUB or PDF directly in `Calibre-Sync-Test`. It rechecks the revision and
verifies that all previous document tags remain after the write. A subsequent
run with the resulting revision and the same tags makes no write.

## Check the potentially missing notebook (read-only)

```sh
cargo run -- audit --id 77400b76-ef34-40f8-93ae-c43c17a8cfe3
```

## Dry-run (safe)

```sh
cargo run -- import-tags --csv data/remarkable_inhaltstags_v06.csv
```

## Write (only after validating the preview)

```sh
cargo run -- import-tags --csv data/remarkable_inhaltstags_v06.csv --apply
```

The importer looks up documents by **UUID**, ignores old paths (which were flattened),
requires all 161 planned IDs to be immediately inside `/Bücher` before any write,
adds only missing tags and verifies all assigned and pre-existing tags after sync.
It performs **no move, rename, delete, or trash**.
