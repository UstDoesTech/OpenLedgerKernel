//! One entry of a cell's API secret. The secret is one JSON object of text entries, one for each
//! file the service reads (see `crates/pki/src/store.rs`). The agent changes `db.conn` and no other
//! entry, and never prints or logs the value of any.

use std::collections::BTreeMap;

use crate::store::{SecretStore, StoreError};

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum EntryError {
    #[error("the API secret cannot be read: {0}")]
    Read(String),
    #[error("the API secret cannot be written: {0}")]
    Write(String),
    #[error("the API secret is not one JSON object of text entries")]
    Shape,
    #[error("the API secret changed while the agent was writing it, and the entry is not there")]
    Lost,
    #[error("an entry's name is not allowed")]
    Name,
}

type Entries = BTreeMap<String, String>;

/// The cell's API secret, in whatever store holds it.
pub struct ApiSecret<'a> {
    store: &'a dyn SecretStore,
    id: &'a str,
}

fn parse(text: &str) -> Result<Entries, EntryError> {
    serde_json::from_str(text).map_err(|_| EntryError::Shape)
}

fn render(entries: &Entries) -> Result<String, EntryError> {
    serde_json::to_string(entries).map_err(|_| EntryError::Shape)
}

fn read_error(e: StoreError) -> EntryError {
    EntryError::Read(e.to_string())
}

fn write_error(e: StoreError) -> EntryError {
    EntryError::Write(e.to_string())
}

/// Entry names are file names the service reads: letters, digits, dot, hyphen and underscore.
fn name_ok(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 64
        && !name.starts_with('.')
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'))
}

impl<'a> ApiSecret<'a> {
    pub fn new(store: &'a dyn SecretStore, id: &'a str) -> Self {
        ApiSecret { store, id }
    }

    fn read(&self) -> Result<Entries, EntryError> {
        parse(&self.store.get(self.id).map_err(read_error)?)
    }

    /// Proves the agent can read the secret and write a new version of it, by writing back what it
    /// read. Nothing changes but the version. Call it before making anything that the entry will
    /// depend on, so a node that cannot write stops first.
    pub fn check_writable(&self) -> Result<(), EntryError> {
        let before = self.read()?;
        self.store
            .put(self.id, &render(&before)?)
            .map_err(write_error)?;
        if self.read()? != before {
            return Err(EntryError::Lost);
        }
        Ok(())
    }

    /// Sets one entry and keeps every other as it was. It reads the secret again afterwards, and
    /// fails if the entry is not there or another entry has changed. That is how it notices a run
    /// that wrote at the same moment, so the caller can try again.
    pub fn set(&self, name: &str, value: &str) -> Result<(), EntryError> {
        if !name_ok(name) {
            return Err(EntryError::Name);
        }
        let mut entries = self.read()?;
        entries.insert(name.to_string(), value.to_string());
        self.store
            .put(self.id, &render(&entries)?)
            .map_err(write_error)?;
        if self.read()? != entries {
            return Err(EntryError::Lost);
        }
        Ok(())
    }
}
