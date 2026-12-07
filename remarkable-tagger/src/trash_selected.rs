//! Move explicitly selected, revision-checked documents to the recoverable Cloud trash.
use rmapi::library::{
    Document, Entry, Folder, Handles, Library, LibraryOptions, Place, SyncOptions, Top,
};
use rmapi::platform::native::NativePlatform;
use rmapi::{BodyKind, Client, ItemId};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap};
use std::error::Error;
use std::fs::OpenOptions;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

struct SelectedDocument {
    id: ItemId,
    revision: String,
    format: String,
}

fn text<'a>(value: &'a Value, key: &str) -> Result<&'a str, &'static str> {
    value[key].as_str().ok_or("Ungültiger Löschplan")
}

fn parse_plan(
    value: &Value,
    selected_folder: ItemId,
) -> Result<Vec<SelectedDocument>, Box<dyn Error>> {
    if value["schema_version"] != 1 || ItemId::parse(text(value, "folder_id")?)? != selected_folder
    {
        return Err("Löschplan gehört zu einem anderen Cloud-Ordner".into());
    }
    let rows = value["documents"]
        .as_array()
        .ok_or("Löschplan enthält keine Dokumente")?;
    if rows.is_empty() {
        return Err("Löschplan ist leer".into());
    }
    let mut ids = BTreeSet::new();
    let mut result = Vec::with_capacity(rows.len());
    for row in rows {
        let id = ItemId::parse(text(row, "cloud_id")?)?;
        let revision = text(row, "cloud_revision")?.to_owned();
        let format = text(row, "format")?.to_ascii_lowercase();
        if revision.is_empty() || !matches!(format.as_str(), "epub" | "pdf") || !ids.insert(id) {
            return Err("Löschplan enthält eine ungültige Revision, ein nicht unterstütztes Format oder doppelte IDs".into());
        }
        result.push(SelectedDocument {
            id,
            revision,
            format,
        });
    }
    Ok(result)
}

fn collect_documents<'a>(
    folder: &Folder<&'a Library<NativePlatform>>,
    output: &mut HashMap<ItemId, Document<&'a Library<NativePlatform>>>,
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

pub async fn run(
    client: Client<NativePlatform>,
    selected_folder: ItemId,
    manifest_path: &Path,
    report_path: &Path,
) -> Result<Value, Box<dyn Error>> {
    let manifest: Value = serde_json::from_slice(&std::fs::read(manifest_path)?)?;
    let selected = parse_plan(&manifest, selected_folder)?;
    let library = Library::load(client, &LibraryOptions::default()).await?;
    let before = library.sync(&SyncOptions::default()).await?;
    if !before.report().lost_edits().is_empty()
        || !before.report().conflicts().is_empty()
        || library.unsent() > 0
    {
        return Err(
            "Sicherheitsstopp: Cloud-Sync vor dem Verschieben unvollständig oder mit Konflikten"
                .into(),
        );
    }
    let folder = library
        .folder(selected_folder)
        .ok_or("Konfigurierter Cloud-Ordner fehlt")?;
    if folder.top() != Top::Root {
        return Err("Konfigurierter Cloud-Ordner ist nicht aktiv".into());
    }
    let mut scoped = HashMap::new();
    collect_documents(&folder, &mut scoped);
    let mut checked = Vec::with_capacity(selected.len());
    for row in selected {
        let document = scoped
            .get(&row.id)
            .ok_or("Ausgewähltes Dokument liegt nicht im konfigurierten Cloud-Ordner")?;
        if document.unreadable()
            || document.hash().map(|hash| hash.to_string()).as_deref()
                != Some(row.revision.as_str())
        {
            return Err(format!("Sicherheitsstopp: Cloud-Buch {} ist unlesbar oder seine Revision hat sich geändert", row.id).into());
        }
        let expected = match row.format.as_str() {
            "epub" => BodyKind::Epub,
            "pdf" => BodyKind::Pdf,
            _ => unreachable!(),
        };
        if !document
            .files()
            .any(|file| file.body_kind() == Some(expected))
        {
            return Err(format!(
                "Sicherheitsstopp: Format von Cloud-Buch {} stimmt nicht mehr",
                row.id
            )
            .into());
        }
        checked.push((row.id, document.name().to_owned(), document.clone()));
    }

    for (_, name, document) in &checked {
        eprintln!("Verschiebe ausgewähltes Cloud-Buch in den Papierkorb: {name}");
        document.trash()?;
    }
    let outcome = library.sync(&SyncOptions::default()).await?;
    if !outcome.report().lost_edits().is_empty()
        || !outcome.report().conflicts().is_empty()
        || library.unsent() > 0
    {
        return Err("Cloud-Verschieben nicht vollständig bestätigt; Geräteansicht vor erneutem Versuch aktualisieren".into());
    }
    let mut receipt_rows = Vec::with_capacity(checked.len());
    for (id, name, _) in checked {
        let document = library
            .document(id)
            .ok_or("Verschobenes Cloud-Buch fehlt bei der Nachprüfung")?;
        if document.top() != Top::Trash {
            return Err(format!("Cloud-Buch nicht im Papierkorb bestätigt: {name}").into());
        }
        receipt_rows.push(json!({"cloud_id": id.to_string(), "name": name, "scope": "trash"}));
    }
    let receipt = json!({"schema_version": 1, "folder_id": selected_folder.to_string(),
                         "documents": receipt_rows});
    let bytes = serde_json::to_vec_pretty(&receipt)?;
    let mut output = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(report_path)?;
    output.write_all(&bytes)?;
    output.sync_all()?;
    Ok(receipt)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_selected_folder_format_revision_and_unique_ids() {
        let folder = ItemId::parse("00000000-0000-0000-0000-000000000001").unwrap();
        let doc = "00000000-0000-0000-0000-000000000002";
        let valid = json!({"schema_version": 1, "folder_id": folder.to_string(), "documents": [
            {"cloud_id": doc, "cloud_revision": "aabbcc", "format": "EPUB"}
        ]});
        let parsed = parse_plan(&valid, folder).unwrap();
        assert_eq!(parsed.len(), 1);
        assert_eq!(parsed[0].format, "epub");

        let wrong_folder = json!({"schema_version": 1,
        "folder_id": "00000000-0000-0000-0000-000000000003", "documents": [
            {"cloud_id": doc, "cloud_revision": "rev", "format": "epub"}
        ]});
        assert!(parse_plan(&wrong_folder, folder).is_err());
        let unsupported = json!({"schema_version": 1, "folder_id": folder.to_string(), "documents": [
            {"cloud_id": doc, "cloud_revision": "rev", "format": "pdfa"}
        ]});
        assert!(parse_plan(&unsupported, folder).is_err());
        let duplicate = json!({"schema_version": 1, "folder_id": folder.to_string(), "documents": [
            {"cloud_id": doc, "cloud_revision": "rev", "format": "epub"},
            {"cloud_id": doc, "cloud_revision": "rev", "format": "epub"}
        ]});
        assert!(parse_plan(&duplicate, folder).is_err());
    }
}
