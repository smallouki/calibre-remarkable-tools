//! Apply explicitly reviewed reading positions and additive text highlights.
use rmapi::files::page::Color;
use rmapi::files::{HighlightFragment, HighlightRect};
use rmapi::library::{Entry, Folder, Handles, Library, LibraryOptions, Place, SyncOptions, Top};
use rmapi::platform::native::NativeBody;
use rmapi::platform::Platform;
use rmapi::{BodyKind, Client, ClientFiles, ItemId, ItemRef, OnConflict};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;

fn collect_documents<'a, P: Platform>(
    folder: &Folder<&'a Library<P>>,
    output: &mut BTreeMap<ItemId, rmapi::library::Document<&'a Library<P>>>,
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

fn fragment(annotation: &Value) -> Result<HighlightFragment, Box<dyn Error>> {
    annotation["text"].as_str().ok_or("Textmarkierung enthält keinen Text")?;
    let start = annotation["start"].as_u64().ok_or("Textmarkierung hat keinen gültigen Startoffset")?;
    let length = annotation["length"].as_u64().ok_or("Textmarkierung hat keine gültige Länge")?;
    let start = u32::try_from(start)?;
    let length = u32::try_from(length)?;
    if length == 0 {
        return Err("Textmarkierung hat Länge null".into());
    }
    let color = match annotation["color"].as_str() {
        Some("Black") => 0,
        Some("Gray") => 1,
        Some("White") => 2,
        Some("Yellow") => 3,
        Some("Green") => 4,
        Some("Pink") => 5,
        Some("Blue") => 6,
        Some("Red") => 7,
        Some("GrayOverlap") => 8,
        Some("Highlight") => 9,
        Some("Green2") => 10,
        Some("Cyan") => 11,
        Some("Magenta") => 12,
        Some("Yellow2") => 13,
        Some(_) => return Err("Unbekannte Textmarkierungsfarbe".into()),
        None => u32::try_from(annotation["color"].as_u64().ok_or("Textmarkierungsfarbe fehlt")?)?,
    };
    let rectangles = annotation["rectangles"]
        .as_array()
        .ok_or("Textmarkierung enthält keine Gerätekoordinaten")?
        .iter()
        .map(|rect| {
            let number = |name| rect[name].as_f64().ok_or("Textmarkierungsrechteck ungültig");
            Ok(HighlightRect::new(number("x")?, number("y")?, number("width")?, number("height")?))
        })
        .collect::<Result<Vec<_>, Box<dyn Error>>>()?;
    if rectangles.is_empty() {
        return Err("Textmarkierung enthält keine Gerätekoordinaten".into());
    }
    Ok(HighlightFragment::new(annotation["text"].as_str().unwrap_or_default(),
        Color::from_code(color), start, length, rectangles))
}

fn write_report(path: &Path, report: &Value) -> Result<(), Box<dyn Error>> {
    let mut output = OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)?;
    serde_json::to_writer(&mut output, report)?;
    output.write_all(b"\n")?;
    output.sync_all()?;
    Ok(())
}

