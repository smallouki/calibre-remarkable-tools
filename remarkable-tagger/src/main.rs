//! reMarkable Cloud library organizer.
//! Safe default: dry-run. Every write requires --apply.
//! `flatten` operates ONLY inside the verified /Bücher folder. No documents are deleted.
//! Before flattening, each document receives tags from its original folder path.
//! `import-tags` imports UUID-matched device/type/topic tags from a reviewed CSV.

mod inventory;
mod fetch_book;
mod pilot;
mod tag_batch;
mod selected_upload;
mod trash_selected;
mod reading_state;
mod reading_state_apply;

use rmapi::library::{Entry, Handles, Library, LibraryOptions, Location, Place, SyncOptions, Top};
use rmapi::platform::native::NativePlatform;
use rmapi::{Client, ClientOptions, ConnectCode, DeviceToken, ItemId, RegisterOptions};
use std::collections::{BTreeMap, HashSet};
use std::env;
use std::error::Error;
use std::fs;
use std::io::{self, Read, Write};
use std::fs::OpenOptions;
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;

// Verified from the original one-document test. Never discover target by name alone.
const BUECHER_ID: &str = "119ae160-f9ea-43e8-83df-3724a57fc352";
const USAGE: &str = "Verwendung:
  cargo run -- pilot-folder [--apply]
  cargo run -- register --output TOKEN_DATEI --code-stdin
  cargo run -- pilot-upload --folder-id UUID --input DATEI [--apply]
  cargo run -- pilot-tags --folder-id UUID --id UUID --revision SHA256 --tags-json JSON [--apply]
  cargo run -- fetch-book --folder-id UUID --id UUID --revision SHA256 --output DATEI
  cargo run -- fetch-batch --folder-id UUID --manifest DATEI --report DATEI
  cargo run -- upload-selected --folder-id UUID --input DATEI --name NAME --metadata JSON
  cargo run -- trash-selected --folder-id UUID --manifest DATEI --report DATEI
  cargo run -- reading-state --folder-id UUID --manifest DATEI --output DATEI
  cargo run -- apply-reading-state --folder-id UUID --manifest DATEI --report DATEI [--apply]
  cargo run -- tag --path '/Bücher/Moby Dick' --tags Buch,Pro,Move,Literatur [--apply]
  cargo run -- tag --id UUID --tags Buch,Pro,Move,Literatur [--apply]
  cargo run -- flatten [--rename-conflicts] [--apply]
  cargo run -- import-tags --csv /path/to/remarkable_inhaltstags_v06.csv [--apply]
  cargo run -- audit --id UUID
  cargo run -- inventory --output DATEI (--folder-id UUID | --config DATEI | --all-folders)

`tag`: ergänzt Tags an genau einem Dokument; löscht keine vorhandenen Tags.
`flatten`: ergänzt ZUERST alle ursprünglichen Unterordnernamen als Dokument-Tags
           (z. B. /Bücher/Sprache/Arabisch => Sprache, Arabisch), synchronisiert und
           kontrolliert die Tags. Dann verschiebt es Dokumente direkt nach /Bücher.
           Zuletzt werden ausschließlich die nachweislich leeren Unterordner
           in den Papierkorb verschoben (nie endgültig gelöscht).
`import-tags`: liest die Spalte Tags (mit | getrennt) aus einer Semikolon-CSV.
           Zuordnung ausschließlich anhand der Dokument-ID, nie über alte Pfade.
           Verändert nur Dokumente, die DIREKT in /Bücher liegen.
           Notebooks werden übersprungen; neue Tags werden ergänzt, nicht ersetzt.
`audit`: nur lesender UUID-Check, auch zur Kontrolle eines vermissten Notebooks.
`--rename-conflicts`: Nur bei Namenskonflikten werden eingehende Dokumente
           mit einem kurzen UUID-Zusatz eindeutig benannt; alle bleiben erhalten.
           Ohne diese Option bleibt der Sicherheitsstopp bestehen.

Ohne --apply: nur lesen und den geplanten Vorgang anzeigen.
Bei Namenskollisionen ohne --rename-conflicts oder unerwarteten Eintragstypen: Sicherheitsstopp.
Keine Dokumente außerhalb von /Bücher werden verändert.";

enum Selector {
    Path(String),
    Id(ItemId),
}

struct TagArgs {
    selector: Selector,
    tags: Vec<String>,
    apply: bool,
}

enum Command {
    Register { output: PathBuf },
    Tag(TagArgs),
    Flatten { apply: bool, rename_conflicts: bool },
    ImportTags { csv_path: PathBuf, apply: bool },
    Audit { id: ItemId },
    Inventory { output: PathBuf, folder: Option<ItemId>, body_hashes: bool },
    FetchBook { folder: ItemId, document: ItemId, revision: String, output: PathBuf },
    FetchBatch { folder: ItemId, manifest: PathBuf, report: PathBuf },
    UploadSelected { folder: ItemId, input: PathBuf, name: String, metadata: String },
    TrashSelected { folder: ItemId, manifest: PathBuf, report: PathBuf },
    ReadingState { folder: ItemId, manifest: PathBuf, output: PathBuf },
    ApplyReadingState { folder: ItemId, manifest: PathBuf, report: PathBuf, apply: bool },
    PilotFolder { apply: bool },
    PilotUpload { folder: ItemId, input: PathBuf, apply: bool },
    PilotTags { folder: ItemId, document: ItemId, revision: String, tags: Vec<String>, apply: bool },
    ApplyTagPlan { path: PathBuf },
}

struct MovePlan {
    id: ItemId,
    name: String,
    target_name: String,
    old_path: String,
    source_parent_id: ItemId,
    // Ordered and de-duplicated components of the ORIGINAL folder path.
    folder_tags: Vec<String>,
    existing_tags: Vec<String>,
    tags_to_add: Vec<String>,
}

struct FolderPlan {
    id: ItemId,
    path: String,
}

