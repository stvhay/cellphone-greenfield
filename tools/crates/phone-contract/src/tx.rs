//! Generic Copy-on-Write (CoW) snapshot transaction engine matching `sculta-tx`.

use std::fmt;

use serde::{Deserialize, Serialize};

/// Copy-on-write state operations exposed via the `tx` MCP tool.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TxAction {
    Checkpoint,
    Rollback,
    Undo,
    Reset,
}

impl TxAction {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Checkpoint => "checkpoint",
            Self::Rollback => "rollback",
            Self::Undo => "undo",
            Self::Reset => "reset",
        }
    }
}

/// Errors returned by transaction stack operations.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum TxError {
    UnknownCheckpoint(String),
    NothingToUndo,
    NothingToRollback,
}

impl fmt::Display for TxError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::UnknownCheckpoint(tag) => write!(f, "unknown checkpoint tag: `{tag}`"),
            Self::NothingToUndo => f.write_str("nothing to undo"),
            Self::NothingToRollback => f.write_str("no checkpoint available to roll back to"),
        }
    }
}

impl std::error::Error for TxError {}

/// Status snapshot returned after executing a `tx` command.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct TxStatus {
    pub action: TxAction,
    pub revision: u64,
    pub checkpoints: usize,
    pub undo_depth: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub tag: Option<String>,
}

#[derive(Debug, Clone)]
struct Checkpoint<S> {
    tag: Option<String>,
    state: S,
}

/// Generic copy-on-write state stack supporting atomic strict rollback.
#[derive(Debug, Clone)]
pub struct TxStack<S: Clone> {
    initial: S,
    current: S,
    undo_stack: Vec<S>,
    checkpoints: Vec<Checkpoint<S>>,
    revision: u64,
}

impl<S: Clone> TxStack<S> {
    #[must_use]
    pub fn new(initial: S) -> Self {
        Self {
            current: initial.clone(),
            initial,
            undo_stack: Vec::new(),
            checkpoints: Vec::new(),
            revision: 0,
        }
    }

    #[must_use]
    pub const fn state(&self) -> &S {
        &self.current
    }

    #[must_use]
    pub const fn revision(&self) -> u64 {
        self.revision
    }

    #[must_use]
    pub fn undo_depth(&self) -> usize {
        self.undo_stack.len()
    }

    #[must_use]
    pub fn checkpoint_count(&self) -> usize {
        self.checkpoints.len()
    }

    /// Runs a fallible mutation `f`. When `strict == true`, any `Err` restores
    /// the pre-call state without advancing `revision` or pushing undo history.
    pub fn apply<T, E>(
        &mut self,
        strict: bool,
        f: impl FnOnce(&mut S) -> Result<T, E>,
    ) -> Result<T, E> {
        let pre_call = self.current.clone();
        match f(&mut self.current) {
            Ok(value) => {
                self.undo_stack.push(pre_call);
                self.revision += 1;
                Ok(value)
            }
            Err(err) => {
                if strict {
                    self.current = pre_call;
                } else {
                    self.undo_stack.push(pre_call);
                    self.revision += 1;
                }
                Err(err)
            }
        }
    }

    pub fn checkpoint(&mut self, tag: Option<String>) -> usize {
        self.checkpoints.push(Checkpoint {
            tag,
            state: self.current.clone(),
        });
        self.checkpoints.len()
    }

    pub fn rollback(&mut self, tag: Option<&str>) -> Result<(), TxError> {
        let idx = match tag {
            Some(target) => self
                .checkpoints
                .iter()
                .rposition(|cp| cp.tag.as_deref() == Some(target))
                .ok_or_else(|| TxError::UnknownCheckpoint(target.to_string()))?,
            None => self
                .checkpoints
                .len()
                .checked_sub(1)
                .ok_or(TxError::NothingToRollback)?,
        };
        let restored = self.checkpoints[idx].state.clone();
        let prev = std::mem::replace(&mut self.current, restored);
        self.undo_stack.push(prev);
        self.checkpoints.truncate(idx + 1);
        self.revision += 1;
        Ok(())
    }

    pub fn undo(&mut self) -> Result<(), TxError> {
        let prev = self.undo_stack.pop().ok_or(TxError::NothingToUndo)?;
        self.current = prev;
        self.revision += 1;
        Ok(())
    }

    pub fn reset(&mut self) {
        self.current = self.initial.clone();
        self.undo_stack.clear();
        self.checkpoints.clear();
        self.revision += 1;
    }

    pub fn execute(&mut self, action: TxAction, tag: Option<String>) -> Result<TxStatus, TxError> {
        match action {
            TxAction::Checkpoint => {
                self.checkpoint(tag.clone());
            }
            TxAction::Rollback => {
                self.rollback(tag.as_deref())?;
            }
            TxAction::Undo => {
                self.undo()?;
            }
            TxAction::Reset => {
                self.reset();
            }
        }
        Ok(TxStatus {
            action,
            revision: self.revision,
            checkpoints: self.checkpoints.len(),
            undo_depth: self.undo_stack.len(),
            tag,
        })
    }
}
