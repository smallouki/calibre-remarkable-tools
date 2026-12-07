//! Create-only Cloud pilot. No library sync, edit, move or delete operations.
use crate::inventory::scoped_book;
use rmapi::platform::native::{NativeBody, NativePlatform};
use rmapi::platform::Platform;
use rmapi::DocumentOptions;
use rmapi::{BodyKind, Client, Destination, DocumentBody, FolderRef, ItemId, ListedItem, Parent};
use serde_json::json;
use std::collections::BTreeSet;
use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

const FOLDER: &str = "Calibre-Sync-Test";
const TAG: &str = "Quelle:Calibre";
const EPUB_NAME: &str = "Calibre-Pilot EPUB";
const PDF_NAME: &str = "Calibre-Pilot PDF";

pub(super) fn test_folder(
    items: &[ListedItem],
    requested: Option<ItemId>,
) -> Result<Option<FolderRef>, &'static str> {
    let mut found = None;
    for item in items {
        let metadata = item.metadata();
        if metadata.deleted().unwrap_or(false)
            || metadata.parent() != Parent::Root
            || metadata.name() != FOLDER
        {
            continue;
        }
        let ListedItem::Folder { item, .. } = item else {
            return Err("Der Testordnername ist bereits durch ein anderes Element belegt");
        };
        if found.replace(*item).is_some() {
            return Err("Der Testordnername ist mehrdeutig");
        }
    }
    if requested.is_some_and(|id| found.is_none_or(|folder| folder.id() != id)) {
        return Err("Die UUID gehört nicht zum aktiven Testordner auf oberster Ebene");
    }
    Ok(found)
}

pub async fn folder(client: &Client<NativePlatform>, apply: bool) -> Result<(), Box<dyn Error>> {
    let listing = client
        .list_items()
        .await
        .map_err(|_| "Cloud-Inventar nicht verfügbar")?;
    if !listing.unreadable().is_empty() {
        return Err("Cloud-Inventar unvollständig".into());
    }
    if let Some(existing) = test_folder(listing.items(), None)? {
        println!(
            "{}",
            json!({"status": "exists", "folder_id": existing.id().to_string()})
        );
    } else if apply {
        let created = client
            .create_folder(FOLDER, Destination::Root)
            .await
            .map_err(|_| {
                "Ergebnis der Ordneranlage unklar. Vor Wiederholung das Inventar prüfen."
            })?;
        println!(
            "{}",
            json!({"status": "created", "folder_id": created.id().to_string()})
        );
    } else {
        println!("{}", json!({"status": "preview", "create_folder": FOLDER}));
    }
    Ok(())
}

pub async fn upload(
    client: &Client<NativePlatform>,
    folder_id: ItemId,
    input: &Path,
    apply: bool,
) -> Result<(), Box<dyn Error>> {
    let (kind, name) = match input.extension().and_then(|ext| ext.to_str()) {
        Some("epub") => (BodyKind::Epub, EPUB_NAME),
        Some("pdf") => (BodyKind::Pdf, PDF_NAME),
        _ => return Err("Der Pilot benötigt eine EPUB- oder PDF-Testdatei".into()),
    };
    let bytes = fs::read(input)?;
    if bytes.is_empty() || bytes.len() > 5 * 1024 * 1024 {
        return Err("Die Testdatei muss zwischen 1 Byte und 5 MiB groß sein".into());
    }
    let listing = client
        .list_items()
        .await
        .map_err(|_| "Cloud-Inventar nicht verfügbar")?;
    if !listing.unreadable().is_empty() {
        return Err("Cloud-Inventar unvollständig".into());
    }
    let target = test_folder(listing.items(), Some(folder_id))?.ok_or("Testordner fehlt")?;
    let occupied = listing.items().iter().any(|entry| {
        let metadata = entry.metadata();
        metadata.parent() == Parent::Folder(folder_id)
            && metadata.name() == name
            && !metadata.deleted().unwrap_or(false)
    });
    if occupied {
        return Err(
            "Ein Testdokument mit diesem Namen existiert. Für den Rückimport das Inventar lesen."
                .into(),
        );
    }
    if !apply {
        println!(
            "{}",
            json!({"status": "preview", "folder_id": folder_id.to_string(),
                            "name": name, "bytes": bytes.len(), "tag": TAG})
        );
        return Ok(());
    }

    // An uncertain response must not trigger a retry with a new Cloud ID.
    let receipt_path = input.with_extension(format!("{}.pilot-upload.jsonl", kind.extension()));
    let mut receipt = OpenOptions::new()
        .create_new(true)
        .write(true)
        .mode(0o600)
        .open(receipt_path)?;
    writeln!(
        receipt,
        "{}",
        json!({"status": "started", "folder_id": folder_id.to_string(), "name": name})
    )?;
    receipt.sync_all()?;
    let body = NativeBody::from_bytes(bytes);
    let options = DocumentOptions {
        tags: &[TAG],
        ..DocumentOptions::default()
    };
    let document = client
        .create_document(
            name,
            DocumentBody::Given { body: &body, kind },
            target,
            &options,
        )
        .await
        .map_err(|_| "Upload-Ergebnis unklar. Vor einem weiteren Upload das Inventar prüfen.")?;
    let result = json!({"status": "created", "cloud_id": document.id().to_string(),
                        "cloud_revision": document.hash().to_string()});
    writeln!(receipt, "{result}")?;
    receipt.sync_all()?;
    println!("{result}");
    Ok(())
}