fn parse_cli() -> Result<Option<Command>, Box<dyn Error>> {
    let mut args = env::args().skip(1);
    match args.next().as_deref() {
        None | Some("--help" | "-h") => {
            println!("{USAGE}");
            Ok(None)
        }
        Some("tag") => {
            let mut path = None;
            let mut id = None;
            let mut raw_tags = None;
            let mut apply = false;
            while let Some(flag) = args.next() {
                match flag.as_str() {
                    "--path" => {
                        if path.is_some() { return Err("--path mehrfach angegeben".into()); }
                        path = Some(args.next().ok_or("Wert nach --path fehlt")?);
                    }
                    "--id" => {
                        if id.is_some() { return Err("--id mehrfach angegeben".into()); }
                        id = Some(ItemId::parse(&args.next().ok_or("UUID nach --id fehlt")?)?);
                    }
                    "--tags" => {
                        if raw_tags.is_some() { return Err("--tags mehrfach angegeben".into()); }
                        raw_tags = Some(args.next().ok_or("Wert nach --tags fehlt")?);
                    }
                    "--apply" => {
                        if apply { return Err("--apply mehrfach angegeben".into()); }
                        apply = true;
                    }
                    "--help" | "-h" => {
                        println!("{USAGE}");
                        return Ok(None);
                    }
                    _ => return Err(format!("Unbekanntes Argument: {flag}\n\n{USAGE}").into()),
                }
            }
            let selector = match (path, id) {
                (Some(path), None) => Selector::Path(path),
                (None, Some(id)) => Selector::Id(id),
                _ => return Err("Genau eines von --path oder --id ist erforderlich".into()),
            };
            let mut tags = Vec::new();
            for tag in raw_tags.ok_or("--tags ist erforderlich")?.split(',') {
                let tag = tag.trim();
                if tag.is_empty() { return Err("Leerer Tag in --tags".into()); }
                if !tags.iter().any(|existing| existing == tag) {
                    tags.push(tag.to_owned());
                }
            }
            Ok(Some(Command::Tag(TagArgs { selector, tags, apply })))
        }
        Some("inventory") => {
            let raw: Vec<String> = args.collect();
            let body_hashes = raw.last().is_some_and(|arg| arg == "--with-body-hashes");
            let options = if body_hashes { &raw[..raw.len() - 1] } else { raw.as_slice() };
            let (output, folder) = match options {
                [flag] if flag == "--help" || flag == "-h" => { println!("{USAGE}"); return Ok(None); }
                [out, path, flag] if out == "--output" && flag == "--all-folders" =>
                    (path, None),
                [out, path, flag, id] if out == "--output" && flag == "--folder-id" =>
                    (path, Some(ItemId::parse(id)?)),
                [out, path, flag, config] if out == "--output" && flag == "--config" => {
                    let settings: serde_json::Value = serde_json::from_slice(&fs::read(config)?)?;
                    let id = settings["cloud_folder_id"].as_str().ok_or("Kein Cloud-Ordner konfiguriert")?;
                    (path, Some(ItemId::parse(id)?))
                }
                _ => return Err("Verwendung: inventory --output DATEI (--folder-id UUID | --config DATEI | --all-folders)".into()),
            };
            if body_hashes && folder.is_none() {
                return Err("Dateihashes benötigen einen explizit gewählten Cloud-Ordner".into());
            }
            Ok(Some(Command::Inventory { output: PathBuf::from(output), folder, body_hashes }))
        }
        Some("register") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [out, path, input] if out == "--output" && input == "--code-stdin" =>
                    Ok(Some(Command::Register { output: PathBuf::from(path) })),
                _ => Err("Verwendung: register --output TOKEN_DATEI --code-stdin".into()),
            }
        }
        Some("pilot-folder") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [] => Ok(Some(Command::PilotFolder { apply: false })),
                [flag] if flag == "--apply" => Ok(Some(Command::PilotFolder { apply: true })),
                _ => Err("Verwendung: pilot-folder [--apply]".into()),
            }
        }
        Some("pilot-upload") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, id, input, path, rest @ ..] if folder == "--folder-id" && input == "--input"
                    && (rest.is_empty() || rest == ["--apply"]) =>
                    Ok(Some(Command::PilotUpload {
                        folder: ItemId::parse(id)?, input: PathBuf::from(path), apply: !rest.is_empty(),
                    })),
                _ => Err("Verwendung: pilot-upload --folder-id UUID --input DATEI [--apply]".into()),
            }
        }
        Some("apply-tag-plan") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [flag, path, apply] if flag == "--input" && apply == "--apply" =>
                    Ok(Some(Command::ApplyTagPlan { path: PathBuf::from(path) })),
                _ => Err("Verwendung: apply-tag-plan --input DATEI --apply".into()),
            }
        }
        Some("pilot-tags") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, document, document_id, revision, hash, tags, values, rest @ ..]
                    if folder == "--folder-id" && document == "--id" && revision == "--revision"
                        && tags == "--tags-json" && (rest.is_empty() || rest == ["--apply"]) =>
                {
                    if hash.len() != 64 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
                        return Err("Cloud-Revision muss ein SHA-256-Hash sein".into());
                    }
                    Ok(Some(Command::PilotTags {
                        folder: ItemId::parse(folder_id)?,
                        document: ItemId::parse(document_id)?,
                        revision: hash.to_ascii_lowercase(),
                        tags: serde_json::from_str(values)?,
                        apply: !rest.is_empty(),
                    }))
                }
                _ => Err("Verwendung: pilot-tags --folder-id UUID --id UUID --revision SHA256 --tags-json JSON [--apply]".into()),
            }
        }
        Some("fetch-book") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, document, document_id, revision, hash, output, path]
                    if folder == "--folder-id" && document == "--id"
                        && revision == "--revision" && output == "--output" =>
                {
                    if hash.len() != 64 || !hash.bytes().all(|b| b.is_ascii_hexdigit()) {
                        return Err("Cloud-Revision muss ein SHA-256-Hash sein".into());
                    }
                    Ok(Some(Command::FetchBook {
                        folder: ItemId::parse(folder_id)?,
                        document: ItemId::parse(document_id)?,
                        revision: hash.to_ascii_lowercase(),
                        output: PathBuf::from(path),
                    }))
                }
                _ => Err("Verwendung: fetch-book --folder-id UUID --id UUID --revision SHA256 --output DATEI".into()),
            }
        }
        Some("fetch-batch") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, manifest, input, report, output]
                    if folder == "--folder-id" && manifest == "--manifest" && report == "--report" =>
                    Ok(Some(Command::FetchBatch { folder: ItemId::parse(folder_id)?,
                        manifest: PathBuf::from(input), report: PathBuf::from(output) })),
                _ => Err("Verwendung: fetch-batch --folder-id UUID --manifest DATEI --report DATEI".into()),
            }
        }
        Some("reading-state") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, manifest, input, output, path]
                    if folder == "--folder-id" && manifest == "--manifest" && output == "--output" =>
                    Ok(Some(Command::ReadingState { folder: ItemId::parse(folder_id)?,
                        manifest: PathBuf::from(input), output: PathBuf::from(path) })),
                _ => Err("Verwendung: reading-state --folder-id UUID --manifest DATEI --output DATEI".into()),
            }
        }
        Some("apply-reading-state") => {
            let mut folder = None;
            let mut manifest = None;
            let mut report = None;
            let mut apply = false;
            while let Some(flag) = args.next() {
                match flag.as_str() {
                    "--folder-id" if folder.is_none() =>
                        folder = Some(ItemId::parse(&args.next().ok_or("Ordner-ID fehlt")?)?),
                    "--manifest" if manifest.is_none() => manifest = Some(PathBuf::from(
                        args.next().ok_or("Manifestpfad fehlt")?)),
                    "--report" if report.is_none() => report = Some(PathBuf::from(
                        args.next().ok_or("Berichtspfad fehlt")?)),
                    "--apply" if !apply => apply = true,
                    "--help" | "-h" => { println!("{USAGE}"); return Ok(None); }
                    _ => return Err(format!("Ungültiges apply-reading-state-Argument: {flag}").into()),
                }
            }
            Ok(Some(Command::ApplyReadingState {
                folder: folder.ok_or("--folder-id ist erforderlich")?,
                manifest: manifest.ok_or("--manifest ist erforderlich")?,
                report: report.ok_or("--report ist erforderlich")?, apply,
            }))
        }
        Some("upload-selected") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, input, path, name, book_name, metadata, json]
                    if folder == "--folder-id" && input == "--input"
                        && name == "--name" && metadata == "--metadata" =>
                    Ok(Some(Command::UploadSelected {
                        folder: ItemId::parse(folder_id)?, input: PathBuf::from(path),
                        name: book_name.clone(), metadata: json.clone(),
                    })),
                _ => Err("Verwendung: upload-selected --folder-id UUID --input DATEI --name NAME --metadata JSON".into()),
            }
        }
        Some("trash-selected") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [folder, folder_id, manifest, input, report, output]
                    if folder == "--folder-id" && manifest == "--manifest" && report == "--report" =>
                    Ok(Some(Command::TrashSelected {
                        folder: ItemId::parse(folder_id)?,
                        manifest: PathBuf::from(input),
                        report: PathBuf::from(output),
                    })),
                _ => Err("Verwendung: trash-selected --folder-id UUID --manifest DATEI --report DATEI".into()),
            }
        }
        Some("audit") => {
            let raw: Vec<String> = args.collect();
            match raw.as_slice() {
                [flag, id] if flag == "--id" => Ok(Some(Command::Audit { id: ItemId::parse(id)? })),
                [flag] if flag == "--help" || flag == "-h" => { println!("{USAGE}"); Ok(None) },
                _ => Err("Verwendung: cargo run -- audit --id UUID".into()),
            }
        }
        Some("import-tags") => {
            let mut csv_path = None;
            let mut apply = false;
            while let Some(flag) = args.next() {
                match flag.as_str() {
                    "--csv" if csv_path.is_none() => {
                        csv_path = Some(PathBuf::from(args.next().ok_or("Pfad nach --csv fehlt")?));
                    }
                    "--apply" if !apply => apply = true,
                    "--help" | "-h" => { println!("{USAGE}"); return Ok(None); }
                    _ => return Err(format!("Unbekanntes import-tags-Argument: {flag}").into()),
                }
            }
            Ok(Some(Command::ImportTags {
                csv_path: csv_path.ok_or("--csv ist erforderlich")?,
                apply,
            }))
        }
        Some("flatten") => {
            let mut apply = false;
            let mut rename_conflicts = false;
            for arg in args {
                match arg.as_str() {
                    "--apply" if !apply => apply = true,
                    "--rename-conflicts" if !rename_conflicts => rename_conflicts = true,
                    "--help" | "-h" => {
                        println!("{USAGE}");
                        return Ok(None);
                    }
                    _ => return Err(format!("Unbekanntes flatten-Argument: {arg}").into()),
                }
            }
            Ok(Some(Command::Flatten { apply, rename_conflicts }))
        }
        Some(cmd) => Err(format!("Unbekannter Befehl: {cmd}\n\n{USAGE}").into()),
    }
}

