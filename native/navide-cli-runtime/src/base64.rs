//! Base64 decoding as main's image store calls Python's decoder:
//! `base64.b64decode(data, validate=True)` on a `str`, which is
//! `binascii.a2b_base64(data.encode("ascii"), strict_mode=True)`.
//! Hand-written, like `sha256`, to keep the dependency list short.
//!
//! What it accepts and rejects is held to Python itself: the cases in
//! `tests/base64_cases.json` are decoded here and, in
//! `backend/tests/test_cli_runtime_json.py`, by Python's decoder.

/// The value of one base64 digit (`None`: not in the standard alphabet).
fn digit(byte: u8) -> Option<u8> {
    match byte {
        b'A'..=b'Z' => Some(byte - b'A'),
        b'a'..=b'z' => Some(byte - b'a' + 26),
        b'0'..=b'9' => Some(byte - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

/// The decoded bytes, or `None` where Python raises: a character that is not
/// ASCII (`ValueError`), or one outside the alphabet, padding first, padding
/// where a quad has not begun, data after the padding, a data character after
/// a `=`, or a length that does not end a quad (`binascii.Error`). The unused
/// bits of the last digit are not checked, as Python does not check them.
pub fn decode(text: &str) -> Option<Vec<u8>> {
    let bytes = text.as_bytes();
    if !text.is_ascii() || bytes.first() == Some(&b'=') {
        return None;
    }
    let mut out = Vec::with_capacity(bytes.len() / 4 * 3 + 3);
    let (mut quad, mut left, mut pads, mut padding) = (0u8, 0u8, 0u8, false);
    for (at, &byte) in bytes.iter().enumerate() {
        if byte == b'=' {
            padding = true;
            if quad == 0 {
                return None;
            }
            if quad >= 2 {
                pads += 1;
                if quad + pads >= 4 {
                    // The quad is complete: nothing may follow it.
                    return (at + 1 == bytes.len()).then_some(out);
                }
            }
            continue;
        }
        let value = digit(byte)?;
        if padding {
            return None;
        }
        pads = 0;
        match quad {
            0 => left = value,
            1 => {
                out.push(left << 2 | value >> 4);
                left = value & 0x0f;
            }
            2 => {
                out.push(left << 4 | value >> 2);
                left = value & 0x03;
            }
            _ => out.push(left << 6 | value),
        }
        quad = (quad + 1) % 4;
    }
    (quad == 0).then_some(out)
}

#[cfg(test)]
mod tests {
    use super::decode;
    use serde_json::Value;

    /// RFC 4648 section 10.
    #[test]
    fn rfc_4648_test_vectors() {
        for (text, plain) in [("", ""), ("Zg==", "f"), ("Zm8=", "fo"), ("Zm9v", "foo"), ("Zm9vYg==", "foob"), ("Zm9vYmE=", "fooba"), ("Zm9vYmFy", "foobar")] {
            assert_eq!(decode(text).as_deref(), Some(plain.as_bytes()), "{text:?}");
        }
    }

    /// The edge cases, which between them take every branch of `decode`, each
    /// with what Python's decoder returns for it (`hex`, or `null` where it
    /// raises), as `backend/tests/test_cli_runtime_json.py` recorded them.
    #[test]
    fn the_recorded_edge_cases_decode_as_python_decodes_them() {
        let cases: Vec<Value> = serde_json::from_str(include_str!("../tests/base64_cases.json")).unwrap();
        assert!(cases.len() > 30);
        let mut wrong = Vec::new();
        for case in &cases {
            let text = case["text"].as_str().unwrap();
            let got: Option<String> = decode(text).map(|bytes| bytes.iter().map(|b| format!("{b:02x}")).collect());
            if got.as_deref() != case["hex"].as_str() {
                wrong.push(format!("{text:?}: {got:?}, Python: {}", case["hex"]));
            }
        }
        assert!(wrong.is_empty(), "{}", wrong.join("\n"));
    }
}
