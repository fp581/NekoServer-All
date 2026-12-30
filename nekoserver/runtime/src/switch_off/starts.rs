//! Starting containers again: what an app needs before the app itself, and every one tried,
//! whatever happened to the others.
use super::{close, Machine};
use serde_json::{json, Value};
use std::cmp::Reverse;

/// How often a container that does not start is tried, and the seconds between two rounds.
const ROUNDS: usize = 3;
const ROUND_SECS: u64 = 20;

/// Starts `rows` (the note's containers, stopped at `since`) and returns those that did not
/// start. `tell` gets the ones still to start, after each round.
pub(super) fn containers(
    machine: &dyn Machine,
    rows: &[Value],
    since: f64,
    tell: &mut dyn FnMut(&[Value]),
) -> Vec<Value> {
    let mut left = rows.to_vec();
    // The last that closed is the first that starts.
    left.sort_by_key(|row| Reverse(close::layer_of(row)));
    for round in 0..ROUNDS {
        if left.is_empty() {
            break;
        }
        if round > 0 {
            machine.wait(ROUND_SECS);
        }
        left.retain(|row| !started(machine, row, since));
        tell(&left);
    }
    for row in &mut left {
        // Tried again later, by a button or a start, it is one this stopped.
        row["stopping"] = json!(true);
    }
    left
}
fn started(machine: &dyn Machine, row: &Value, since: f64) -> bool {
    match machine.start(row, since) {
        Ok(()) => true,
        Err(e) => {
            println!("Switch off: {}: {e}", close::app_of(row));
            false
        }
    }
}
