//! Read-only Cloud inventory. This module has no Library or sync dependency.
use rmapi::files::{FileRole, Tags};
use rmapi::platform::native::NativePlatform;
use rmapi::{BodyKind, Client, DocumentKind, DocumentRef, ItemId, ListedItemWithContent, Parent};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::fs::OpenOptions;
use std::io::{BufWriter, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

#[derive(Clone, Copy)]
struct Location {
    parent: Parent,
    deleted: bool,
    folder: bool,
}

fn scope(id: ItemId, locations: &BTreeMap<ItemId, Location>) -> &'static str {
    let (mut current, mut visited) = (id, BTreeSet::new());
    while let Some(location) = locations.get(&current) {
        if location.deleted {
            return "trash";
        }
        if !visited.insert(current) {
            break;
        }
        match location.parent {
            Parent::Root => return "active",
            Parent::Trash => return "trash",
            Parent::Folder(parent) if locations.get(&parent).is_some_and(|entry| entry.folder) => {
                current = parent;
            }
            _ => break,
        }
    }
    "unknown"
}

fn within_folder(id: ItemId, folder: ItemId, locations: &BTreeMap<ItemId, Location>) -> bool {
    if scope(id, locations) != "active" {
        return false;
    }
    let mut current = id;
    while let Some(location) = locations.get(&current) {
        if current == folder {
            return true;
        }
        match location.parent {
            Parent::Folder(parent) => current = parent,
            _ => return false,
        }
    }
    false
}

fn tag_names(tags: Option<&Tags>) -> BTreeSet<&str> {
    tags.into_iter().flat_map(Tags::names).collect()
}

fn increment<'a>(counts: &mut BTreeMap<&'a str, usize>, names: impl IntoIterator<Item = &'a str>) {
    for name in names {
        *counts.entry(name).or_default() += 1;
    }
}

fn locations(items: &[ListedItemWithContent]) -> BTreeMap<ItemId, Location> {
    items
        .iter()
        .map(|entry| {
            let metadata = entry.metadata();
            (
                entry.item().id(),
                Location {
                    parent: metadata.parent(),
                    deleted: metadata.deleted().unwrap_or(false),
                    folder: matches!(entry, ListedItemWithContent::Folder { .. }),
                },
            )
        })
        .collect()
}

fn validate_folder(folder: ItemId, locations: &BTreeMap<ItemId, Location>) -> Result<(), &'static str> {
    if !locations.get(&folder).is_some_and(|entry| entry.folder) || scope(folder, locations) != "active" {
        return Err("Konfigurierter Cloud-Ordner fehlt, ist im Papierkorb oder hat einen unklaren Ordnerbezug");
    }
    Ok(())
}

pub fn scoped_book(
    items: &[ListedItemWithContent],
    folder: ItemId,
    document: ItemId,
    revision: &str,
) -> Result<(DocumentRef, BodyKind), &'static str> {
    let locations = locations(items);
    validate_folder(folder, &locations)?;
    if !within_folder(document, folder, &locations) {
        return Err("Dokument liegt außerhalb des aktiven Cloud-Ordners");
    }
    for entry in items {
        if let ListedItemWithContent::Document { item, content, .. } = entry {
            if item.id() != document {
                continue;
            }
            if item.hash().to_string() != revision {
                return Err("Cloud-Revision hat sich geändert. Inventar aktualisieren.");
            }
            let kind = match content.file_type() {
                DocumentKind::Epub => BodyKind::Epub,
                DocumentKind::Pdf => BodyKind::Pdf,
                _ => return Err("Dokument ist weder EPUB noch PDF"),
            };
            return Ok((*item, kind));
        }
    }
    Err("Cloud-Dokument konnte nicht gelesen werden")
}

fn report(
    items: &[ListedItemWithContent],
    unreadable_ids: Vec<String>,
    folder: Option<ItemId>,
) -> Result<Value, &'static str> {
    let locations = locations(items);
    if let Some(id) = folder {
        validate_folder(id, &locations)?;
    }
    let mut documents = Vec::new();
    let mut folders = Vec::new();
    let mut document_tags = BTreeMap::new();
    let mut book_tags = BTreeMap::new();
    let mut folder_tags = BTreeMap::new();
    let mut page_tags = BTreeMap::new();
    let mut unknown_items = 0;
    for entry in items {
        if matches!(entry, ListedItemWithContent::Template { .. }) {
            continue;
        }
        let reference = entry.item();
        if folder.is_some_and(|id| !within_folder(reference.id(), id, &locations)) {
            continue;
        }
        let metadata = entry.metadata();
        let location = scope(reference.id(), &locations);
        let parent_id = match metadata.parent() {
            Parent::Folder(id) => Some(id.to_string()),
            _ => None,
        };
        let mut row = json!({
            "cloud_id": reference.id().to_string(),
            "cloud_revision": reference.hash().to_string(),
            "name": metadata.name(),
            "parent_folder_id": parent_id,
            "scope": location,
        });
        unknown_items += usize::from(location == "unknown");
        match entry {
            ListedItemWithContent::Document { content, .. } => {
                let tags = tag_names(content.tags());
                let pages: BTreeSet<_> = content
                    .page_tags()
                    .unwrap_or_default()
                    .iter()
                    .map(|tag| (tag.page_id.to_string(), tag.name.as_str()))
                    .collect();
                let format = content.file_type().extension();
                if location == "active" {
                    increment(&mut document_tags, tags.iter().copied());
                    if matches!(format, "epub" | "pdf") {
                        increment(&mut book_tags, tags.iter().copied());
                    }
                    increment(&mut page_tags, pages.iter().map(|(_, name)| *name));
                }
                row["format"] = json!(format);
                row["authors"] = json!(content.book_info().authors);
                row["size_bytes"] = json!(content.size_in_bytes().and_then(|size| size.parse::<u64>().ok()));
                row["last_modified_ms"] = json!(metadata.last_modified());
                row["last_opened_ms"] = json!(metadata.last_opened());
                row["last_opened_index"] = json!(content.last_opened_page());
                row["page_count"] = json!(content.page_count());
                row["tags"] = json!(tags);
                row["page_tags"] = json!(pages
                    .iter()
                    .map(|(page_id, name)| json!({"page_id": page_id, "name": name}))
                    .collect::<Vec<_>>());
                documents.push(row);
            }
            ListedItemWithContent::Folder { content, .. } => {
                let tags = tag_names(content.tags());
                if location == "active" {
                    increment(&mut folder_tags, tags.iter().copied());
                }
                row["tags"] = json!(tags);
                folders.push(row);
            }
            _ => {}
        }
    }
    let unreadable_count = unreadable_ids.len();
    Ok(json!({
        "schema_version": 1,
        "root_folder_id": folder.map(|id| id.to_string()),
        "unreadable_count": unreadable_count,
        "documents": documents,
        "folders": folders,
        "active_tag_counts": {
            "documents": document_tags,
            "books": book_tags,
            "folders": folder_tags,
            "pages": page_tags,
        },
        "unreadable_item_ids": if folder.is_some() { Vec::new() } else { unreadable_ids },
        "unknown_scope_count": unknown_items,
    }))
}