fn load_device_token() -> Result<DeviceToken, Box<dyn Error>> {
    if let Some(path) = env::var_os("REMARKABLE_DEVICE_TOKEN_FILE") {
        let token = fs::read_to_string(&path).map_err(|error| {
            if error.kind() == std::io::ErrorKind::NotFound {
                "Kein Calibre-Gerätetoken gespeichert. Bitte in den reMarkable-Cloud-Einstellungen verbinden."
                    .to_owned()
            } else {
                format!("Calibre-Gerätetoken kann nicht gelesen werden: {error}")
            }
        })?;
        return Ok(DeviceToken::parse(token.trim().to_owned())?);
    }
    let home = env::var("HOME")?;
    let token_path = PathBuf::from(home).join(".rmapi");
    let raw = fs::read_to_string(&token_path)
        .map_err(|e| format!("Kann {} nicht lesen: {e}", token_path.display()))?;
    let config: serde_json::Value = serde_json::from_str(&raw)?;
    let token = config
        .get("devicetoken")
        .and_then(|v| v.as_str())
        .filter(|value| !value.is_empty())
        .ok_or("Kein gültiges devicetoken für die eigenständige CLI gefunden")?;
    Ok(DeviceToken::parse(token.to_owned())?)
}

async fn register_device_token(output: PathBuf) -> Result<bool, Box<dyn Error>> {
    if output.exists() {
        return Err("Eine Calibre-Geräteanmeldung ist bereits gespeichert. Vor einer erneuten Anmeldung erst sichern oder entfernen.".into());
    }
    let mut code = String::new();
    io::stdin().lock().read_to_string(&mut code)?;
    let code = ConnectCode::parse(code.trim())?;
    let token = DeviceToken::register(
        &NativePlatform::default(), code, &ClientOptions::default(), &RegisterOptions::default(),
    ).await.map_err(|_| "reMarkable hat den Verbindungscode abgelehnt oder die Anmeldung ist fehlgeschlagen")?;
    save_device_token(&output, token.as_str())?;
    println!("{{\"status\":\"registered\"}}");
    Ok(true)
}

