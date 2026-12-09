//! Videl-Api Rust Core — High-performance API key cryptography.
//! Compiled with PyO3 as a Python extension module.
//! Build: `cargo build --release`
//! Falls back to pure-Python implementation if rustc is unavailable.

use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};
use sha2::{Sha256, Digest};
use rand::RngCore;
use std::collections::HashMap;

const KEY_PREFIX: &str = "videl_";
const TOKEN_PREFIX_VYT: &str = "vyt_";
const TOKEN_PREFIX_VOWN: &str = "vown_";

// ---------------------------------------------------------------------------
// Key generation
// ---------------------------------------------------------------------------

/// Generate a new API key with prefix.
#[pyfunction]
fn make_key() -> String {
    let mut buf = [0u8; 40];
    rand::thread_rng().fill_bytes(&mut buf);
    format!("{}{}", KEY_PREFIX, hex::encode(&buf))
}

/// Generate a bearer token with the given prefix.
#[pyfunction]
fn make_token(prefix: String) -> String {
    let mut buf = [0u8; 32];
    rand::thread_rng().fill_bytes(&mut buf);
    format!("{}{}", prefix, hex::encode(&buf))
}

// ---------------------------------------------------------------------------
// Hashing (SHA-256)
// ---------------------------------------------------------------------------

/// Hash an API key using SHA-256.
#[pyfunction]
fn hash_key(key: String) -> String {
    let mut hasher = Sha256::new();
    hasher.update(key.as_bytes());
    let result = hasher.finalize();
    hex::encode(result)
}

/// Verify a raw key against a stored SHA-256 hash (constant-time compare).
#[pyfunction]
fn verify_key_hash(raw_key: String, stored_hash: String) -> bool {
    let computed = hash_key(raw_key);
    // Constant-time comparison
    if computed.len() != stored_hash.len() {
        return false;
    }
    let mut diff = 0u8;
    for (a, b) in computed.bytes().zip(stored_hash.bytes()) {
        diff |= a ^ b;
    }
    diff == 0
}

// ---------------------------------------------------------------------------
// Key record building
// ---------------------------------------------------------------------------

/// Build a key record dictionary for storage.
#[pyfunction]
fn build_key_record(
    key_id: String,
    raw_key: String,
    owner_id: i64,
    scopes: Vec<String>,
    expires_at: Option<String>,
    rate_limit: Option<i64>,
    label: Option<String>,
) -> PyResult<PyObject> {
    Python::with_gil(|py| {
        let record = PyDict::new(py);
        record.set_item("_id", key_id.as_str())?;
        record.set_item("key_prefix", raw_key.get(..8).unwrap_or(""))?;
        record.set_item("key_hash", hash_key(raw_key.clone()))?;
        record.set_item("owner_id", owner_id)?;
        record.set_item("scopes", scopes)?;
        record.set_item("active", true)?;
        record.set_item("created_at", chrono_now_iso())?;
        record.set_item("expires_at", expires_at)?;
        record.set_item("rate_limit", rate_limit)?;
        record.set_item("last_used_at", py.None())?;
        record.set_item("usage_count", 0i64)?;
        record.set_item("daily_requests", 0i64)?;
        record.set_item("daily_requests_date", chrono_now_date())?;
        record.set_item("monthly_requests", 0i64)?;
        record.set_item("monthly_requests_month", chrono_now_month())?;
        record.set_item("daily_bytes", 0i64)?;
        record.set_item("daily_bytes_date", chrono_now_date())?;
        record.set_item("monthly_bytes", 0i64)?;
        record.set_item("monthly_bytes_month", chrono_now_month())?;
        if let Some(l) = label {
            record.set_item("label", l)?;
        }
        Ok(record.to_object(py))
    })
}

// ---------------------------------------------------------------------------
// Quota / rate limit helpers
// ---------------------------------------------------------------------------