pub async fn run(
    client: &Client<NativePlatform>,
    output: &Path,
    folder: Option<ItemId>,
    body_hashes: bool,
) -> Result<bool, Box<dyn Error>> {
    if output.symlink_metadata().is_ok() {
        return Err("Ausgabedatei existiert bereits".into());
    }
    // Reads only the item index, .metadata and .content. The latter is document
    // structure and tags, not the EPUB/PDF body or handwritten layers.
    let listing = client.list_items_with_content().await.map_err(|error| {
        if error.is_unauthorized() {
            "Die Cloud hat den Device-Token abgelehnt"
        } else {
            eprintln!("Cloud-Inventarabruf fehlgeschlagen: {error:?}");
            "Cloud-Inventar konnte nicht abgerufen werden (Verbindung oder Antwort prüfen)"
        }
    })?;
    let ids = listing
        .unreadable()
        .iter()
        .map(|(item, _)| item.id().to_string())
        .collect();
    let mut report = report(listing.items(), ids, folder)?;
    if body_hashes {
        let references: BTreeMap<_, _> = listing.items().iter().filter_map(|row| match row {
            ListedItemWithContent::Document { item, .. } => Some((item.id().to_string(), *item)),
            _ => None,
        }).collect();
        let mut unavailable = 0;
        for row in report["documents"].as_array_mut().expect("inventory documents") {
            let kind = match row["format"].as_str() {
                Some("epub") => BodyKind::Epub,
                Some("pdf") => BodyKind::Pdf,
                _ => continue,
            };
            let item = references[row["cloud_id"].as_str().expect("cloud ID")];
            let index = client.raw().item_index(item).await?;
            if let Some(body) = index.role(FileRole::Body(kind)) {
                row["original_body_sha256"] = json!(body.hash.to_string());
                row["original_body_size"] = json!(body.size);
            } else {
                unavailable += 1;
            }
        }
        report["body_hash_unavailable_count"] = json!(unavailable);
    }
    let mut file = BufWriter::new(
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(output)?,
    );
    serde_json::to_writer(&mut file, &report)?;
    writeln!(file)?;
    file.flush()?;
    let errors = report["unreadable_count"].as_u64().unwrap();
    let unknown = report["unknown_scope_count"].as_u64().unwrap();
    println!(
        "{} Dokumente, {} Ordner, {} nicht lesbar, {} unklare Ordnerbezüge",
        report["documents"].as_array().unwrap().len(),
        report["folders"].as_array().unwrap().len(),
        errors,
        unknown
    );
    println!("Inventar: {}", output.display());
    Ok(errors == 0 && unknown == 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_trash_ancestors_and_reports_broken_hierarchies() {
        let id = |suffix| ItemId::parse(&format!("00000000-0000-0000-0000-{suffix:012}")).unwrap();
        let folder = |parent| Location {
            parent,
            deleted: false,
            folder: true,
        };
        let mut locations = BTreeMap::from([
            (id(1), folder(Parent::Root)),
            (id(2), folder(Parent::Folder(id(1)))),
            (id(3), folder(Parent::Folder(id(4)))),
            (id(4), folder(Parent::Folder(id(3)))),
            (id(5), folder(Parent::Folder(id(9)))),
            (id(6), folder(Parent::Trash)),
        ]);
        assert_eq!(scope(id(2), &locations), "active");
        assert_eq!(scope(id(3), &locations), "unknown");
        assert_eq!(scope(id(5), &locations), "unknown");
        assert_eq!(scope(id(6), &locations), "trash");
        assert!(within_folder(id(2), id(1), &locations));
        assert!(!within_folder(id(1), id(2), &locations));
        assert!(!within_folder(id(5), id(1), &locations));
        locations.get_mut(&id(1)).unwrap().deleted = true;
        assert!(!within_folder(id(2), id(1), &locations));
        assert_eq!(scope(id(2), &locations), "trash");
    }

    #[test]
    fn counts_each_document_tag_once_and_keeps_original_spelling() {
        let tags = Tags::Legacy(vec![
            "Science Fiction".into(),
            "Science Fiction".into(),
            "SF".into(),
        ]);
        let mut counts = BTreeMap::new();
        increment(&mut counts, tag_names(Some(&tags)));
        assert_eq!(counts, BTreeMap::from([("SF", 1), ("Science Fiction", 1)]));
    }
}
