// Navide's account site: one place for its address. It hosts the developer
// console and, under /teams, the organisation site. teams.navide.dev and
// developers.navide.dev redirect to it, so links into them keep working.

/** The account site's host: change only this line to move it. */
export const ACCOUNT_SITE_HOST = 'cloud.navide.dev'
export const ACCOUNT_SITE_ORIGIN = `https://${ACCOUNT_SITE_HOST}`

/** The organisation site, below the account site. */
export const ORG_SITE_PATH = '/teams'
/** The organisation site's base URL; its pages and API sit below this. */
export const ORG_SITE_URL = `${ACCOUNT_SITE_ORIGIN}${ORG_SITE_PATH}`
/** The organisation site's address as shown to the user. */
export const ORG_SITE_LABEL = `${ACCOUNT_SITE_HOST}${ORG_SITE_PATH}`