fn save_device_token(output: &PathBuf, token: &str) -> Result<(), Box<dyn Error>> {
    let mut file = OpenOptions::new().write(true).create_new(true).mode(0o600).open(output)?;
    file.write_all(token.as_bytes())?;
    file.sync_all()?;
    Ok(())
}

fn resolve_path(library: &Library<NativePlatform>, path: &str) -> Result<ItemId, Box<dyn Error>> {
    if !path.starts_with('/') || path == "/" {
        return Err("--path muss ein absoluter Dokumentpfad sein (beginnend mit /)".into());
    }
    let components: Vec<&str> = path.split('/').skip(1).collect();
    if components.iter().any(|part| part.is_empty() || *part == "." || *part == "..") {
        return Err("Ungültiger Dokumentpfad".into());
    }
    let mut location = Location::Root(library.root());
    for folder_name in &components[..components.len() - 1] {
        let matches: Vec<_> = location.children().filter_map(|entry| match entry {
            Entry::Folder(folder) if folder.name() == *folder_name => Some(folder),
            _ => None,
        }).collect();
        if matches.len() != 1 {
            return Err(format!("Ordner '{folder_name}' nicht eindeutig gefunden ({} Treffer)", matches.len()).into());
        }
        location = Location::Folder(matches.into_iter().next().unwrap());
    }
    let document_name = components[components.len() - 1];
    let matches: Vec<ItemId> = location.children().filter_map(|entry| match entry {
        Entry::Document(doc) if doc.name() == document_name => Some(doc.id()),
        _ => None,
    }).collect();
    if matches.len() != 1 {
        return Err(format!("Dokument '{document_name}' nicht eindeutig gefunden ({} Treffer); ggf. --id verwenden", matches.len()).into());
    }
    Ok(matches[0])
}

async fn sync_checked(library: &Library<NativePlatform>) -> Result<(), Box<dyn Error>> {
    let outcome = library.sync(&SyncOptions::default()).await?;
    if !outcome.report().lost_edits().is_empty()
        || !outcome.report().conflicts().is_empty()
        || library.unsent() > 0
    {
        return Err("Sicherheitsstopp: Synchronisierung unvollständig oder mit Konflikten".into());
    }
    Ok(())
}

async fn tag_one(library: &Library<NativePlatform>, cli: TagArgs) -> Result<(), Box<dyn Error>> {
    println!("Modus: {}", if cli.apply { "TAGS SCHREIBEN" } else { "DRY-RUN" });
    let doc_id = match &cli.selector {
        Selector::Path(path) => resolve_path(library, path)?,
        Selector::Id(id) => *id,
    };
    let mut doc = library.document(doc_id).ok_or("Dokument-ID in der Cloud nicht vorhanden")?;
    if !matches!(doc.top(), Top::Root) || doc.unreadable() {
        return Err("Sicherheitsstopp: Dokument liegt außerhalb der aktiven Bibliothek oder ist unlesbar".into());
    }
    let before: Vec<String> = doc.tags().map(str::to_owned).collect();
    let to_add: Vec<String> = cli.tags.iter().filter(|tag| !before.contains(tag)).cloned().collect();
    println!("Dokument: {} [ID: {}]", doc.name(), doc.id());
    println!("Vorhandene Tags: {before:?}");
    println!("Hinzuzufügende Tags: {to_add:?}");
    if !cli.apply {
        println!("DRY-RUN: keine Änderungen.");
        return Ok(());
    }
    for tag in &to_add {
        doc = doc.add_tag(tag).await?;
    }
    sync_checked(library).await?;
    let after = library.document(doc_id).ok_or("Dokument nach Sync nicht mehr vorhanden")?;
    let tags_after: Vec<_> = after.tags().collect();
    if cli.tags.iter().any(|tag| !tags_after.contains(&tag.as_str())) {
        return Err("Nicht alle Tags sind nach dem Sync vorhanden".into());
    }
    println!("Tags nach Sync: {tags_after:?}");
    Ok(())
}

// Append an old folder name as a tag. Do not tag /Bücher itself.
// A duplicate folder name at a deeper level yields only one tag.
fn push_folder_tag(tags: &mut Vec<String>, name: &str) -> Result<(), Box<dyn Error>> {
    let tag = name.trim();
    if tag.is_empty() {
        return Err("Sicherheitsstopp: Leerer Ordnername kann nicht als Tag verwendet werden".into());
    }
    if !tags.iter().any(|existing| existing == tag) {
        tags.push(tag.to_owned());
    }
    Ok(())
}

// Gather ALL descendants. Folder plans are recorded in parent-before-child
// order and later trashed in reverse order (child-before-parent).
fn collect_descendants(
    library: &Library<NativePlatform>,
    folder_id: ItemId,
    path: &str,
    folder_tags: &[String],
    visited: &mut HashSet<String>,
    documents: &mut Vec<MovePlan>,
    folders: &mut Vec<FolderPlan>,
) -> Result<(), Box<dyn Error>> {
    if !visited.insert(folder_id.to_string()) {
        return Err(format!("Ordnerzyklus oder mehrfach besuchter Ordner: {path}").into());
    }
    let folder = library.folder(folder_id).ok_or("Quellordner verschwunden")?;
    if folder.unreadable() || !matches!(folder.top(), Top::Root) {
        return Err(format!("Nicht lesbarer oder fremder Quellordner: {path}").into());
    }
    for entry in folder.children() {
        match entry {
            Entry::Document(doc) => {
                if doc.unreadable() || !matches!(doc.top(), Top::Root) {
                    return Err(format!("Nicht lesbares Dokument: {path}/{}", doc.name()).into());
                }
                documents.push(MovePlan {
                    id: doc.id(),
                    name: doc.name().to_owned(),
                    target_name: doc.name().to_owned(),
                    old_path: format!("{path}/{}", doc.name()),
                    source_parent_id: folder_id,
                    folder_tags: folder_tags.to_vec(),
                    existing_tags: Vec::new(),
                    tags_to_add: Vec::new(),
                });
            }
            Entry::Folder(child) => {
                let id = child.id();
                let child_path = format!("{path}/{}", child.name());
                folders.push(FolderPlan { id, path: child_path.clone() });
                let mut child_tags = folder_tags.to_vec();
                push_folder_tag(&mut child_tags, child.name())?;
                collect_descendants(library, id, &child_path, &child_tags, visited, documents, folders)?;
            }
            Entry::Template(_) => {
                return Err(format!("Sicherheitsstopp: Vorlage in {path} gefunden; Ordnerstruktur bleibt unverändert").into());
            }
            _ => return Err(format!("Sicherheitsstopp: unbekannter Eintragstyp in {path}").into()),
        }
    }
    Ok(())
}

