//! Download the original body of one revision from a configured Cloud folder.
use crate::inventory::scoped_book;
use rmapi::platform::Platform;
use rmapi::{Client, ItemId};
use std::error::Error;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use serde_json::{json, Value};

pub async fn run<P: Platform>(
    client: &Client<P>,
    folder: ItemId,
    document: ItemId,
    revision: &str,
    output: &Path,
) -> Result<(), Box<dyn Error>> {
    if output.symlink_metadata().is_ok() {
        return Err("Ausgabedatei existiert bereits".into());
    }
    let listing = client.list_items_with_content().await.map_err(|error| {
        if error.is_unauthorized() {
            "Die Cloud hat den Device-Token abgelehnt"
        } else {
            "Cloud-Inventar konnte nicht abgerufen werden"
        }
    })?;
    let (book, kind) = scoped_book(listing.items(), folder, document, revision)?;
    if !output
        .extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| ext.eq_ignore_ascii_case(kind.extension()))
    {
        return Err(format!("Ausgabedatei benötigt die Endung .{}", kind.extension()).into());
    }
    // Read the original format explicitly. EPUB documents can also have a
    // rendered PDF in the account, which is a different file.
    let (_, bytes) = client.body(book, Some(kind)).await.map_err(|_| {
        "Originaldatei der angeforderten Cloud-Revision konnte nicht gelesen werden"
    })?;
    publish(output, &bytes)?;
    println!("{} ({} Bytes)", output.display(), bytes.len());
    Ok(())
}

/// Fetch a set of scoped documents using one shared Cloud inventory snapshot.
/// Per-document revisions intentionally come from that snapshot; a concurrent
/// Cloud edit is picked up by the next reconciliation run.
pub async fn run_batch<P: Platform>(
    client: &Client<P>, folder: ItemId, manifest: &Path, report: &Path,
) -> Result<(), Box<dyn Error>> {
    if report.symlink_metadata().is_ok() { return Err("Berichtsdatei existiert bereits".into()); }
    let input: Value = serde_json::from_slice(&fs::read(manifest)?)?;
    if input["folder_id"].as_str() != Some(&folder.to_string()) {
        return Err("Abrufmanifest gehört zu einem anderen Cloud-Ordner".into());
    }
    let docs = input["documents"].as_array().ok_or("Manifest enthält keine Dokumentliste")?;
    let listing = client.list_items_with_content().await.map_err(|error| {
        if error.is_unauthorized() { "Die Cloud hat den Device-Token abgelehnt" }
        else { "Cloud-Inventar konnte nicht abgerufen werden" }
    })?;
    let mut results = Vec::with_capacity(docs.len());
    for (index, doc) in docs.iter().enumerate() {
        let id = ItemId::parse(doc["cloud_id"].as_str().ok_or("Cloud-ID fehlt")?)?;
        let revision = doc["cloud_revision"].as_str().ok_or("Cloud-Revision fehlt")?;
        let name = doc["name"].as_str().unwrap_or("(ohne Titel)");
        let output = Path::new(doc["output"].as_str().ok_or("Ausgabepfad fehlt")?);
        if output.symlink_metadata().is_ok() { return Err("Ausgabedatei existiert bereits".into()); }
        let (book, kind) = match scoped_book(listing.items(), folder, id, revision) {
            Ok(book) => book,
            Err(error) if error == "Cloud-Revision hat sich geändert. Inventar aktualisieren." => {
                results.push(json!({"cloud_id": id.to_string(), "name": name,
                    "output": output, "attempts": 0, "status": "skipped", "error": error}));
                println!("FETCH-DONE {}/{} SKIPPED", index + 1, docs.len());
                continue;
            }
            Err(error) => return Err(error.into()),
        };
        if !output.extension().and_then(|ext| ext.to_str())
            .is_some_and(|ext| ext.eq_ignore_ascii_case(kind.extension())) {
            return Err(format!("Ausgabedatei benötigt die Endung .{}", kind.extension()).into());
        }
        let mut failure = None;
        let mut succeeded = false;
        for attempt in 1..=5 {
            println!("FETCH {}/{} {} VERSUCH {}", index + 1, docs.len(), name, attempt);
            io::stdout().flush()?;
            match client.body(book, Some(kind)).await {
                Ok((_, bytes)) => match publish(output, &bytes) {
                    Ok(()) => { succeeded = true; break; }
                    Err(error) => return Err(error.into()),
                },
                Err(_) => {
                    failure = Some("Cloud-Datei konnte nach fünf Versuchen nicht gelesen werden".to_owned());
                    if attempt < 5 { tokio::time::sleep(std::time::Duration::from_secs(1 << (attempt - 1))).await; }
                }
            }
        }
        results.push(json!({"cloud_id": id.to_string(), "name": name,
            "output": output, "attempts": if succeeded { json!(null) } else { json!(5) },
            "status": if succeeded { "downloaded" } else { "skipped" }, "error": failure}));
        println!("FETCH-DONE {}/{} {}", index + 1, docs.len(), if succeeded { "OK" } else { "SKIPPED" });
        io::stdout().flush()?;
    }
    let result = json!({"schema_version": 1, "folder_id": folder.to_string(), "documents": results});
    let mut file = OpenOptions::new().write(true).create_new(true).mode(0o600).open(report)?;
    serde_json::to_writer(&mut file, &result)?;
    file.write_all(b"\n")?;
    file.sync_all()?;
    Ok(())
}

