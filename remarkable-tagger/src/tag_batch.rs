//! Apply additive tag changes with an account-root compare-and-swap.
use rmapi::files::{DocumentContent, FileRole, Metadata, PageIdSeed, Tag, Tags};
use rmapi::platform::Platform;
use rmapi::raw::{Broadcast, ItemIndex, RootIndex, SchemaVersion};
use rmapi::{BodyKind, Client, DocumentKind, ItemFile, ItemId, ItemKind, Parent};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::error::Error;
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

fn text<'a>(row: &'a Value, key: &str) -> Result<&'a str, &'static str> {
    row[key].as_str().ok_or("Ungültiger Tag-Plan")
}

fn tag_set(value: &Value) -> Result<BTreeSet<String>, Box<dyn Error>> {
    Ok(value
        .as_array()
        .ok_or("Ungültige Tag-Liste")?
        .iter()
        .map(|tag| tag.as_str().map(str::to_owned).ok_or("Ungültiger Tag"))
        .collect::<Result<_, _>>()?)
}

async fn book_in_scope<P: Platform>(
    client: &Client<P>,
    root: &RootIndex,
    folder: ItemId,
    id: ItemId,
    revision: &str,
) -> Result<(ItemIndex, Metadata), Box<dyn Error>> {
    let raw = client.raw();
    let book = root.get(id).ok_or("Cloud-Dokument fehlt")?;
    if book.hash.to_string() != revision {
        return Err("Cloud-Dokumentrevision hat sich geändert".into());
    }
    let files = raw.item_index(book.item()).await?;
    let file = files
        .role(FileRole::Metadata)
        .ok_or("Cloud-Dokumentmetadaten fehlen")?;
    let metadata = Metadata::parse(&raw.blob(file).await?)?;
    if metadata.kind() != ItemKind::Document || metadata.deleted().unwrap_or(false) {
        return Err("Cloud-Dokument ist kein aktives Buch".into());
    }
    let mut parent = metadata.parent();
    let mut visited = BTreeSet::new();
    while let Parent::Folder(ancestor) = parent {
        if !visited.insert(ancestor) {
            return Err("Zyklische Cloud-Ordnerzuordnung".into());
        }
        let entry = root.get(ancestor).ok_or("Cloud-Ordner fehlt")?;
        let files = raw.item_index(entry.item()).await?;
        let file = files
            .role(FileRole::Metadata)
            .ok_or("Cloud-Ordnermetadaten fehlen")?;
        let metadata = Metadata::parse(&raw.blob(file).await?)?;
        if metadata.kind() != ItemKind::Folder || metadata.deleted().unwrap_or(false) {
            return Err("Cloud-Ordner ist nicht aktiv".into());
        }
        parent = metadata.parent();
    }
    if parent != Parent::Root || !visited.contains(&folder) {
        return Err("Dokument liegt außerhalb des aktiven Cloud-Ordners".into());
    }
    Ok((files, metadata))
}

async fn read_content<P: Platform>(
    client: &Client<P>,
    file: &ItemFile,
) -> Result<(DocumentContent, Value), Box<dyn Error>> {
    let bytes = client.raw().blob(file).await?;
    let content = DocumentContent::parse(&bytes, 0, PageIdSeed::random())?;
    if !matches!(content.file_type(), DocumentKind::Epub | DocumentKind::Pdf) {
        return Err("Cloud-Dokument ist weder EPUB noch PDF".into());
    }
    Ok((content, serde_json::from_slice(&bytes)?))
}

fn names(content: &DocumentContent) -> BTreeSet<String> {
    content
        .tags()
        .into_iter()
        .flat_map(Tags::names)
        .map(str::to_owned)
        .collect()
}