// Keep the names of books already in /Bücher unchanged. Among incoming books,
// sort by name, original path, then UUID so the same inventory produces the
// same names. Only name collisions are renamed; no files are discarded.
fn plan_destination_names(
    library: &Library<NativePlatform>,
    target_id: ItemId,
    documents: &mut [MovePlan],
    rename_conflicts: bool,
) -> Result<(), Box<dyn Error>> {
    let target = library.folder(target_id).ok_or("Zielordner nicht vorhanden")?;
    let mut by_name: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let mut occupied = HashSet::new();

    for entry in target.children() {
        if let Entry::Document(doc) = entry {
            let key = doc.name().to_lowercase();
            // Pre-existing duplicates cannot safely be renamed by this tool.
            if !occupied.insert(key.clone()) {
                return Err(format!(
                    "Sicherheitsstopp: Namenskonflikt bereits direkt in /Bücher: {}",
                    doc.name()
                ).into());
            }
            by_name.entry(key).or_default().push(format!(
                "/Bücher/{} [ID: {}]", doc.name(), doc.id()
            ));
        }
    }
    for doc in documents.iter() {
        by_name.entry(doc.name.to_lowercase()).or_default()
            .push(format!("{} [ID: {}]", doc.old_path, doc.id));
    }
    let mut conflicts = 0;
    for (name, paths) in by_name.iter().filter(|(_, paths)| paths.len() > 1) {
        conflicts += 1;
        println!("NAMENSKONFLIKT ({name}):");
        for path in paths { println!("  {path}"); }
    }
    if conflicts > 0 && !rename_conflicts {
        return Err(format!(
            "Sicherheitsstopp: {conflicts} Namenskonflikt(e). Für eindeutige Namen bei Erhalt aller Bücher: flatten --rename-conflicts (zunächst ohne --apply). Es wurde nichts verändert."
        ).into());
    }

    let mut indices: Vec<usize> = (0..documents.len()).collect();
    indices.sort_by_key(|&index| (
        documents[index].name.to_lowercase(),
        documents[index].old_path.to_lowercase(),
        documents[index].id.to_string(),
    ));

    for index in indices {
        let planned = &mut documents[index];
        if occupied.insert(planned.name.to_lowercase()) {
            continue;
        }
        // If this book comes from a .pdf or .epub-titled entry, keep its
        // extension at the end for readability. The UUID avoids guessing
        // which same-title books have identical content.
        let (stem, ext) = match planned.name.rsplit_once('.') {
            Some((stem, ext)) if ext.eq_ignore_ascii_case("pdf") || ext.eq_ignore_ascii_case("epub") =>
                (stem, format!(".{ext}")),
            _ => (planned.name.as_str(), String::new()),
        };
        let id_text = planned.id.to_string();
        let short_id = &id_text[..8];
        let mut serial = 0usize;
        loop {
            let suffix = if serial == 0 {
                format!(" [{short_id}]")
            } else {
                format!(" [{short_id}-{serial}]")
            };
            let candidate = format!("{stem}{suffix}{ext}");
            if occupied.insert(candidate.to_lowercase()) {
                planned.target_name = candidate;
                break;
            }
            serial += 1;
        }
    }
    Ok(())
}