/// Check quota limits for a key record.
#[pyfunction]
fn check_quota(
    record: &PyDict,
    requested_bytes: i64,
    daily_req_limit: Option<i64>,
    monthly_req_limit: Option<i64>,
    daily_byte_limit: Option<i64>,
    monthly_byte_limit: Option<i64>,
) -> PyResult<Option<String>> {
    use std::collections::BTreeMap;
    let now = chrono::Utc::now();
    let today = now.format("%Y-%m-%d").to_string();
    let month = now.format("%Y-%m").to_string();

    let mut daily_requests: i64 = record.get_item("daily_requests")?.unwrap_or(0);
    let mut daily_requests_date: String = record.get_item("daily_requests_date")?.unwrap_or("".to_string());
    let mut daily_bytes: i64 = record.get_item("daily_bytes")?.unwrap_or(0);
    let mut daily_bytes_date: String = record.get_item("daily_bytes_date")?.unwrap_or("".to_string());
    let mut monthly_requests: i64 = record.get_item("monthly_requests")?.unwrap_or(0);
    let mut monthly_requests_month: String = record.get_item("monthly_requests_month")?.unwrap_or("".to_string());
    let mut monthly_bytes: i64 = record.get_item("monthly_bytes")?.unwrap_or(0);
    let mut monthly_bytes_month: String = record.get_item("monthly_bytes_month")?.unwrap_or("".to_string());

    // Reset daily
    if daily_requests_date != today {
        daily_requests = 0;
        daily_requests_date = today.clone();
        daily_bytes = 0;
        daily_bytes_date = today.clone();
    }
    // Reset monthly
    if monthly_requests_month != month {
        monthly_requests = 0;
        monthly_requests_month = month.clone();
        monthly_bytes = 0;
        monthly_bytes_month = month.clone();
    }

    if let Some(lim) = daily_req_limit {
        if daily_requests >= lim {
            return Ok(Some("Daily request quota exceeded".to_string()));
        }
    }
    if let Some(lim) = monthly_req_limit {
        if monthly_requests >= lim {
            return Ok(Some("Monthly request quota exceeded".to_string()));
        }
    }
    if let Some(lim) = daily_byte_limit {
        if daily_bytes + requested_bytes > lim {
            return Ok(Some("Daily byte quota exceeded".to_string()));
        }
    }
    if let Some(lim) = monthly_byte_limit {
        if monthly_bytes + requested_bytes > lim {
            return Ok(Some("Monthly byte quota exceeded".to_string()));
        }
    }

    Ok(None)
}

/// Consume quota from a record (returns updated counts).
#[pyfunction]
fn consume_quota(record: &PyDict, response_bytes: i64) -> PyResult<PyObject> {
    Python::with_gil(|py| {
        use std::collections::BTreeMap;
        let now = chrono::Utc::now();
        let today = now.format("%Y-%m-%d").to_string();
        let month = now.format("%Y-%m").to_string();

        let updated = PyDict::new(py);
        // Copy existing
        for (k, v) in record.iter() {
            updated.set_item(k, v)?;
        }

        let mut daily_requests: i64 = record.get_item("daily_requests")?.unwrap_or(0);
        let mut daily_requests_date: String = record.get_item("daily_requests_date")?.unwrap_or("".to_string());
        let mut daily_bytes: i64 = record.get_item("daily_bytes")?.unwrap_or(0);
        let mut daily_bytes_date: String = record.get_item("daily_bytes_date")?.unwrap_or("".to_string());
        let mut monthly_requests: i64 = record.get_item("monthly_requests")?.unwrap_or(0);
        let mut monthly_requests_month: String = record.get_item("monthly_requests_month")?.unwrap_or("".to_string());
        let mut monthly_bytes: i64 = record.get_item("monthly_bytes")?.unwrap_or(0);
        let mut monthly_bytes_month: String = record.get_item("monthly_bytes_month")?.unwrap_or("".to_string());

        if daily_requests_date != today {
            daily_requests = 0;
            daily_requests_date = today.clone();
            daily_bytes = 0;
            daily_bytes_date = today.clone();
        }
        if monthly_requests_month != month {
            monthly_requests = 0;
            monthly_requests_month = month.clone();
            monthly_bytes = 0;
            monthly_bytes_month = month.clone();
        }

        daily_requests += 1;
        monthly_requests += 1;
        daily_bytes += response_bytes;
        monthly_bytes += response_bytes;

        updated.set_item("daily_requests", daily_requests)?;
        updated.set_item("daily_requests_date", daily_requests_date)?;
        updated.set_item("daily_bytes", daily_bytes)?;
        updated.set_item("daily_bytes_date", daily_bytes_date)?;
        updated.set_item("monthly_requests", monthly_requests)?;
        updated.set_item("monthly_requests_month", monthly_requests_month)?;
        updated.set_item("monthly_bytes", monthly_bytes)?;
        updated.set_item("monthly_bytes_month", monthly_bytes_month)?;

        Ok(updated.to_object(py))
    })
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

fn chrono_now_iso() -> String {
    chrono::Utc::now().to_rfc3339()
}

fn chrono_now_date() -> String {
    chrono::Utc::now().format("%Y-%m-%d").to_string()
}

fn chrono_now_month() -> String {
    chrono::Utc::now().format("%Y-%m").to_string()
}

// ---------------------------------------------------------------------------
// Module registration
// ---------------------------------------------------------------------------

#[pymodule]
fn videl_api_key_core(_py: Python, m: &PyModule) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(make_key, m)?)?;
    m.add_function(wrap_pyfunction!(make_token, m)?)?;
    m.add_function(wrap_pyfunction!(hash_key, m)?)?;
    m.add_function(wrap_pyfunction!(verify_key_hash, m)?)?;
    m.add_function(wrap_pyfunction!(build_key_record, m)?)?;
    m.add_function(wrap_pyfunction!(check_quota, m)?)?;
    m.add_function(wrap_pyfunction!(consume_quota, m)?)?;
    m.add("KEY_PREFIX", KEY_PREFIX)?;
    m.add("TOKEN_PREFIX_VYT", TOKEN_PREFIX_VYT)?;
    m.add("TOKEN_PREFIX_VOWN", TOKEN_PREFIX_VOWN)?;
    Ok(())
}
