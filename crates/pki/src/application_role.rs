//! The application role of a managed cell (K-24ca). The statements live in the API crate, because the
//! API machine runs them too (K-24cc). This re-exports them and turns their errors into this
//! crate's, so `ledger-pki managed-role` and its tests are as they were.

pub use ledger_api::application_role::*;

use crate::error::PkiError;

impl From<RoleError> for PkiError {
    fn from(e: RoleError) -> Self {
        match e {
            RoleError::Name(why) => PkiError::Manifest(why),
            RoleError::Step(doing) => PkiError::Command {
                code: 1,
                doing,
                tool: "the database",
                cause: "the statement was refused",
            },
            RoleError::NotAlterable => PkiError::Command {
                code: 1,
                doing: "checking the administrator may alter the role",
                tool: "the database",
                cause: "the role already exists and the administrator did not make it; a person deletes the role in the project's Roles page and runs the step again",
            },
        }
    }
}