async fn flatten_books(
    library: &Library<NativePlatform>,
    apply: bool,
    rename_conflicts: bool,
) -> Result<(), Box<dyn Error>> {
    let target_id = ItemId::parse(BUECHER_ID)?;
    let target = library.folder(target_id).ok_or("Bücher-Ordner-ID fehlt in der Cloud")?;
    if target.name() != "Bücher" || !matches!(target.parent(), Location::Root(_)) {
        return Err("Sicherheitsstopp: Zielordner-ID gehört nicht zum direkten Root-Ordner /Bücher".into());
    }
    if target.unreadable() {
        return Err("Sicherheitsstopp: /Bücher ist nicht vollständig lesbar".into());
    }
    let mut documents = Vec::new();
    let mut folders = Vec::new();
    let mut visited = HashSet::new();

    // Don't include direct documents already located in /Bücher.
    for entry in target.children() {
        match entry {
            Entry::Folder(child) => {
                let id = child.id();
                let path = format!("/Bücher/{}", child.name());
                folders.push(FolderPlan { id, path: path.clone() });
                let mut folder_tags = Vec::new();
                push_folder_tag(&mut folder_tags, child.name())?;
                collect_descendants(library, id, &path, &folder_tags, &mut visited, &mut documents, &mut folders)?;
            }
            Entry::Document(_) => {}
            Entry::Template(_) => return Err("Sicherheitsstopp: Vorlage direkt im Bücher-Ordner".into()),
            _ => return Err("Sicherheitsstopp: unbekannter Eintragstyp unter /Bücher".into()),
        }
    }
    // Fail before queuing any edits if collisions were not explicitly approved.
    plan_destination_names(library, target_id, &mut documents, rename_conflicts)?;

    // Preflight every document before queuing any change, including the planned tags.
    // Existing tags are saved so we can prove they survived both tag and move syncs.
    for planned in &mut documents {
        let doc = library.document(planned.id).ok_or("Dokument bei Vorprüfung verschwunden")?;
        if doc.name() != planned.name
            || !matches!(doc.parent(), Location::Folder(parent) if parent.id() == planned.source_parent_id)
        {
            return Err(format!("Sicherheitsstopp: Quellpfad stimmt nicht mehr: {}", planned.old_path).into());
        }
        planned.existing_tags = doc.tags().map(str::to_owned).collect();
        planned.tags_to_add = planned.folder_tags.iter()
            .filter(|tag| !planned.existing_tags.contains(tag))
            .cloned()
            .collect();
    }
    let tagged_docs = documents.iter().filter(|doc| !doc.tags_to_add.is_empty()).count();
    let added_tags: usize = documents.iter().map(|doc| doc.tags_to_add.len()).sum();

    println!("Modus: {}", if apply { "TAGS + VERSCHIEBEN + LEERE ORDNER IN PAPIERKORB" } else { "DRY-RUN – NUR VORSCHAU" });
    println!("Bereich: /Bücher (inklusive aller Unterordner), sonst nirgendwo");
    println!("Geplante Dokumentverschiebungen: {}", documents.len());
    println!("Dokumente mit neuen Tags: {tagged_docs}; hinzuzufügende Tags insgesamt: {added_tags}");
    println!("Danach zu entfernende Unterordner: {}", folders.len());
    for doc in &documents {
        println!("MOVE: {} -> /Bücher/{} [ID: {}]", doc.old_path, doc.target_name, doc.id);
        println!("  TAGS aus Ordnerstruktur: {:?}; davon neu: {:?}", doc.folder_tags, doc.tags_to_add);
        if doc.name != doc.target_name {
            println!("  RENAME (Namenskonflikt): {:?} -> {:?}", doc.name, doc.target_name);
        }
    }
    for folder in folders.iter().rev() {
        println!("TRASH (nur wenn leer): {} [ID: {}]", folder.path, folder.id);
    }
    if !apply {
        println!("DRY-RUN fertig. Keine Änderungen durchgeführt.");
        if rename_conflicts {
            println!("Nach Kontrolle: cargo run -- flatten --rename-conflicts --apply");
        } else {
            println!("Nach Kontrolle: cargo run -- flatten --apply");
        }
        return Ok(());
    }
    if documents.is_empty() && folders.is_empty() {
        println!("Nichts zu tun. /Bücher ist bereits flach.");
        return Ok(());
    }

    // Phase 1: tag BEFORE moving; sync and verify before any structure is changed.
    println!("PHASE 1/3: Ursprüngliche Ordnernamen als Tags speichern ...");
    for planned in &documents {
        if planned.tags_to_add.is_empty() {
            continue;
        }
        let mut doc = library.document(planned.id).ok_or("Dokument beim Taggen verschwunden")?;
        for tag in &planned.tags_to_add {
            doc = doc.add_tag(tag).await?;
        }
    }
    if added_tags > 0 {
        sync_checked(library).await?;
    }
    for planned in &documents {
        let doc = library.document(planned.id).ok_or("Dokument nach Tag-Sync verschwunden")?;
        if doc.name() != planned.name
            || !matches!(doc.parent(), Location::Folder(parent) if parent.id() == planned.source_parent_id)
        {
            return Err(format!("Sicherheitsstopp: Dokument während der Tag-Phase verschoben: {}", planned.old_path).into());
        }
        let after: HashSet<String> = doc.tags().map(str::to_owned).collect();
        if planned.folder_tags.iter().any(|tag| !after.contains(tag))
            || planned.existing_tags.iter().any(|tag| !after.contains(tag))
        {
            return Err(format!("Sicherheitsstopp: Tags fehlen nach Sync: {}. Keine Dokumente verschoben.", planned.old_path).into());
        }
    }
    println!("Tag-Sync verifiziert: {tagged_docs} Dokumente, {added_tags} neue Tags.");

    // Phase 2: queue moves/renames, sync, then verify every document and its tags.
    println!("PHASE 2/3: Bücher verschieben ...");
    for planned in &documents {
        let doc = library.document(planned.id).ok_or("Dokument vor dem Verschieben verschwunden")?;
        if doc.name() != planned.name
            || !matches!(doc.parent(), Location::Folder(parent) if parent.id() == planned.source_parent_id)
        {
            return Err(format!("Sicherheitsstopp: Dokument wurde unerwartet verändert: {}", planned.old_path).into());
        }
        let doc = if planned.target_name != planned.name {
            doc.rename(&planned.target_name)?
        } else {
            doc
        };
        doc.move_to(&target)?;
    }
    sync_checked(library).await?;
    for planned in &documents {
        let doc = library.document(planned.id).ok_or("Dokument nach dem Move-Sync verschwunden")?;
        if doc.name() != planned.target_name
            || !matches!(doc.parent(), Location::Folder(parent) if parent.id() == target_id)
        {
            return Err(format!("Sicherheitsstopp: Verschiebung nicht bestätigt: {}", planned.old_path).into());
        }
        let after: HashSet<String> = doc.tags().map(str::to_owned).collect();
        if planned.folder_tags.iter().any(|tag| !after.contains(tag))
            || planned.existing_tags.iter().any(|tag| !after.contains(tag))
        {
            return Err(format!("Sicherheitsstopp: Tags nach Verschiebung nicht vollständig: {}. Keine Ordner werden entfernt.", planned.old_path).into());
        }
    }
    println!("Dokumente und Tags nach Cloud-Sync verifiziert: {}", documents.len());

    // Phase 3: trash ONLY folders which are empty after all moves.
    println!("PHASE 3/3: Leere Unterordner in den Papierkorb verschieben ...");
    // Never purge: folders remain recoverable in the reMarkable trash.
    for planned in folders.iter().rev() {
        let folder = library.folder(planned.id).ok_or("Unterordner vor dem Aufräumen verschwunden")?;
        if folder.children().next().is_some() {
            return Err(format!("Sicherheitsstopp: Ordner ist nicht leer: {}. Dokumentverschiebungen wurden bereits synchronisiert; keine weiteren Ordner werden gelöscht.", planned.path).into());
        }
        folder.trash()?;
    }
    sync_checked(library).await?;
    for planned in &folders {
        let folder = library.folder(planned.id).ok_or("Ordner nach Papierkorb-Sync verschwunden")?;
        if !matches!(folder.parent(), Location::Trash(_)) {
            return Err(format!("Ordner nicht im Papierkorb bestätigt: {}", planned.path).into());
        }
    }
    println!("ERFOLG: {} Dokumente nach /Bücher verschoben, {} leere Unterordner im Papierkorb.", documents.len(), folders.len());
    println!("{} neue Tags an {} Dokumenten gesetzt; vorhandene Tags erhalten.", added_tags, tagged_docs);
    println!("Keine Dokumente gelöscht. Kollisionen: nur umbenannt.");
    Ok(())
}


