import CryptoKit
import Foundation

/// Deterministic Ed25519 (RFC 8032), ported from TweetNaCl.
///
/// CryptoKit's Curve25519 signer randomizes every signature, so its output can
/// never equal the TypeScript client's byte for byte. Signing therefore uses
/// this port; verification (which is deterministic) uses CryptoKit.
enum Ed25519 {
    typealias GF = [Int64]

    private static let gf0: GF = [Int64](repeating: 0, count: 16)
    private static let gf1: GF = [1] + [Int64](repeating: 0, count: 15)
    private static let d2: GF = [
        0xf159, 0x26b2, 0x9b94, 0xebd6, 0xb156, 0x8283, 0x149a, 0x00e0,
        0xd130, 0xeef3, 0x80f2, 0x198e, 0xfce7, 0x56df, 0xd9dc, 0x2406,
    ]
    private static let baseX: GF = [
        0xd51a, 0x8f25, 0x2d60, 0xc956, 0xa7b2, 0x9525, 0xc760, 0x692c,
        0xdc5c, 0xfdd6, 0xe231, 0xc0a4, 0x53fe, 0xcd6e, 0x36d3, 0x2169,
    ]
    private static let baseY: GF = [0x6658] + [Int64](repeating: 0x6666, count: 15)
    private static let L: [Int64] = [
        0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58, 0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x10,
    ]

    private static func car(_ o: inout GF) {
        var c: Int64 = 1
        for i in 0..<16 {
            let v = o[i] + c + 65535
            c = v >> 16
            o[i] = v - c * 65536
        }
        o[0] += c - 1 + 37 * (c - 1)
    }

    private static func sel(_ p: inout GF, _ q: inout GF, _ b: Int64) {
        let c = ~(b - 1)
        for i in 0..<16 {
            let t = c & (p[i] ^ q[i])
            p[i] ^= t
            q[i] ^= t
        }
    }

    private static func pack25519(_ n: GF) -> [UInt8] {
        var t = n
        car(&t); car(&t); car(&t)
        var m = gf0
        for _ in 0..<2 {
            m[0] = t[0] - 0xffed
            for i in 1..<15 {
                m[i] = t[i] - 0xffff - ((m[i - 1] >> 16) & 1)
                m[i - 1] &= 0xffff
            }
            m[15] = t[15] - 0x7fff - ((m[14] >> 16) & 1)
            let b = (m[15] >> 16) & 1
            m[14] &= 0xffff
            sel(&t, &m, 1 - b)
        }
        var o = [UInt8](repeating: 0, count: 32)
        for i in 0..<16 {
            o[2 * i] = UInt8(t[i] & 0xff)
            o[2 * i + 1] = UInt8((t[i] >> 8) & 0xff)
        }
        return o
    }

    private static func add(_ a: GF, _ b: GF) -> GF { (0..<16).map { a[$0] + b[$0] } }
    private static func sub(_ a: GF, _ b: GF) -> GF { (0..<16).map { a[$0] - b[$0] } }

    private static func mul(_ a: GF, _ b: GF) -> GF {
        var t = [Int64](repeating: 0, count: 31)
        for i in 0..<16 {
            for j in 0..<16 { t[i + j] += a[i] * b[j] }
        }
        for i in 0..<15 { t[i] += 38 * t[i + 16] }
        var o = Array(t[0..<16])
        car(&o); car(&o)
        return o
    }

    private static func inv(_ i: GF) -> GF {
        var c = i
        for a in stride(from: 253, through: 0, by: -1) {
            c = mul(c, c)
            if a != 2 && a != 4 { c = mul(c, i) }
        }
        return c
    }

    private static func par(_ a: GF) -> UInt8 { pack25519(a)[0] & 1 }

    private static func pointAdd(_ p: inout [GF], _ q: [GF]) {
        let a = mul(sub(p[1], p[0]), sub(q[1], q[0]))
        let b = mul(add(p[0], p[1]), add(q[0], q[1]))
        let c = mul(mul(p[3], q[3]), d2)
        var d = mul(p[2], q[2])
        d = add(d, d)
        let e = sub(b, a), f = sub(d, c), g = add(d, c), h = add(b, a)
        p[0] = mul(e, f)
        p[1] = mul(h, g)
        p[2] = mul(g, f)
        p[3] = mul(e, h)
    }

    private static func cswap(_ p: inout [GF], _ q: inout [GF], _ b: Int64) {
        for i in 0..<4 { sel(&p[i], &q[i], b) }
    }

    private static func pack(_ p: [GF]) -> [UInt8] {
        let zi = inv(p[2])
        let tx = mul(p[0], zi)
        let ty = mul(p[1], zi)
        var r = pack25519(ty)
        r[31] ^= par(tx) << 7
        return r
    }

    private static func scalarBase(_ s: [UInt8]) -> [GF] {
        var p: [GF] = [gf0, gf1, gf1, gf0]
        var q: [GF] = [baseX, baseY, gf1, mul(baseX, baseY)]
        for i in stride(from: 255, through: 0, by: -1) {
            let b = Int64((s[i / 8] >> UInt8(i & 7)) & 1)
            cswap(&p, &q, b)
            pointAdd(&q, p)
            pointAdd(&p, p)
            cswap(&p, &q, b)
        }
        return p
    }