fn publish(output: &Path, bytes: &[u8]) -> io::Result<()> {
    let temporary = output.with_file_name(format!(".remarkable-download-{}", ItemId::mint()));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&temporary)?;
    let result = file.write_all(bytes).and_then(|()| file.sync_all());
    drop(file);
    let result = result.and_then(|()| fs::hard_link(&temporary, output));
    let cleanup = fs::remove_file(temporary);
    result.and(cleanup)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rmapi::platform::native::{
        NativeBody, NativeError, NativePlatform, NativeSocket, NativeState, NativeStore,
    };
    use rmapi::platform::{
        Body, BodyFailure, BodyHashes, Downloaded, Handshake, HashedResponse, Received, Request,
        Response,
    };
    use rmapi::testing::{client_options, CloudOptions, FakeCloud};
    use rmapi::{DeviceToken, Parent};
    use std::os::unix::fs::PermissionsExt;
    use std::time::Duration;

    struct TestPlatform {
        cloud: FakeCloud,
        local: NativePlatform,
    }

    impl Platform for TestPlatform {
        type Error = NativeError;
        type Body = NativeBody;
        type Socket = NativeSocket;
        type Store = NativeStore;
        type State = NativeState;

        async fn send_many(
            &self,
            requests: &[Request],
        ) -> Vec<Result<HashedResponse, NativeError>> {
            requests
                .iter()
                .map(|request| Ok(HashedResponse::of(self.cloud.answer(request).unwrap())))
                .collect()
        }

        async fn upload(
            &self,
            request: &Request,
            body: Body<'_, NativeBody>,
        ) -> Result<Response, BodyFailure<NativeError>> {
            self.local.upload(request, body).await
        }

        async fn download(&self, _: &Request, _: &Received) -> Result<Downloaded, NativeError> {
            panic!("body reads use send_many")
        }

        async fn hash(
            &self,
            body: Body<'_, NativeBody>,
        ) -> Result<BodyHashes, BodyFailure<NativeError>> {
            self.local.hash(body).await
        }

        async fn keep(&self, body: &NativeBody) -> Result<BodyHashes, NativeError> {
            self.local.keep(body).await
        }

        async fn connect(&self, _: &Request) -> Result<Handshake<NativeSocket>, NativeError> {
            panic!("download does not open a websocket")
        }

        fn store(&self) -> &NativeStore {
            self.local.store()
        }
        fn state(&self) -> &NativeState {
            self.local.state()
        }
        async fn sleep(&self, duration: Duration) {
            self.local.sleep(duration).await;
        }
    }

    #[tokio::test]
    async fn downloads_only_the_selected_book_revision_in_scope() {
        let cloud = FakeCloud::new(&CloudOptions::default());
        let folder = cloud.new_item_id();
        let other_folder = cloud.new_item_id();
        let book = cloud.new_item_id();
        let pdf = cloud.new_item_id();
        cloud
            .seeding()
            .folder(&folder.to_string(), "Calibre-Sync-Test", Parent::Root)
            .folder(&other_folder.to_string(), "Other", Parent::Root)
            .epub(
                &book.to_string(),
                "Calibre-Pilot EPUB",
                Parent::Folder(folder),
                b"epub payload",
            )
            .pdf(
                &pdf.to_string(),
                "Paper",
                Parent::Folder(folder),
                b"%PDF-1.7",
            )
            .put()
            .unwrap();
        let generation = cloud.generation();
        let token = DeviceToken::parse(cloud.device_token().to_owned()).unwrap();
        let client = Client::new(
            TestPlatform {
                cloud: cloud.clone(),
                local: NativePlatform::default(),
            },
            &token,
            &client_options(),
        );
        let listing = client.list_items_with_content().await.unwrap();
        let metadata = client.list_items().await.unwrap();
        let selected = crate::pilot::test_folder(metadata.items(), Some(folder))
            .unwrap()
            .unwrap();
        assert_eq!(selected.id(), folder);
        assert!(crate::pilot::test_folder(metadata.items(), Some(other_folder)).is_err());
        let revision = |id| {
            listing
                .items()
                .iter()
                .find(|row| row.item().id() == id)
                .unwrap()
                .item()
                .hash()
                .to_string()
        };
        let dir = std::env::temp_dir().join(format!("remarkable-test-{}", ItemId::mint()));
        fs::create_dir(&dir).unwrap();
        let output = dir.join("book.epub");
        assert!(run(&client, other_folder, book, &revision(book), &output)
            .await
            .is_err());
        assert!(run(&client, folder, book, &"0".repeat(64), &output)
            .await
            .is_err());
        assert!(run(&client, folder, pdf, &revision(pdf), &output)
            .await
            .is_err());
        assert!(!output.exists());
        run(&client, folder, book, &revision(book), &output)
            .await
            .unwrap();
        assert_eq!(fs::read(output).unwrap(), b"epub payload");
        let output = dir.join("book.pdf");
        run(&client, folder, pdf, &revision(pdf), &output)
            .await
            .unwrap();
        assert_eq!(fs::read(output).unwrap(), b"%PDF-1.7");
        assert_eq!(cloud.generation(), generation);

        let rmapi::ListedItemWithContent::Document { item, content, .. } = listing
            .items()
            .iter()
            .find(|row| row.item().id() == book)
            .unwrap()
        else {
            panic!("missing EPUB fixture");
        };
        let mut content = content.clone();
        content.add_tag("Quelle:Calibre");
        let seeded = client.put_content(*item, &mut content).await.unwrap();
        let seeded_revision = seeded.hash().to_string();
        let body_hash = client
            .raw()
            .item_index(*item)
            .await
            .unwrap()
            .role(rmapi::files::FileRole::Body(rmapi::BodyKind::Epub))
            .unwrap()
            .hash
            .to_string();
        let tags = vec!["Calibre-Hin".to_owned()];
        let before_edit = cloud.generation();
        assert!(
            crate::pilot::add_tags(&client, other_folder, book, &seeded_revision, &tags, true)
                .await
                .is_err()
        );
        assert!(
            crate::pilot::add_tags(&client, folder, book, &revision(book), &tags, true)
                .await
                .is_err()
        );
        crate::pilot::add_tags(&client, folder, book, &seeded_revision, &tags, false)
            .await
            .unwrap();
        assert_eq!(cloud.generation(), before_edit);
        crate::pilot::add_tags(&client, folder, book, &seeded_revision, &tags, true)
            .await
            .unwrap();
        assert_eq!(cloud.generation(), before_edit + 1);
        let after = client.list_items_with_content().await.unwrap();
        let row = after
            .items()
            .iter()
            .find(|row| row.item().id() == book)
            .unwrap();
        let new_revision = row.item().hash().to_string();
        crate::pilot::add_tags(&client, folder, book, &new_revision, &tags, true)
            .await
            .unwrap();
        assert_eq!(cloud.generation(), before_edit + 1);
        let plan_path = dir.join("tag-plan.json");
        let batch = |scope: ItemId, revision: &str| {
            serde_json::json!({
                "schema_version": 1, "folder_id": scope.to_string(),
                "documents": [{"cloud_id": book.to_string(), "cloud_revision": revision,
                               "format": "epub", "sha256": body_hash,
                               "before": ["Quelle:Calibre", "Calibre-Hin"], "add": ["Batch"]}]
            })
        };
        fs::write(&plan_path, batch(other_folder, &new_revision).to_string()).unwrap();
        assert!(crate::tag_batch::run(&client, &plan_path).await.is_err());
        assert_eq!(cloud.generation(), before_edit + 1);
        fs::write(&plan_path, batch(folder, &new_revision).to_string()).unwrap();
        let unchanged_root = cloud.root_hash();
        cloud.steal_races(1);
        assert!(crate::tag_batch::run(&client, &plan_path).await.is_err());
        assert_eq!(cloud.root_hash(), unchanged_root);
        let after_conflict = cloud.generation();
        let receipt = crate::tag_batch::run(&client, &plan_path).await.unwrap();
        assert_eq!(
            receipt["documents"][0]["tags"],
            serde_json::json!(["Batch", "Calibre-Hin", "Quelle:Calibre"])
        );
        assert_eq!(cloud.generation(), after_conflict + 1);
        assert!(crate::tag_batch::run(&client, &plan_path).await.is_err());
        assert_eq!(cloud.generation(), after_conflict + 1);
        fs::remove_dir_all(dir).unwrap();
    }

    #[tokio::test]
    async fn batch_download_reuses_one_snapshot_for_multiple_files() {
        let cloud = FakeCloud::new(&CloudOptions::default());
        let folder = cloud.new_item_id();
        let epub = cloud.new_item_id();
        let pdf = cloud.new_item_id();
        cloud.seeding()
            .folder(&folder.to_string(), "Batch", Parent::Root)
            .epub(&epub.to_string(), "One", Parent::Folder(folder), b"one")
            .pdf(&pdf.to_string(), "Two", Parent::Folder(folder), b"two")
            .put().unwrap();
        let token = DeviceToken::parse(cloud.device_token().to_owned()).unwrap();
        let client = Client::new(TestPlatform { cloud: cloud.clone(), local: NativePlatform::default() },
                                 &token, &client_options());
        let listing = client.list_items_with_content().await.unwrap();
        let revision = |id| listing.items().iter().find(|row| row.item().id() == id)
            .unwrap().item().hash().to_string();
        let dir = std::env::temp_dir().join(format!("remarkable-batch-{}", ItemId::mint()));
        fs::create_dir(&dir).unwrap();
        let manifest = dir.join("manifest.json");
        let report = dir.join("report.json");
        let epub_path = dir.join("one.epub");
        let pdf_path = dir.join("two.pdf");
        let input = json!({"folder_id": folder.to_string(), "documents": [
            {"cloud_id": epub.to_string(), "cloud_revision": revision(epub), "name": "One", "output": epub_path},
            {"cloud_id": pdf.to_string(), "cloud_revision": revision(pdf), "name": "Two", "output": pdf_path}
        ]});
        fs::write(&manifest, input.to_string()).unwrap();
        run_batch(&client, folder, &manifest, &report).await.unwrap();
        assert_eq!(fs::read(epub_path).unwrap(), b"one");
        assert_eq!(fs::read(pdf_path).unwrap(), b"two");
        let receipt: Value = serde_json::from_slice(&fs::read(report).unwrap()).unwrap();
        assert_eq!(receipt["documents"].as_array().unwrap().len(), 2);
        assert!(receipt["documents"].as_array().unwrap().iter()
            .all(|row| row["status"] == "downloaded"));
        fs::remove_dir_all(dir).unwrap();
    }

    #[tokio::test]
    async fn selected_upload_rejects_long_tags_before_cloud_writes() {
        let cloud = FakeCloud::new(&CloudOptions::default());
        let folder = cloud.new_item_id();
        cloud.seeding().folder(&folder.to_string(), "Selected", Parent::Root).put().unwrap();
        let token = DeviceToken::parse(cloud.device_token().to_owned()).unwrap();
        let client = Client::new(
            TestPlatform { cloud: cloud.clone(), local: NativePlatform::default() },
            &token, &client_options(),
        );
        let dir = std::env::temp_dir().join(format!("remarkable-upload-{}", ItemId::mint()));
        fs::create_dir(&dir).unwrap();
        let input = dir.join("selected.epub");
        fs::write(&input, b"selected epub bytes").unwrap();
        let metadata = r#"{"title":"Selected title","authors":["Writer"],"tags":["This tag is far too long"]}"#;
        let generation = cloud.generation();
        assert!(crate::selected_upload::run(&client, folder, &input, "Selected title", metadata).await.is_err());
        assert_eq!(cloud.generation(), generation, "invalid tags must stop before any Cloud write");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn publishes_exact_bytes_without_overwriting() -> io::Result<()> {
        let directory = std::env::temp_dir().join(format!("remarkable-test-{}", ItemId::mint()));
        fs::create_dir(&directory)?;
        let output = directory.join("book.epub");
        let result = (|| {
            publish(&output, b"source bytes")?;
            assert_eq!(fs::read(&output)?, b"source bytes");
            assert_eq!(output.metadata()?.permissions().mode() & 0o777, 0o600);
            assert_eq!(
                publish(&output, b"different").unwrap_err().kind(),
                io::ErrorKind::AlreadyExists
            );
            assert_eq!(fs::read(&output)?, b"source bytes");
            assert_eq!(fs::read_dir(&directory)?.count(), 1);
            Ok(())
        })();
        fs::remove_dir_all(directory)?;
        result
    }
}