struct CsvTagPlan {
    id: ItemId,
    title_in_csv: String,
    requested: Vec<String>,
    existing: Vec<String>,
    to_add: Vec<String>,
}

// Read UTF-8 semicolon CSV. `Tags` is pipe-separated to avoid collisions
// with CSV delimiter and commas inside a document title.
fn read_tag_csv(path: &PathBuf) -> Result<(Vec<CsvTagPlan>, usize), Box<dyn Error>> {
    let mut reader = csv::ReaderBuilder::new()
        .delimiter(b';')
        .flexible(false)
        .from_path(path)?;
    let headers = reader.headers()?.clone();
    let column = |name: &str| -> Result<usize, Box<dyn Error>> {
        headers.iter().position(|header| header.trim_start_matches('\u{feff}') == name)
            .ok_or_else(|| format!("Fehlende CSV-Spalte: {name}").into())
    };
    let id_col = column("Dokument-ID")?;
    let title_col = column("Titel")?;
    let type_col = column("Dateityp")?;
    let tags_col = column("Tags")?;
    let mut plans = Vec::new();
    let mut skipped_notebooks = 0;
    let mut seen_ids = HashSet::new();

    for (row_num, record) in reader.records().enumerate() {
        let record = record?;
        let get = |i: usize| record.get(i).unwrap_or("").trim();
        let kind = get(type_col);
        if kind == "notebook" {
            skipped_notebooks += 1;
            continue;
        }
        if kind != "pdf" && kind != "epub" {
            return Err(format!("Zeile {}: Unerwarteter Dateityp {kind:?}", row_num + 2).into());
        }
        let uuid_str = get(id_col);
        if !seen_ids.insert(uuid_str.to_owned()) {
            return Err(format!("Zeile {}: Dokument-ID mehrfach: {uuid_str}", row_num + 2).into());
        }
        let id = ItemId::parse(uuid_str)?;
        let mut requested = Vec::new();
        for raw_tag in get(tags_col).split('|') {
            let tag = raw_tag.trim();
            if tag.is_empty() || tag.len() > 128 || tag.contains('\n') || tag.contains('\r') {
                return Err(format!("Zeile {}: Ungültiger oder leerer Tag", row_num + 2).into());
            }
            if !requested.iter().any(|t| t == tag) {
                requested.push(tag.to_owned());
            }
        }
        if !requested.iter().any(|tag| tag == "Pro") {
            return Err(format!("Zeile {}: Sicherheitsstopp: Geräte-Tag Pro fehlt", row_num + 2).into());
        }
        if !requested.iter().any(|tag| tag == "Buch" || tag == "Comic" || tag == "Magazin" || tag == "Dokument") {
            return Err(format!("Zeile {}: Sicherheitsstopp: Dokumenttyp fehlt", row_num + 2).into());
        }
        plans.push(CsvTagPlan {
            id,
            title_in_csv: get(title_col).to_owned(),
            requested,
            existing: Vec::new(),
            to_add: Vec::new(),
        });
    }
    if plans.is_empty() { return Err("CSV enthält keine zu taggenden Dokumente".into()); }
    Ok((plans, skipped_notebooks))
}

async fn import_tags(
    library: &Library<NativePlatform>,
    csv_path: PathBuf,
    apply: bool,
) -> Result<(), Box<dyn Error>> {
    let target_id = ItemId::parse(BUECHER_ID)?;
    let target = library.folder(target_id).ok_or("/Bücher nicht vorhanden")?;
    if target.name() != "Bücher" || !matches!(target.parent(), Location::Root(_)) || target.unreadable() {
        return Err("Sicherheitsstopp: Zielordner-ID /Bücher stimmt nicht".into());
    }
    let (mut plans, skipped) = read_tag_csv(&csv_path)?;

    // Validate EVERY CSV UUID and current parent before any Cloud write.
    // Old Pfad/Titel may differ after flatten and collision renaming.
    for plan in &mut plans {
        let doc = library.document(plan.id).ok_or_else(||
            format!("Sicherheitsstopp: Dokument-ID fehlt in Cloud: {} ({})", plan.id, plan.title_in_csv))?;
        if doc.unreadable() || !matches!(doc.top(), Top::Root) ||
            !matches!(doc.parent(), Location::Folder(parent) if parent.id() == target_id) {
            return Err(format!("Sicherheitsstopp: Dokument liegt nicht direkt in /Bücher: {} ({})", plan.id, plan.title_in_csv).into());
        }
        plan.existing = doc.tags().map(str::to_owned).collect();
        plan.to_add = plan.requested.iter()
            .filter(|tag| !plan.existing.contains(tag))
            .cloned()
            .collect();
    }

    let total_added: usize = plans.iter().map(|plan| plan.to_add.len()).sum();
    let changed = plans.iter().filter(|plan| !plan.to_add.is_empty()).count();
    println!("Modus: {}", if apply { "INHALTS-TAGS SCHREIBEN" } else { "DRY-RUN – NUR VORSCHAU" });
    println!("Plan: {}", csv_path.display());
    println!("Bereich: ausschliesslich Dokumente DIREKT in /Bücher");
    println!("CSV-Bücher: {}; Notebook-Einträge übersprungen: {}", plans.len(), skipped);
    println!("Dokumente mit neuen Tags: {changed}; neue Tags insgesamt: {total_added}");
    for plan in &plans {
        if !plan.to_add.is_empty() {
            println!("TAG: {} [ID: {}] + {:?}", plan.title_in_csv, plan.id, plan.to_add);
        }
    }
    if !apply {
        println!("DRY-RUN fertig. Keine Änderungen durchgeführt.");
        println!("Nach Kontrolle: cargo run -- import-tags --csv '{}' --apply", csv_path.display());
        return Ok(());
    }
    if total_added == 0 {
        println!("Keine neuen Tags erforderlich; alle Einträge sind bereits aktuell.");
        return Ok(());
    }
    println!("PHASE 1/2: Tags ergänzen ...");
    for (i, plan) in plans.iter().enumerate() {
        if !plan.to_add.is_empty() {
            let mut doc = library.document(plan.id).ok_or("Dokument vor Tagging verschwunden")?;
            for tag in &plan.to_add { doc = doc.add_tag(tag).await?; }
        }
        if (i + 1) % 10 == 0 || i + 1 == plans.len() {
            println!("Fortschritt: {}/{}", i + 1, plans.len());
        }
    }
    println!("PHASE 2/2: Cloud-Sync und Verifikation ...");
    sync_checked(library).await?;
    for plan in &plans {
        let doc = library.document(plan.id).ok_or("Dokument nach Tag-Sync verschwunden")?;
        if !matches!(doc.parent(), Location::Folder(parent) if parent.id() == target_id) {
            return Err(format!("Dokument nach Sync nicht mehr in /Bücher: {}", plan.id).into());
        }
        let current: HashSet<String> = doc.tags().map(str::to_owned).collect();
        if plan.existing.iter().any(|tag| !current.contains(tag)) ||
            plan.requested.iter().any(|tag| !current.contains(tag)) {
            return Err(format!("Sicherheitsstopp: Tags fehlen nach Sync an ID {}", plan.id).into());
        }
    }
    println!("ERFOLG: {} neue Tags an {} Dokumenten. Alle {} Buch-IDs verifiziert.", total_added, changed, plans.len());
    println!("Vorhandene Tags erhalten; keine Verschiebungen, Umbenennungen oder Löschungen.");
    Ok(())
}