    private static func modL(_ x: inout [Int64]) -> [UInt8] {
        for i in stride(from: 63, through: 32, by: -1) {
            var carry: Int64 = 0
            var j = i - 32
            let k = i - 12
            while j < k {
                x[j] += carry - 16 * x[i] * L[j - (i - 32)]
                carry = (x[j] + 128) >> 8
                x[j] -= carry * 256
                j += 1
            }
            x[j] += carry
            x[i] = 0
        }
        var carry: Int64 = 0
        for j in 0..<32 {
            x[j] += carry - (x[31] >> 4) * L[j]
            carry = x[j] >> 8
            x[j] &= 255
        }
        for j in 0..<32 { x[j] -= carry * L[j] }
        var r = [UInt8](repeating: 0, count: 32)
        for i in 0..<32 {
            x[i + 1] += x[i] >> 8
            r[i] = UInt8(x[i] & 255)
        }
        return r
    }

    private static func reduce(_ bytes: [UInt8]) -> [UInt8] {
        var x = bytes.map { Int64($0) }
        defer { wipe(&x) }
        return modL(&x)
    }

    private static func expand(_ seed: [UInt8]) -> [UInt8] {
        var d = sha512(seed)
        d[0] &= 248
        d[31] &= 127
        d[31] |= 64
        return d
    }

    /// The 32-byte public key of a 32-byte seed.
    static func publicKey(seed: [UInt8]) -> [UInt8] {
        var d = expand(seed)
        defer { wipe(&d) }
        var a = Array(d[0..<32])
        defer { wipe(&a) }
        return pack(scalarBase(a))
    }

    /// The 64-byte signature of `message`; the same inputs always give the same bytes.
    /// Every buffer here that holds the seed or a value derived from it is zeroed before returning.
    static func sign(seed: [UInt8], message: [UInt8]) -> [UInt8] {
        var d = expand(seed)
        var a = Array(d[0..<32])
        // Built in place (no temporary slice copy of the key's second half).
        var prefixed = [UInt8]()
        prefixed.reserveCapacity(32 + message.count)
        for i in 32..<64 { prefixed.append(d[i]) }
        prefixed.append(contentsOf: message)
        // The nonce before and after reduction: with the signature it reveals the key.
        var rh = sha512(prefixed)
        var r = reduce(rh)
        var x = [Int64](repeating: 0, count: 64)
        defer {
            wipe(&d)
            wipe(&a)
            wipe(&prefixed)
            wipe(&rh)
            wipe(&r)
            wipe(&x)
        }
        let pk = pack(scalarBase(a))
        let big = pack(scalarBase(r))
        let h = reduce(sha512(big + pk + message))
        for i in 0..<32 { x[i] = Int64(r[i]) }
        for i in 0..<32 {
            for j in 0..<32 { x[i + j] += Int64(h[i]) * Int64(d[j]) }
        }
        return big + modL(&x)
    }

    static func verify(publicKey: [UInt8], message: [UInt8], signature: [UInt8]) -> Bool {
        guard publicKey.count == 32, signature.count == 64,
              let key = try? Curve25519.Signing.PublicKey(rawRepresentation: publicKey) else { return false }
        return key.isValidSignature(signature, for: message)
    }
}

/// Overwrites a buffer with zeros in a way the optimizer may not drop.
func wipe(_ bytes: inout [UInt8]) {
    bytes.withUnsafeMutableBytes { b in
        if let base = b.baseAddress { _ = memset_s(base, b.count, 0, b.count) }
    }
}

func wipe(_ values: inout [Int64]) {
    values.withUnsafeMutableBytes { b in
        if let base = b.baseAddress { _ = memset_s(base, b.count, 0, b.count) }
    }
}

/// The phone's Ed25519 pairing key. The 32-byte seed lives in memory this
/// object allocates itself and is zeroed when the object goes away, so the app
/// keeps it only while a signature is being made (see AppModel.phoneKeys()).
final class PhoneKeys: CustomStringConvertible {
    private let seed: UnsafeMutableRawBufferPointer
    /// base64url of the 32-byte public key.
    let publicKey: String

    init(secretKey: [UInt8]) {
        precondition(secretKey.count == 32, "an Ed25519 seed is 32 bytes")
        seed = UnsafeMutableRawBufferPointer.allocate(byteCount: 32, alignment: 1)
        seed.copyBytes(from: secretKey)
        var copy = Array(seed)
        defer { wipe(&copy) }
        publicKey = toBase64Url(Ed25519.publicKey(seed: copy))
    }

    deinit {
        _ = memset_s(seed.baseAddress!, seed.count, 0, seed.count)
        seed.deallocate()
    }

    func sign(_ message: [UInt8]) -> String {
        var copy = Array(seed)
        defer { wipe(&copy) }
        return toBase64Url(Ed25519.sign(seed: copy, message: message))
    }

    var description: String { "PhoneKeys(\(publicKey))" }
}

func verifySignature(publicKey: String, message: [UInt8], signature: String) -> Bool {
    guard let key = fromBase64Url(publicKey), let sig = fromBase64Url(signature) else { return false }
    return Ed25519.verify(publicKey: key, message: message, signature: sig)
}
