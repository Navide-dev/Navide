type WhatsNewJsonText = Record<string, string>
export interface WhatsNewJsonEntry {
  version: string
  date?: string
  major?: true
  title: WhatsNewJsonText
  highlights: WhatsNewJsonText[]
  note?: WhatsNewJsonText
  videos?: WhatsNewJsonVideo[]
}
export interface WhatsNewJsonVideo {
  url: string
  kind: 'landscape' | 'shorts'
}
export interface WhatsNewJson {
  schemaVersion: number
  version: string
  entries: WhatsNewJsonEntry[]
}
export declare const WHATS_NEW_SCHEMA_VERSION: number
export declare function checkVideos(version: string, videos: ReadonlyArray<{ url: unknown; kind: unknown }>): WhatsNewJsonVideo[]
export declare function changelogDates(changelog: string): Record<string, string>
export declare function buildWhatsNewJson(
  entries: ReadonlyArray<{ version: string; major?: boolean; title: object; highlights: object[]; note?: object; videos?: ReadonlyArray<{ url: string; kind: string }> }>,
  options: { version: string; dates?: Record<string, string> },
): WhatsNewJson