fn audit_one(library: &Library<NativePlatform>, id: ItemId) -> Result<(), Box<dyn Error>> {
    println!("AUDIT (nur lesen), Dokument-ID: {id}");
    let doc = library.document(id).ok_or("ID nicht in der geladenen Bibliothek auffindbar. Bitte Papierkorb auf dem Gerät überprüfen.")?;
    println!("Name: {}", doc.name());
    println!("Aktive Bibliothek: {}", matches!(doc.top(), Top::Root));
    match doc.parent() {
        Location::Folder(folder) => println!("Elternordner: {} [ID: {}]", folder.name(), folder.id()),
        Location::Root(_) => println!("Ort: Root"),
        Location::Trash(_) => println!("Ort: Papierkorb"),
        _ => println!("Ort: anderer Bereich"),
    }
    println!("Tags: {:?}", doc.tags().collect::<Vec<_>>());
    Ok(())
}

async fn run() -> Result<bool, Box<dyn Error>> {
    let Some(command) = parse_cli()? else { return Ok(true); };
    let command = match command {
        Command::Register { output } => return register_device_token(output).await,
        other => other,
    };
    let device = load_device_token()?;
    let api = Client::new(NativePlatform::default(), &device, &ClientOptions::default());
    let command = match command {
        Command::Inventory { output, folder, body_hashes } =>
            return inventory::run(&api, &output, folder, body_hashes).await,
        Command::FetchBook { folder, document, revision, output } => {
            fetch_book::run(&api, folder, document, &revision, &output).await?;
            return Ok(true);
        }
        Command::FetchBatch { folder, manifest, report } => {
            fetch_book::run_batch(&api, folder, &manifest, &report).await?;
            return Ok(true);
        }
        Command::UploadSelected { folder, input, name, metadata } => {
            selected_upload::run(&api, folder, &input, &name, &metadata).await?;
            return Ok(true);
        }
        Command::TrashSelected { folder, manifest, report } => {
            println!("{}", trash_selected::run(api, folder, &manifest, &report).await?);
            return Ok(true);
        }
        Command::ReadingState { folder, manifest, output } => {
            reading_state::run(api, folder, &manifest, &output).await?;
            return Ok(true);
        }
        Command::ApplyReadingState { folder, manifest, report, apply } => {
            let result = reading_state_apply::run(api, folder, &manifest, &report, apply).await?;
            println!("{}", serde_json::to_string(&result)?);
            return Ok(true);
        }
        Command::PilotFolder { apply } => {
            pilot::folder(&api, apply).await?;
            return Ok(true);
        }
        Command::PilotUpload { folder, input, apply } => {
            pilot::upload(&api, folder, &input, apply).await?;
            return Ok(true);
        }
        Command::PilotTags { folder, document, revision, tags, apply } => {
            pilot::add_tags(&api, folder, document, &revision, &tags, apply).await?;
            return Ok(true);
        }
        Command::ApplyTagPlan { path } => {
            println!("{}", tag_batch::run(&api, &path).await?);
            return Ok(true);
        }
        command => command,
    };
    let mut options = LibraryOptions::default();
    if matches!(command, Command::Tag(_)) {
        options.fetch_pages = false;
    }
    let library = Library::load(api, &options).await?;
    sync_checked(&library).await?;
    match command {
        Command::Tag(args) => tag_one(&library, args).await?,
        Command::Flatten { apply, rename_conflicts } =>
            flatten_books(&library, apply, rename_conflicts).await?,
        Command::ImportTags { csv_path, apply } =>
            import_tags(&library, csv_path, apply).await?,
        Command::Audit { id } => audit_one(&library, id)?,
        Command::Register { .. } | Command::Inventory { .. } | Command::FetchBook { .. } | Command::FetchBatch { .. } | Command::UploadSelected { .. } |
        Command::TrashSelected { .. } |
        Command::ReadingState { .. } |
        Command::ApplyReadingState { .. } |
        Command::PilotFolder { .. } | Command::PilotUpload { .. } | Command::PilotTags { .. } |
        Command::ApplyTagPlan { .. } =>
            unreachable!("direct cloud commands handled without library sync"),
    }
    Ok(true)
}

#[tokio::main]
async fn main() -> Result<std::process::ExitCode, Box<dyn Error>> {
    Ok(if run().await? {
        std::process::ExitCode::SUCCESS
    } else {
        std::process::ExitCode::from(2)
    })
}

#[cfg(test)]
mod registration_tests {
    use super::save_device_token;
    use std::fs;
    use std::os::unix::fs::PermissionsExt;
    use std::path::PathBuf;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn token_file_is_private_and_never_overwritten() {
        let nonce = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let path = std::env::temp_dir().join(format!("remarkable-device-token-{nonce}"));
        save_device_token(&path, "test-token").unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), "test-token");
        assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        assert!(save_device_token(&path, "replacement-token").is_err());
        assert_eq!(fs::read_to_string(&path).unwrap(), "test-token");
        fs::remove_file(PathBuf::from(path)).unwrap();
    }
}