pub async fn add_tags<P: Platform>(
    client: &Client<P>,
    folder_id: ItemId,
    document: ItemId,
    revision: &str,
    requested: &[String],
    apply: bool,
) -> Result<(), Box<dyn Error>> {
    if requested.iter().any(|tag| {
        tag.is_empty()
            || tag.trim() != tag
            || tag.chars().count() > 20
            || tag.chars().any(char::is_control)
    }) {
        return Err(
            "Cloud-Tags müssen zwischen 1 und 20 Zeichen lang und frei von Steuerzeichen sein"
                .into(),
        );
    }

    let listing = client
        .list_items_with_content()
        .await
        .map_err(|_| "Cloud-Inventar nicht verfügbar")?;
    if !listing.unreadable().is_empty() {
        return Err("Cloud-Inventar unvollständig".into());
    }
    let (book, kind) = scoped_book(listing.items(), folder_id, document, revision)?;
    let mut test_folders = listing.items().iter().filter(|row| {
        row.metadata().parent() == Parent::Root
            && row.metadata().name() == FOLDER
            && !row.metadata().deleted().unwrap_or(false)
    });
    if !matches!(test_folders.next(),
        Some(rmapi::ListedItemWithContent::Folder { item, .. }) if item.id() == folder_id)
        || test_folders.next().is_some()
    {
        return Err("Die UUID gehört nicht zum eindeutigen Testordner auf oberster Ebene".into());
    }
    let entry = listing
        .items()
        .iter()
        .find(|row| row.item().id() == document);
    let Some(rmapi::ListedItemWithContent::Document {
        metadata, content, ..
    }) = entry
    else {
        return Err("Testdokument fehlt".into());
    };
    let expected_name = if kind == BodyKind::Epub {
        EPUB_NAME
    } else {
        PDF_NAME
    };
    let before: BTreeSet<_> = content
        .tags()
        .into_iter()
        .flat_map(|tags| tags.names())
        .collect();
    if metadata.parent() != Parent::Folder(folder_id)
        || metadata.name() != expected_name
        || !before.contains(TAG)
    {
        return Err("Dokument ist kein direktes Kind des Testordners aus diesem Pilot".into());
    }
    let additions: BTreeSet<_> = requested
        .iter()
        .map(String::as_str)
        .filter(|tag| !before.contains(tag))
        .collect();
    if !apply || additions.is_empty() {
        println!(
            "{}",
            json!({"status": if additions.is_empty() { "unchanged" } else { "preview" },
                             "cloud_id": document.to_string(), "add": additions})
        );
        return Ok(());
    }

    let mut content = content.clone();
    for tag in &additions {
        content.add_tag(tag);
    }
    // This conditional operation writes only .content for this one document.
    // The crate rejects a differing .content hash during the commit.
    let updated = client.put_content(book, &mut content).await.map_err(|_| {
        "Tag-Änderung nicht bestätigt. Inventar vor einem weiteren Versuch aktualisieren."
    })?;
    let after = client
        .list_items_with_content()
        .await
        .map_err(|_| "Tag-Nachprüfung fehlgeschlagen")?;
    let revision = updated.hash().to_string();
    scoped_book(after.items(), folder_id, document, &revision)?;
    let Some(rmapi::ListedItemWithContent::Document {
        metadata, content, ..
    }) = after.items().iter().find(|row| row.item().id() == document)
    else {
        return Err("Testdokument fehlt bei der Nachprüfung".into());
    };
    let actual: BTreeSet<_> = content
        .tags()
        .into_iter()
        .flat_map(|tags| tags.names())
        .collect();
    if metadata.parent() != Parent::Folder(folder_id)
        || actual != before.union(&additions).copied().collect()
    {
        return Err("Cloud-Ordner oder Tag-Satz weicht nach dem Schreiben ab".into());
    }
    println!(
        "{}",
        json!({"status": "applied", "cloud_id": document.to_string(),
                         "cloud_revision": revision, "add": additions})
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn upload_cannot_target_an_unknown_folder() {
        assert!(test_folder(&[], Some(ItemId::mint())).is_err());
        assert_eq!(test_folder(&[], None).unwrap(), None);
    }
}
