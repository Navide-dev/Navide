// Navide Marketplace developer credentials, kept by the Host (plan
// mcp-navide-0-2-27, S4): the Registry tokens a developer sign-in returns
// (an account token, and a publisher token once the developer is approved) and
// the Ed25519 signing key Navide signs packages with.
//
// Secrets are encrypted at rest with Electron safeStorage (its master key lives
// in the OS keychain); only ciphertext is written to the file. Nothing here
// reads or writes the CLI account credentials, account switching or quota
// files: this is its own file and its own functions.
//
// Electron-free like gitAccountsStore.ts: the file path and the crypto provider
// are injected, so it is tested against a tmpdir with a fake crypto.
import { createHash, createPublicKey, generateKeyPairSync } from 'crypto'
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from 'fs'
import { dirname } from 'path'
import type { DeveloperPublicState } from '../../shared/marketplaceDeveloper'
import type { AsyncSecretCrypto } from '../safeStorageCrypto'

export type { DeveloperPublicState }

/** Real impl wraps Electron safeStorage (safeStorageCrypto.ts); `available`
 *  is false for Linux's basic_text backend too. */
export type DeveloperVaultCrypto = AsyncSecretCrypto

export type DeveloperTokenScope = 'account' | 'publisher'

interface StoredToken {
  tokenEnc: string
  expiresAt: string | null
}

interface StoredDeveloper {
  account?: StoredToken
  publisher?: StoredToken
  namespace?: string | null
  privateKeyEnc?: string
  publicKeyPem?: string
  /** The fingerprint the Registry reported once the public key was registered. */
  registeredFingerprint?: string | null
  /** L1d: the fingerprint of a different key the Registry already holds. */
  conflictingFingerprint?: string | null
  /** 0.2.43 #2b: the Navide Cloud member the tokens were exchanged for through
   *  the Cloud sign-in; null after a browser sign-in (the member is not known). */
  cloudMemberId?: string | null
  /** 0.2.51: the namespace the user granted publishing rights for in the
   *  native confirm, and the Cloud member who granted it. While it stands, a
   *  publisher token for that namespace is renewed through the same Cloud
   *  account without asking again (the user's decision 2). */
  publishGrant?: { namespace: string; memberId: string } | null
  /** 0.2.51: the Registry refused a kept token (401); cleared by the next saved token. */
  reauthRequired?: boolean
}

interface VaultDoc {
  version: 1
  registries: Record<string, StoredDeveloper>
}

export class DeveloperVaultUnavailableError extends Error {
  constructor() {
    super('secure storage is unavailable on this system, so Navide cannot keep developer credentials')
    this.name = 'DeveloperVaultUnavailableError'
  }
}

/** sha256 of the SPKI DER, `SHA256:<base64>` like an SSH fingerprint. */
export function publicKeyFingerprint(publicKeyPem: string): string {
  const der = createPublicKey(publicKeyPem).export({ type: 'spki', format: 'der' })
  return `SHA256:${createHash('sha256').update(der).digest('base64').replace(/=+$/, '')}`
}

function normalizeRegistry(registry: string): string {
  return registry.replace(/\/+$/, '')
}

function expired(token: StoredToken | undefined, now: number): boolean {
  if (!token?.expiresAt) return false
  const at = Date.parse(token.expiresAt)
  return Number.isFinite(at) && at <= now
}

export class DeveloperVault {
  constructor(
    private readonly filePath: string,
    private readonly crypto: DeveloperVaultCrypto,
    private readonly now: () => number = Date.now,
  ) {}

  available(): Promise<boolean> {
    return this.crypto.available()
  }

  state(registry: string): DeveloperPublicState {
    const key = normalizeRegistry(registry)
    const entry = this.read().registries[key] ?? {}
    const now = this.now()
    const fingerprint = entry.publicKeyPem ? publicKeyFingerprint(entry.publicKeyPem) : null
    return {
      registry: key,
      signedIn: {
        account: !!entry.account && !expired(entry.account, now),
        publisher: !!entry.publisher && !expired(entry.publisher, now),
      },
      namespace: entry.namespace ?? null,
      tokenExpiresAt: { account: entry.account?.expiresAt ?? null, publisher: entry.publisher?.expiresAt ?? null },
      keyFingerprint: fingerprint,
      keyRegistered: fingerprint !== null && entry.registeredFingerprint === fingerprint,
      keyConflictFingerprint: entry.conflictingFingerprint ?? null,
      cloudMemberId: entry.account || entry.publisher ? entry.cloudMemberId ?? null : null,
      reauthRequired: entry.reauthRequired === true,
      publishAutoRenew: !!entry.publishGrant,
    }
  }

  /** The token for `scope`, or null when there is none or it expired. Main-process use only. */
  async token(registry: string, scope: DeveloperTokenScope): Promise<string | null> {
    const entry = this.read().registries[normalizeRegistry(registry)]
    const stored = entry?.[scope]
    if (!stored || expired(stored, this.now())) return null
    return this.crypto.decrypt(stored.tokenEnc)
  }

