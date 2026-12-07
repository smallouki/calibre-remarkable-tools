//! Read revision-bound reading position and text highlights from selected documents.
use rmapi::library::{Document, Entry, Folder, Handles, HighlightSource, Library, LibraryOptions, Place, SyncOptions, Top};
use rmapi::platform::native::NativePlatform;
use rmapi::{BodyKind, Client, ItemId};
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

fn collect_documents<'a>(
    folder: &Folder<&'a Library<NativePlatform>>,
    output: &mut BTreeMap<ItemId, Document<&'a Library<NativePlatform>>>,
) {
    for entry in folder.children() {
        match entry {
            Entry::Document(document) if document.top() == Top::Root => {
                output.insert(document.id(), document);
            }
            Entry::Folder(child) if child.top() == Top::Root => collect_documents(&child, output),
            _ => {}
        }
    }
}

/// Extract state for exactly the requested linked documents. Never sync queued local edits.
pub async fn run(
    client: Client<NativePlatform>,
    folder_id: ItemId,
    manifest_path: &Path,
    output_path: &Path,
) -> Result<(), Box<dyn Error>> {
    if output_path.symlink_metadata().is_ok() {
        return Err("Ausgabedatei existiert bereits".into());
    }
    let manifest: Value = serde_json::from_slice(&fs::read(manifest_path)?)?;
    if manifest["folder_id"].as_str() != Some(&folder_id.to_string()) {
        return Err("Lesezustandsmanifest gehört zu einem anderen Cloud-Ordner".into());
    }
    let rows = manifest["documents"].as_array().ok_or("Manifest enthält keine Dokumente")?;
    let mut expected = BTreeMap::new();
    for row in rows {
        let id = ItemId::parse(row["cloud_id"].as_str().ok_or("Cloud-ID fehlt")?)?;
        let revision = row["cloud_revision"].as_str().ok_or("Cloud-Revision fehlt")?;
        let format = row["format"].as_str().ok_or("Calibre-Format fehlt")?;
        if !matches!(format, "epub" | "pdf") {
            return Err("Manifest enthält ein nicht unterstütztes Format".into());
        }
        if revision.len() != 64 || !revision.bytes().all(|byte| byte.is_ascii_hexdigit())
            || expected.insert(id, (revision.to_ascii_lowercase(), format.to_owned())).is_some()
        {
            return Err("Manifest enthält ungültige oder doppelte Cloud-IDs/Revisionen".into());
        }
    }

    let library = Library::load(client, &LibraryOptions { fetch_pages: false }).await?;
    if library.unsent() != 0 {
        return Err(concat!("Sicherheitsstopp: rmapi hat lokale, noch nicht synchronisierte Änderungen. ",
            "Lesezustand wird nicht abgerufen, damit sie nicht versehentlich zur Cloud gesendet werden.").into());
    }
    let synced = library.sync(&SyncOptions::default()).await?;
    if !synced.report().lost_edits().is_empty()
        || !synced.report().conflicts().is_empty()
        || library.unsent() != 0
    {
        return Err(concat!("Sicherheitsstopp: Cloud-Zustand konnte konfliktfrei und ohne Schreibvorgänge ",
            "nicht aktualisiert werden").into());
    }
    let folder = library.folder(folder_id).ok_or("Konfigurierter Cloud-Ordner fehlt")?;
    if folder.top() != Top::Root {
        return Err("Konfigurierter Cloud-Ordner ist nicht aktiv".into());
    }
    let mut scoped = BTreeMap::new();
    collect_documents(&folder, &mut scoped);
    let mut documents = Vec::with_capacity(expected.len());
    for (id, (revision, expected_format)) in expected {
        let document = scoped.get(&id).ok_or("Verknüpftes Cloud-Dokument liegt außerhalb des Ordners")?;
        if document.unreadable()
            || document.hash().map(|hash| hash.to_string()).as_deref() != Some(revision.as_str())
        {
            return Err(format!("Sicherheitsstopp: Revision von Cloud-Buch {id} ist veraltet oder unlesbar" ).into());
        }
        let format = document.kind().extension();
        if !matches!(format, "epub" | "pdf") {
            return Err(format!("Nicht unterstütztes Buchformat für {id}: {format}").into());
        }
        let body_kind = if expected_format == "epub" { BodyKind::Epub } else { BodyKind::Pdf };
        let body = document.body_file(Some(body_kind))
            .ok_or("Verknüpftes Format fehlt in der angeforderten Cloud-Revision")?;
        let body_sha256 = body.hash().to_string();
        if expected_format != format {
            return Err(format!("Cloud-Dokument {id} hat Format {format}, erwartet wurde {expected_format}").into());
        }
        let pages = document.pages().await?;
        let page_count = pages.len();
        let mut annotations = Vec::new();
        for page in pages {
            let page_index = page.index();
            let source_page = page.source_page();
            for highlight in page.highlights().await? {
                if highlight.text.trim().is_empty() {
                    continue;
                }
                annotations.push(json!({
                    "kind": "text_highlight",
                    "source": match highlight.source {
                        HighlightSource::Page => "ink",
                        HighlightSource::Highlights => "highlights",
                        _ => "unknown",
                    },
                    "text": highlight.text,
                    "color": format!("{:?}", highlight.color),
                    "page_index": page_index,
                    "source_page": source_page,
                    "start": highlight.start,
                    "length": highlight.length,
                    "rectangles": highlight.rectangles.iter().map(|rect| json!({
                        "x": rect.x, "y": rect.y, "width": rect.width, "height": rect.height,
                    })).collect::<Vec<_>>(),
                }));
            }
        }
        documents.push(json!({
            "cloud_id": id.to_string(),
            "name": document.name(),
            "cloud_revision": revision,
            "format": format,
            "body_sha256": body_sha256,
            "last_opened_index": document.last_opened_index(),
            "page_count": page_count,
            "annotations": annotations,
        }));
    }
    let report = json!({
        "schema_version": 1,
        "folder_id": folder_id.to_string(),
        "documents": documents,
    });
    let mut output = OpenOptions::new().write(true).create_new(true).mode(0o600).open(output_path)?;
    serde_json::to_writer(&mut output, &report)?;
    output.write_all(b"\n")?;
    output.sync_all()?;
    Ok(())
}