/// Plan without writes by default. `apply` is passed only after the Calibre confirmation.
pub async fn run<P: Platform<Body = NativeBody> + 'static>(
    client: Client<P>,
    folder_id: ItemId,
    manifest_path: &Path,
    report_path: &Path,
    apply: bool,
) -> Result<Value, Box<dyn Error>> {
    if report_path.symlink_metadata().is_ok() {
        return Err("Ausgabedatei existiert bereits".into());
    }
    let manifest: Value = serde_json::from_slice(&fs::read(manifest_path)?)?;
    if manifest["schema_version"].as_u64() != Some(1)
        || manifest["folder_id"].as_str() != Some(&folder_id.to_string())
    {
        return Err("Lesestand-Änderungsplan gehört nicht zum gewählten Cloud-Ordner".into());
    }
    let rows = manifest["documents"].as_array().ok_or("Änderungsplan enthält keine Bücher")?;
    if rows.is_empty() {
        return Err("Änderungsplan enthält keine Bücher".into());
    }
    let mut expected = BTreeMap::new();
    for row in rows {
        let id = ItemId::parse(row["cloud_id"].as_str().ok_or("Cloud-ID fehlt")?)?;
        let revision = row["cloud_revision"].as_str().ok_or("Cloud-Revision fehlt")?;
        let format = row["format"].as_str().ok_or("Buchformat fehlt")?;
        let body_hash = row["body_sha256"].as_str().ok_or("SHA-256 des Buchinhalts fehlt")?;
        if !matches!(format, "epub" | "pdf")
            || revision.len() != 64 || !revision.bytes().all(|b| b.is_ascii_hexdigit())
            || body_hash.len() != 64 || !body_hash.bytes().all(|b| b.is_ascii_hexdigit())
            || expected.insert(id, row).is_some()
        {
            return Err("Änderungsplan enthält ungültige oder doppelte Buchdaten".into());
        }
        if let Some(index) = row["last_opened_index"].as_u64() {
            u32::try_from(index)?;
        } else if !row["last_opened_index"].is_null() {
            return Err("Lesestand muss ein nichtnegativer Seitenindex oder null sein".into());
        }
        for annotation in row["annotations"].as_array().ok_or("Anmerkungsliste fehlt")? {
            if annotation["kind"].as_str() != Some("text_highlight") {
                return Err("Nur Textmarkierungen können übertragen werden".into());
            }
            u32::try_from(annotation["page_index"].as_u64().ok_or("Anmerkung ohne Seitenindex")?)?;
            fragment(annotation)?;
        }
    }

    let library = Library::load(client, &LibraryOptions { fetch_pages: false }).await?;
    if library.unsent() != 0 {
        return Err("Sicherheitsstopp: lokale, noch nicht synchronisierte rmapi-Änderungen vorhanden".into());
    }
    let initial_sync = library.sync(&SyncOptions::default()).await?;
    if !initial_sync.report().lost_edits().is_empty()
        || !initial_sync.report().conflicts().is_empty() || library.unsent() != 0
    {
        return Err("Cloud-Stand konnte nicht konfliktfrei und ohne fremde Änderungen aktualisiert werden".into());
    }
    let folder = library.folder(folder_id).ok_or("Zielordner fehlt")?;
    if folder.top() != Top::Root {
        return Err("Zielordner ist nicht aktiv".into());
    }
    let mut scoped = BTreeMap::new();
    collect_documents(&folder, &mut scoped);
    let mut plan = Vec::new();
    for (id, row) in &expected {
        let document = scoped.get(id).ok_or("Buch liegt außerhalb des gewählten Cloud-Ordners")?;
        let revision = document.hash().ok_or("Cloud-Buch hat keine aktuelle Revision")?.to_string();
        let format = document.kind().extension();
        let body_kind = if format == "epub" { BodyKind::Epub } else { BodyKind::Pdf };
        let body_hash = document.body_file(Some(body_kind)).map(|file| file.hash())
            .ok_or("Buchinhalt kann nicht revisionssicher geprüft werden")?.to_string();
        if document.unreadable() || revision != row["cloud_revision"].as_str().unwrap_or_default()
            || format != row["format"].as_str().unwrap_or_default()
            || body_hash != row["body_sha256"].as_str().unwrap_or_default()
        {
            return Err(format!("Sicherheitsstopp: Cloud-Buch {} hat sich seit der Vorschau geändert",
                document.name()).into());
        }
        let pages = document.pages().await?;
        let page_count = pages.len();
        if row["last_opened_index"].as_u64().is_some_and(|index| index >= page_count as u64) {
            return Err(format!("Lesestand liegt außerhalb der aktuellen Paginierung: {}", document.name()).into());
        }
        for annotation in row["annotations"].as_array().unwrap() {
            if annotation["page_index"].as_u64().unwrap_or(u64::MAX) >= page_count as u64 {
                return Err(format!("Anmerkung liegt außerhalb der aktuellen Paginierung: {}", document.name()).into());
            }
        }
        plan.push(json!({"cloud_id": id.to_string(), "name": document.name(), "format": format,
            "last_opened_index": row["last_opened_index"],
            "annotations": row["annotations"].as_array().unwrap().len()}));
    }
    let mut report = json!({"schema_version": 1, "folder_id": folder_id.to_string(),
        "mode": if apply {"applied"} else {"dry_run"}, "planned": plan,
        "position_updates": 0, "highlights_added": 0, "unchanged": 0, "errors": []});
    if !apply {
        write_report(report_path, &report)?;
        return Ok(report);
    }

    for (id, row) in &expected {
        if let Some(index) = row["last_opened_index"].as_u64() {
            let document = library.document(*id).ok_or("Buch verschwand nach der Prüfung")?;
            document.set_last_opened_index(u32::try_from(index)?).await?;
        }
    }
    if library.unsent() != 0 {
        let synced = library.sync(&SyncOptions::default()).await?;
        if !synced.report().lost_edits().is_empty() || !synced.report().conflicts().is_empty()
            || library.unsent() != 0
        {
            report["errors"].as_array_mut().unwrap().push(json!("Lesestandänderungen nicht konfliktfrei bestätigt"));
            write_report(report_path, &report)?;
            return Ok(report);
        }
        report["position_updates"] = json!(expected.values().filter(|row| row["last_opened_index"].is_u64()).count());
    }

    for (id, row) in &expected {
        let annotations = row["annotations"].as_array().unwrap();
        if annotations.is_empty() { continue; }
        let mut added = 0u64;
        let mut unchanged = 0u64;
        let outcome: Result<(), Box<dyn Error>> = async {
            let refreshed = library.sync(&SyncOptions::default()).await?;
            if !refreshed.report().lost_edits().is_empty()
                || !refreshed.report().conflicts().is_empty() || library.unsent() != 0
            {
                return Err("Cloud-Änderungen vor dem Anmerkungsschreiben nicht konfliktfrei aktualisiert".into());
            }
            let folder = library.folder(folder_id).ok_or("Zielordner fehlt vor dem Anmerkungsschreiben")?;
            let mut current_scope = BTreeMap::new();
            collect_documents(&folder, &mut current_scope);
            let document = current_scope.get(id).ok_or("Buch wurde aus dem Zielordner verschoben")?;
            let format = document.kind().extension();
            let body_kind = if format == "epub" { BodyKind::Epub } else { BodyKind::Pdf };
            let body_hash = document.body_file(Some(body_kind)).map(|file| file.hash())
                .ok_or("Buchinhalt fehlt vor dem Anmerkungsschreiben")?.to_string();
            if format != row["format"].as_str().unwrap_or_default()
                || body_hash != row["body_sha256"].as_str().unwrap_or_default()
            {
                return Err("Buchformat oder Inhalt änderte sich vor dem Anmerkungsschreiben".into());
            }
            let pages = document.pages().await?.collect::<Vec<_>>();
            let client = library.client();
            let hash = document.hash().ok_or("Buchrevision fehlt nach Lesestandübertragung")?;
            let mut item = client.check_kind(ItemRef::new(*id, hash)).await?;
            let mut additions: HashMap<u32, Vec<HighlightFragment>> = HashMap::new();
            for annotation in annotations {
                additions.entry(u32::try_from(annotation["page_index"].as_u64().unwrap())?)
                    .or_default().push(fragment(annotation)?);
            }
            for (page_index, fragments) in additions {
                let page = pages.get(page_index as usize).ok_or("Anmerkungsseite fehlt nach Neuladen")?;
                let page_id = page.id().ok_or("Anmerkungsseite hat keine stabile Seiten-ID")?;
                let mut highlights = client.highlights(item, page_id).await?;
                for value in fragments {
                    if highlights.highlights().iter().flatten().any(|existing| *existing == value) {
                        unchanged += 1;
                    } else {
                        highlights.add_highlight(vec![value]);
                        added += 1;
                    }
                }
                if highlights.has_edits() {
                    item = highlights.push(OnConflict::Merge).await?;
                }
            }
            Ok(())
        }.await;
        report["unchanged"] = json!(report["unchanged"].as_u64().unwrap_or(0) + unchanged);
        report["highlights_added"] = json!(report["highlights_added"].as_u64().unwrap_or(0) + added);
        if let Err(error) = outcome {
            report["errors"].as_array_mut().unwrap().push(json!({
                "cloud_id": id.to_string(), "error": error.to_string(),
                "highlights_added_before_error": added,
            }));
        }
    }
    write_report(report_path, &report)?;
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rmapi::platform::native::{NativeBody, NativeError, NativePlatform, NativeSocket, NativeState, NativeStore};
    use rmapi::platform::{Body, BodyFailure, BodyHashes, Downloaded, Handshake, HashedResponse,
        Received, Request, Response};
    use rmapi::testing::{client_options, CloudOptions, FakeCloud};
    use rmapi::{DeviceToken, Parent};
    use std::time::Duration;

    struct TestPlatform {
        cloud: FakeCloud,
        local: NativePlatform,
    }

    impl rmapi::platform::Platform for TestPlatform {
        type Error = NativeError;
        type Body = NativeBody;
        type Socket = NativeSocket;
        type Store = NativeStore;
        type State = NativeState;

        async fn send_many(&self, requests: &[Request]) -> Vec<Result<HashedResponse, NativeError>> {
            requests.iter().map(|request| {
                Ok(HashedResponse::of(self.cloud.answer(request).unwrap()))
            }).collect()
        }
        async fn upload(&self, request: &Request, body: Body<'_, NativeBody>)
            -> Result<Response, BodyFailure<NativeError>> {
            self.local.upload(request, body).await
        }
        async fn download(&self, _: &Request, _: &Received) -> Result<Downloaded, NativeError> {
            panic!("fake account reads bodies through send_many")
        }
        async fn hash(&self, body: Body<'_, NativeBody>)
            -> Result<BodyHashes, BodyFailure<NativeError>> {
            self.local.hash(body).await
        }
        async fn keep(&self, body: &NativeBody) -> Result<BodyHashes, NativeError> {
            self.local.keep(body).await
        }
        async fn connect(&self, _: &Request) -> Result<Handshake<NativeSocket>, NativeError> {
            panic!("reading-state test does not use a notification socket")
        }
        fn store(&self) -> &NativeStore { self.local.store() }
        fn state(&self) -> &NativeState { self.local.state() }
        async fn sleep(&self, duration: Duration) { self.local.sleep(duration).await; }
    }

    #[test]
    fn rebuilds_only_valid_text_highlights_without_geometry() {
        let value = json!({"kind": "text_highlight", "text": "passage", "color": "Yellow",
            "start": 12, "length": 7, "page_index": 3,
            "rectangles": [{"x": 1.0, "y": 2.0, "width": 3.0, "height": 4.0}]});
        let fragment = fragment(&value).unwrap();
        assert_eq!(fragment.text, "passage");
        assert_eq!(fragment.start, 12);
        assert_eq!(fragment.length, 7);
        assert_eq!(fragment.rects.len(), 1);
    }

    #[test]
    fn rejects_unanchored_or_unknown_color_highlights() {
        let rects = json!([{"x": 1.0, "y": 2.0, "width": 3.0, "height": 4.0}]);
        let no_start = json!({"text": "passage", "color": "Yellow", "length": 7,
            "rectangles": rects});
        assert!(fragment(&no_start).is_err());
        let unknown = json!({"text": "passage", "color": "Invisible", "start": 1, "length": 2,
            "rectangles": rects});
        assert!(fragment(&unknown).is_err());
        let empty = json!({"text": "", "color": "Yellow", "start": 1, "length": 0,
            "rectangles": rects});
        let no_rects = json!({"text": "passage", "color": "Yellow", "start": 1, "length": 2,
            "rectangles": []});
        assert!(fragment(&empty).is_err());
        assert!(fragment(&no_rects).is_err());
    }

    #[tokio::test]
    async fn dry_run_is_read_only_and_apply_adds_page_and_highlight_without_replacing_body() {
        let cloud = FakeCloud::new(&CloudOptions::default());
        let folder = cloud.new_item_id();
        let book = cloud.new_item_id();
        cloud.seeding()
            .folder(&folder.to_string(), "Calibre-Sync-Test", Parent::Root)
            .epub(&book.to_string(), "Fixture", Parent::Folder(folder), b"fixture epub bytes")
            .put().unwrap();
        let token = DeviceToken::parse(cloud.device_token().to_owned()).unwrap();
        let client = || Client::new(TestPlatform {
            cloud: cloud.clone(), local: NativePlatform::default(),
        }, &token, &client_options());

        let library = Library::load(client(), &LibraryOptions { fetch_pages: false }).await.unwrap();
        let sync = library.sync(&SyncOptions::default()).await.unwrap();
        assert!(sync.report().conflicts().is_empty());
        let page_id = cloud.new_page_id();
        let document = library.document(book).unwrap();
        document.set_pages(&[page_id]).await.unwrap();
        let synced = library.sync(&SyncOptions::default()).await.unwrap();
        assert!(synced.report().conflicts().is_empty());
        let document = library.document(book).unwrap();
        let body_hash = document.body_file(Some(BodyKind::Epub)).unwrap().hash().to_string();
        let revision = document.hash().unwrap().to_string();
        let manifest_dir = std::env::temp_dir().join(format!("reading-state-{}", ItemId::mint()));
        std::fs::create_dir(&manifest_dir).unwrap();
        let manifest = manifest_dir.join("manifest.json");
        std::fs::write(&manifest, json!({"schema_version": 1, "folder_id": folder.to_string(),
            "documents": [{"cloud_id": book.to_string(), "cloud_revision": revision,
                "format": "epub", "body_sha256": body_hash, "last_opened_index": 0,
                "annotations": [{"kind": "text_highlight", "page_index": 0,
                    "text": "fixture", "color": "Yellow", "start": 0, "length": 7,
                    "rectangles": [{"x": 1.0, "y": 2.0, "width": 3.0, "height": 4.0}]}]}]
        }).to_string()).unwrap();

        let generation = cloud.generation();
        let dry_report_path = manifest_dir.join("dry.json");
        let dry = run(client(), folder, &manifest, &dry_report_path, false).await.unwrap();
        assert_eq!(dry["mode"], "dry_run");
        assert_eq!(cloud.generation(), generation, "dry-run wrote to the fake Cloud");

        let apply_report_path = manifest_dir.join("applied.json");
        let applied = run(client(), folder, &manifest, &apply_report_path, true).await.unwrap();
        assert_eq!(applied["position_updates"], 1);
        assert_eq!(applied["highlights_added"], 1);
        assert!(cloud.generation() > generation);
        let verified = Library::load(client(), &LibraryOptions { fetch_pages: false }).await.unwrap();
        let synced = verified.sync(&SyncOptions::default()).await.unwrap();
        assert!(synced.report().conflicts().is_empty());
        let saved = verified.document(book).unwrap();
        assert_eq!(saved.last_opened_index(), Some(0));
        assert_eq!(saved.body_file(Some(BodyKind::Epub)).unwrap().hash().to_string(), body_hash);
        let page = saved.pages().await.unwrap().next().unwrap();
        let highlights = page.highlights().await.unwrap();
        assert_eq!(highlights.len(), 1);
        assert_eq!(highlights[0].text, "fixture");
        assert_eq!(highlights[0].start, Some(0));
        assert_eq!(highlights[0].length, Some(7));
        assert_eq!(highlights[0].rectangles[0].x, 1.0);
        let current_revision = saved.hash().unwrap().to_string();
        let repeat_manifest = manifest_dir.join("repeat.json");
        let repeat_plan = json!({"schema_version": 1, "folder_id": folder.to_string(),
            "documents": [{"cloud_id": book.to_string(), "cloud_revision": current_revision,
                "format": "epub", "body_sha256": body_hash, "last_opened_index": 0,
                "annotations": [{"kind": "text_highlight", "page_index": 0,
                    "text": "fixture", "color": "Yellow", "start": 0, "length": 7,
                    "rectangles": [{"x": 1.0, "y": 2.0, "width": 3.0, "height": 4.0}]}]}]
        });
        std::fs::write(&repeat_manifest, repeat_plan.to_string()).unwrap();
        let repeat = run(client(), folder, &repeat_manifest, &manifest_dir.join("repeat-out.json"), true)
            .await.unwrap();
        assert_eq!(repeat["highlights_added"], 0);
        assert_eq!(repeat["unchanged"], 1);
        let repeat_check = Library::load(client(), &LibraryOptions { fetch_pages: false }).await.unwrap();
        repeat_check.sync(&SyncOptions::default()).await.unwrap();
        let repeated = repeat_check.document(book).unwrap().pages().await.unwrap().next().unwrap();
        assert_eq!(repeated.highlights().await.unwrap().len(), 1);
        let _ = std::fs::remove_dir_all(manifest_dir);
    }
}
