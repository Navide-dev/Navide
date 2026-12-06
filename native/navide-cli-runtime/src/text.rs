//! Text helpers that follow a Python standard-library function, shared by the
//! core and by vendor extractions (one implementation each).

/// Bytes decoded as UTF-8 with invalid sequences dropped (Python
/// `errors="ignore"`).
pub fn ignore_invalid(bytes: &[u8]) -> String {
    bytes.utf8_chunks().map(|chunk| chunk.valid()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn invalid_bytes_are_dropped() {
        assert_eq!(ignore_invalid(b"a\xffb"), "ab");
    }
}
