export function moduleOf(file: string): string | null
export function importsOf(text: string, module: string, isPackage: boolean): Set<string>
export function selectTests(changed: string[], repo: { files: string[]; read(path: string): string }): string[]
export function parseArgs(argv: string[]):
  | { help: true }
  | { error: string }
  | { base: string; list: boolean; pytestArgs: string[] }
export const BASE_CANDIDATES: string[]
export function pickBase(
  branch: string,
  candidates: { ref: string; ahead: number }[],
): { ref: string; ahead: number } | null
export function nearestBase(git: (args: string[]) => string[]): { ref: string; ahead: number } | null