  async saveToken(
    registry: string,
    scope: DeveloperTokenScope,
    token: string,
    expiresAt: string | null,
    namespace: string | null,
  ): Promise<void> {
    await this.requireEncryption()
    if (!token) throw new Error('empty token')
    const tokenEnc = await this.crypto.encrypt(token)
    this.update(registry, (entry) => {
      entry[scope] = { tokenEnc, expiresAt }
      if (scope === 'publisher') entry.namespace = namespace
      entry.reauthRequired = false
    })
  }

  /** 0.2.51 S3: the Registry answered 401 to this token, so it no longer
   *  signs anyone in; the signing key, namespace and publish grant stay. */
  dropToken(registry: string, scope: DeveloperTokenScope): void {
    this.update(registry, (entry) => {
      delete entry[scope]
      // S6: only a publisher token that is still kept is renewed; this one asks again.
      if (scope === 'publisher') entry.publishGrant = null
      entry.reauthRequired = true
    })
  }

  /** Whether any token is kept for `scope`, expired or not. */
  hasToken(registry: string, scope: DeveloperTokenScope): boolean {
    return !!this.read().registries[normalizeRegistry(registry)]?.[scope]
  }

  publishGrant(registry: string): { namespace: string; memberId: string } | null {
    return this.read().registries[normalizeRegistry(registry)]?.publishGrant ?? null
  }

  setPublishGrant(registry: string, grant: { namespace: string; memberId: string } | null): void {
    this.update(registry, (entry) => {
      entry.publishGrant = grant
    })
  }

  /** 0.2.43 #2b: which Cloud member the kept tokens belong to (null: unknown). */
  cloudMember(registry: string): string | null {
    return this.read().registries[normalizeRegistry(registry)]?.cloudMemberId ?? null
  }

  setCloudMember(registry: string, memberId: string | null): void {
    this.update(registry, (entry) => {
      entry.cloudMemberId = memberId
    })
  }

  /** The signing key, created on first use (Ed25519, PKCS#8 / SPKI PEM). Main-process use only. */
  async signingKey(registry: string): Promise<{ privateKeyPem: string; publicKeyPem: string }> {
    const kept = await this.keptSigningKey(registry)
    if (kept) return kept
    await this.requireEncryption()
    const keys = generateKeyPairSync('ed25519')
    const privateKeyPem = keys.privateKey.export({ type: 'pkcs8', format: 'pem' }).toString()
    const publicKeyPem = keys.publicKey.export({ type: 'spki', format: 'pem' }).toString()
    const privateKeyEnc = await this.crypto.encrypt(privateKeyPem)
    // Another call may have created the key while this one awaited: the first
    // key written stays the identity.
    let created = false
    this.update(registry, (stored) => {
      if (stored.privateKeyEnc && stored.publicKeyPem) return
      stored.privateKeyEnc = privateKeyEnc
      stored.publicKeyPem = publicKeyPem
      stored.registeredFingerprint = null
      created = true
    })
    if (created) return { privateKeyPem, publicKeyPem }
    return (await this.keptSigningKey(registry))!
  }

  private async keptSigningKey(registry: string): Promise<{ privateKeyPem: string; publicKeyPem: string } | null> {
    const entry = this.read().registries[normalizeRegistry(registry)]
    if (!entry?.privateKeyEnc || !entry.publicKeyPem) return null
    return { privateKeyPem: await this.crypto.decrypt(entry.privateKeyEnc), publicKeyPem: entry.publicKeyPem }
  }

  markKeyRegistered(registry: string, fingerprint: string): void {
    this.update(registry, (entry) => {
      entry.registeredFingerprint = fingerprint
      entry.conflictingFingerprint = null
    })
  }

  /** L1d: the Registry refused this key because it holds another one. */
  markKeyConflict(registry: string, fingerprint: string): void {
    this.update(registry, (entry) => {
      entry.conflictingFingerprint = fingerprint
    })
  }

  /** Forget the tokens; the signing key stays so a later sign-in keeps the same identity. */
  signOut(registry: string): void {
    this.update(registry, (entry) => {
      delete entry.account
      delete entry.publisher
      entry.namespace = null
      entry.cloudMemberId = null
      entry.publishGrant = null
      entry.reauthRequired = false
    })
  }

  private async requireEncryption(): Promise<void> {
    if (!(await this.crypto.available())) throw new DeveloperVaultUnavailableError()
  }

  private update(registry: string, change: (entry: StoredDeveloper) => void): void {
    const doc = this.read()
    const key = normalizeRegistry(registry)
    const entry = doc.registries[key] ?? {}
    change(entry)
    doc.registries[key] = entry
    this.write(doc)
  }

  private read(): VaultDoc {
    if (!existsSync(this.filePath)) return { version: 1, registries: {} }
    try {
      const parsed = JSON.parse(readFileSync(this.filePath, 'utf8')) as Partial<VaultDoc>
      if (parsed?.version === 1 && parsed.registries && typeof parsed.registries === 'object') {
        return { version: 1, registries: parsed.registries }
      }
    } catch {
      // An unreadable file is treated as empty: the user signs in again.
    }
    return { version: 1, registries: {} }
  }

  private write(doc: VaultDoc): void {
    mkdirSync(dirname(this.filePath), { recursive: true })
    const temp = `${this.filePath}.${process.pid}.tmp`
    writeFileSync(temp, JSON.stringify(doc, null, 2), { mode: 0o600 })
    renameSync(temp, this.filePath)
  }
}
