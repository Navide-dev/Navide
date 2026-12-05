// The seeded roles (backend roles_store.default_roles) are stored with English
// labels. Shown untouched, they read in the UI language; a label the user
// edited is shown as written.
const SEED_LABELS: Readonly<Record<string, string>> = {
  pm: 'Product Manager',
  backend: 'Backend Engineer',
  frontend: 'Frontend Engineer',
  mobile: 'Mobile App Engineer',
  qa: 'QA / Test Engineer',
}

export function roleDisplayLabel(role: { key: string; label: string }, t: (key: string) => string): string {
  return SEED_LABELS[role.key] === role.label ? t(`settings.roles.default-label.${role.key}`) : role.label
}
