import { hkdf } from '@noble/hashes/hkdf.js'
import { sha256 } from '@noble/hashes/sha2.js'
import { concatBytes, fromBase64Url, toBase64Url, utf8 } from '../../identity/encoding.ts'
import { verify } from '../../identity/keys.ts'

/** A share link sealed to the phone's one-request key (protocol.md "Creating a share link"). */
export interface SealedShareUrl {
  epk: string
  nonce: string
  ct: string
  /** The computer's Ed25519 signature over sealedShareMessage(), base64url. */
  sig: string
}

export interface ShareUrlContext {
  /** The `share.create` action's own reqId. */
  reqId: string
  phoneId: string
  deviceId: string
}

export function shareUrlInfo(c: ShareUrlContext): Uint8Array {
  return utf8(`navide/mobile-share-url/v1\n${c.reqId}\n${c.phoneId}\n${c.deviceId}`)
}

const hex = (b: Uint8Array): string => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')

/** The exact bytes the computer signs over a sealed link; `replyKey` is the phone's public half, base64url. */
export function sealedShareMessage(c: ShareUrlContext, replyKey: string, sealed: SealedShareUrl): Uint8Array {
  return utf8(
    [
      'navide/mobile-share-sealed/v1',
      c.deviceId,
      c.phoneId,
      c.reqId,
      replyKey,
      sealed.epk,
      sealed.nonce,
      hex(sha256(fromBase64Url(sealed.ct))),
    ].join('\n'),
  )
}

/** Only a link on the share site is kept: https, host exactly share.navide.dev, path under /s/. */
export function isShareLink(url: string): boolean {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return false
  }
  return (
    parsed.protocol === 'https:' &&
    parsed.host === 'share.navide.dev' &&
    parsed.username === '' &&
    parsed.password === '' &&
    parsed.pathname.startsWith('/s/')
  )
}

/** AES-256-GCM key from the X25519 shared secret: salt = epk ‖ replyKey, info as above. */
export function shareUrlKey(shared: Uint8Array, epk: Uint8Array, replyKey: Uint8Array, info: Uint8Array): Uint8Array {
  return hkdf(sha256, shared, concatBytes(epk, replyKey), info, 32)
}

const buf = (b: Uint8Array): ArrayBuffer => b.slice().buffer as ArrayBuffer

/** X25519 with a raw private key and the peer's raw public key (WebCrypto). */
export async function x25519(privateKey: Uint8Array, publicKey: Uint8Array, ownPublicKey: Uint8Array): Promise<Uint8Array> {
  const priv = await crypto.subtle.importKey(
    'jwk',
    { kty: 'OKP', crv: 'X25519', d: toBase64Url(privateKey), x: toBase64Url(ownPublicKey) },
    { name: 'X25519' },
    false,
    ['deriveBits'],
  )
  const pub = await crypto.subtle.importKey('raw', buf(publicKey), { name: 'X25519' }, false, [])
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'X25519', public: pub }, priv, 256))
}

/**
 * Opens a sealed share link with the phone's one-request key pair, after
 * checking `sig` against the computer key pinned at pairing. Null (drop it,
 * show nothing) when the signature fails, anything differs (another request,
 * phone or computer, or a changed byte) or the link is not on the share site;
 * show "Copy link" only for a string.
 */
export async function openShareUrl(
  sealed: SealedShareUrl,
  replyPrivate: Uint8Array,
  replyPublic: Uint8Array,
  c: ShareUrlContext,
  computerKey: string,
): Promise<string | null> {
  if (!verify(computerKey, sealedShareMessage(c, toBase64Url(replyPublic), sealed), sealed.sig)) return null
  try {
    const epk = fromBase64Url(sealed.epk)
    const info = shareUrlInfo(c)
    const key = shareUrlKey(await x25519(replyPrivate, epk, replyPublic), epk, replyPublic, info)
    const aes = await crypto.subtle.importKey('raw', buf(key), { name: 'AES-GCM' }, false, ['decrypt'])
    const plain = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: buf(fromBase64Url(sealed.nonce)), additionalData: buf(info) },
      aes,
      buf(fromBase64Url(sealed.ct)),
    )
    const url = new TextDecoder().decode(plain)
    return isShareLink(url) ? url : null
  } catch {
    return null
  }
}
