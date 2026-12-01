export type Version = number[]
export type Reader = (offset: number, length: number) => Buffer
export declare const FLOORS: Record<'macos' | 'linux' | 'windows', { label: string; version: Version }>
export declare function compareVersions(a: Version, b: Version): number
export declare function formatVersion(version: Version): string
export declare function machoMinos(read: Reader): Version | null
export declare function elfGlibc(read: Reader): Version | null
export declare function peVersion(read: Reader): Version | null
export declare function scanTree(
  platform: 'macos' | 'linux' | 'windows',
  dir: string,
): { binaries: Array<{ file: string; version: Version }>; errors: Array<{ file: string; message: string }> }
