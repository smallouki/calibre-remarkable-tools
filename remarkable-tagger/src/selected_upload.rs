//! Upload one explicitly selected Calibre book into the configured Cloud folder.
use rmapi::platform::native::NativeBody;
use rmapi::platform::Platform;
use rmapi::{BodyKind, Client, Destination, DocumentBody, DocumentOptions, FolderRef, ItemId, ListedItem, Parent};
use serde_json::json;
use std::error::Error;
use std::path::Path;

pub async fn run(
    client: &Client<impl Platform<Body = NativeBody>>, folder_id: ItemId, input: &Path,
    name: &str, metadata_json: &str,
) -> Result<(), Box<dyn Error>> {
    let kind = match input.extension().and_then(|ext| ext.to_str()).map(str::to_ascii_lowercase).as_deref() {
        Some("epub") => BodyKind::Epub,
        Some("pdf") => BodyKind::Pdf,
        _ => return Err("Nur EPUB oder PDF kann an reMarkable gesendet werden".into()),
    };
    if name.trim().is_empty() || name.chars().count() > 200 || name.chars().any(char::is_control) {
        return Err("Ungültiger Cloud-Dokumentname".into());
    }
    let metadata: serde_json::Value = serde_json::from_str(metadata_json)?;
    let strings = |key: &str| metadata.get(key).and_then(|value| value.as_array())
        .map(|values| values.iter().filter_map(|value| value.as_str().map(str::to_owned)).collect())
        .unwrap_or_default();
    let tags: Vec<String> = strings("tags");
    if tags.iter().any(|tag| tag.trim() != tag || tag.is_empty() || tag.chars().count() > 20 || tag.chars().any(char::is_control)) {
        return Err("Ein Calibre-Tag ist leer oder länger als 20 Zeichen; Upload abgebrochen".into());
    }
    let authors: Vec<String> = strings("authors");
    let title = metadata.get("title").and_then(|value| value.as_str()).filter(|value| !value.is_empty()).unwrap_or(name).to_owned();
    let tag_refs: Vec<&str> = tags.iter().map(String::as_str).collect();
    let author_refs: Vec<&str> = authors.iter().map(String::as_str).collect();

    let listing = client.list_items().await.map_err(|error| format!("Cloud-Inventar nicht verfügbar: {error}"))?;
    if !listing.unreadable().is_empty() { return Err("Cloud-Inventar unvollständig; Upload gestoppt".into()); }
    let folder = listing.items().iter().find_map(|row| match row {
        ListedItem::Folder { item, metadata, .. } if item.id() == folder_id && !metadata.deleted().unwrap_or(false) => Some(*item),
        _ => None,
    }).ok_or("Konfigurierter Cloud-Ordner fehlt oder ist nicht aktiv")?;
    let collision = listing.items().iter().any(|row| {
        let meta = row.metadata();
        meta.parent() == Parent::Folder(folder_id) && meta.name() == name && !meta.deleted().unwrap_or(false)
    });
    if collision { return Err("Namenskollision im Zielordner; vorhandenes Cloud-Dokument bleibt unangetastet".into()); }
    let body = NativeBody::from_file(input);
    let options = DocumentOptions {
        tags: &tag_refs,
        authors: Some(&author_refs),
        title: Some(&title),
        ..DocumentOptions::default()
    };
    let created = client.create_document(
        name, DocumentBody::Given { body: &body, kind }, Destination::Folder(FolderRef::from(folder)), &options,
    ).await.map_err(|error| format!(
        "Upload-Ergebnis unklar: {error}. Vor einem erneuten Senden zuerst die Cloud-Geräteansicht aktualisieren."
    ))?;
    println!("{}", json!({"cloud_id": created.id().to_string(), "name": name,
                         "format": kind.extension(), "revision": created.hash().to_string()}));
    Ok(())
}
