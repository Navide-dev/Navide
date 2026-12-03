export const GIT_ACCOUNT_PUBLIC_METHODS = {
  'ui.listGitAccounts': 'list',
  'ui.getGitAccountBinding': 'get_binding',
  'ui.addGitAccount': 'add',
  'ui.bindGitAccount': 'bind',
  'ui.unbindGitAccount': 'unbind',
} as const

/** G6 (0.2.53): the same operations under their own system namespace, so a
 *  third-party package declares and discloses them. Results carry
 *  `tokenLast4` only; the token never leaves the Host. */
export const GIT_ACCOUNTS_NAMESPACE_METHODS = {
  'gitAccounts.list': 'list',
  'gitAccounts.getBinding': 'get_binding',
  'gitAccounts.add': 'add',
  'gitAccounts.bind': 'bind',
  'gitAccounts.unbind': 'unbind',
} as const

export type GitAccountOperation = (typeof GIT_ACCOUNT_PUBLIC_METHODS)[keyof typeof GIT_ACCOUNT_PUBLIC_METHODS]

export function gitAccountOperation(address: string): GitAccountOperation | undefined {
  if (Object.hasOwn(GIT_ACCOUNT_PUBLIC_METHODS, address)) {
    return GIT_ACCOUNT_PUBLIC_METHODS[address as keyof typeof GIT_ACCOUNT_PUBLIC_METHODS]
  }
  if (Object.hasOwn(GIT_ACCOUNTS_NAMESPACE_METHODS, address)) {
    return GIT_ACCOUNTS_NAMESPACE_METHODS[address as keyof typeof GIT_ACCOUNTS_NAMESPACE_METHODS]
  }
  return undefined
}

export function validateGitAccountRequest(address: string, value: unknown): value is Record<string, unknown> {
  const operation = gitAccountOperation(address)
  if (!operation || !value || typeof value !== 'object' || Array.isArray(value)) return false
  const fields = operation === 'add' ? ['label', 'host', 'username', 'token']
    : operation === 'bind' ? ['accountId'] : []
  const args = value as Record<string, unknown>
  return Object.keys(args).every(key => fields.includes(key)) &&
    fields.every(key => typeof args[key] === 'string' && args[key].length > 0)
}