pub async fn run<P: Platform>(
    client: &Client<P>,
    plan_path: &Path,
) -> Result<Value, Box<dyn Error>> {
    let plan: Value = serde_json::from_slice(&std::fs::read(plan_path)?)?;
    let folder = ItemId::parse(text(&plan, "folder_id")?)?;
    let changes = plan["documents"].as_array().ok_or("Ungültiger Tag-Plan")?;
    if plan["schema_version"] != 1 || changes.is_empty() {
        return Err("Ungültiger oder leerer Tag-Plan".into());
    }
    let raw = client.raw();
    eprintln!("Cloud-Abgleich: Ausgangsstand prüfen");
    let root = raw.root().await?;
    if root.schema_version != SchemaVersion::V4 {
        return Err("Cloud-Schreibzugriff benötigt einen Index in Schema 4".into());
    }
    let mut index = raw.root_index(root.hash).await?;
    let now = u64::try_from(SystemTime::now().duration_since(UNIX_EPOCH)?.as_millis())?;
    let mut uploads = Vec::new();
    let mut expected = BTreeMap::new();
    for row in changes {
        let id = ItemId::parse(text(row, "cloud_id")?)?;
        let revision = text(row, "cloud_revision")?;
        let (mut files, metadata) = book_in_scope(client, &index, folder, id, revision).await?;
        let content_file = files
            .role(FileRole::Content)
            .ok_or("Cloud-Dokumentinhalt fehlt")?
            .clone();
        let expected_body = text(row, "sha256")?;
        let body_role = match text(row, "format")? {
            "epub" => FileRole::Body(BodyKind::Epub),
            "pdf" => FileRole::Body(BodyKind::Pdf),
            _ => return Err("Cloud-Dokument ist weder EPUB noch PDF".into()),
        };
        let actual_body = files.role(body_role).ok_or("Cloud-Originaldatei fehlt")?;
        if actual_body.hash.to_string() != expected_body {
            return Err("Cloud-Originaldatei hat sich seit der Zuordnung geändert".into());
        }
        let (content, mut body) = read_content(client, &content_file).await?;
        let before = tag_set(&row["before"])?;
        let additions = tag_set(&row["add"])?;
        let actual = names(&content);
        if before != actual
            || additions.iter().any(|tag| {
                tag.is_empty()
                    || tag.trim() != tag
                    || tag.chars().count() > 20
                    || tag.chars().any(char::is_control)
            })
        {
            return Err(
                "Cloud-Tags wurden geändert oder der Plan enthält einen ungültigen Tag".into(),
            );
        }
        let after: BTreeSet<_> = before.union(&additions).cloned().collect();
        if expected
            .insert(id, (revision.to_owned(), after.clone()))
            .is_some()
        {
            return Err("Mehrere Änderungspläne für dieselbe Cloud-ID".into());
        }
        if after == before {
            continue;
        }
        let metadata_file = files
            .role(FileRole::Metadata)
            .ok_or("Cloud-Dokumentmetadaten fehlen")?
            .clone();
        let mut meta: Value = serde_json::from_slice(&raw.blob(&metadata_file).await?)?;
        let mut tags = match content.tags().cloned().unwrap_or_default() {
            Tags::Structured(tags) => tags,
            Tags::Legacy(names) => names.into_iter().map(|name| Tag::new(name, 0)).collect(),
            _ => return Err("Unbekanntes Cloud-Tag-Format".into()),
        };
        tags.extend(
            additions
                .difference(&before)
                .map(|name| Tag::new(name.clone(), now)),
        );
        body["tags"] = json!(tags);
        let date = now.max(metadata.last_modified());
        meta["lastModified"] = if meta["lastModified"].is_string() {
            json!(date.to_string())
        } else {
            json!(date)
        };
        meta["version"] = json!(meta["version"].as_i64().unwrap_or(0).saturating_add(1));
        meta["metadatamodified"] = json!(true);
        for (file, value) in [(content_file, body), (metadata_file, meta)] {
            let bytes = serde_json::to_vec(&value)?;
            let length = bytes.len() as u64;
            let blob = raw.stage_text(id, file.name.clone(), bytes);
            files.insert(ItemFile::new(id, file.name, blob.hash(), length));
            uploads.push(blob);
        }
        let (entry, blob) = raw.stage_item_index(id, &files, root.schema_version);
        index.insert(entry);
        uploads.push(blob);
        expected.get_mut(&id).unwrap().0 = entry.hash.to_string();
    }
    if !uploads.is_empty() {
        eprintln!(
            "Cloud-Abgleich: {} geänderte Dateien bereitstellen",
            uploads.len()
        );
        let new_root = raw.stage_root_index(&index);
        let hash = new_root.hash();
        uploads.push(new_root);
        raw.upload_many(uploads).await?;
        eprintln!("Cloud-Abgleich: geprüfte Generation bestätigen");
        // Never retry with a newer root. A concurrent move or edit invalidates
        // the folder check and must be planned again from a fresh inventory.
        raw.put_root(hash, root.generation, Broadcast::Notify)
            .await?;
    }
    eprintln!("Cloud-Abgleich: Tags erneut lesen");
    let verified = raw.root_index(raw.root().await?.hash).await?;
    let mut documents = Vec::new();
    for (id, (revision, tags)) in expected {
        let (files, _) = book_in_scope(client, &verified, folder, id, &revision).await?;
        let file = files
            .role(FileRole::Content)
            .ok_or("Cloud-Dokumentinhalt fehlt")?;
        let (content, _) = read_content(client, file).await?;
        let actual = names(&content);
        if actual != tags {
            return Err("Cloud-Tags stimmen nach dem Abgleich nicht mit dem Plan überein".into());
        }
        documents
            .push(json!({"cloud_id": id.to_string(), "cloud_revision": revision, "tags": tags}));
    }
    Ok(json!({"folder_id": folder.to_string(), "documents": documents}))
}
