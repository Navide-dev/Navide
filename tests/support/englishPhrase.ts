/** Whether a translation is still the English sentence, whatever its spaces.
 *  One or two equal words are often right in both languages (a name, "Pull"),
 *  so only three words or more count. Placeholders are not words. */
export function isEnglishPhrase(text: string, enText: string): boolean {
  const joined = (value: string): string => value.replace(/\s+/g, '').toLowerCase()
  if (joined(text) !== joined(enText)) return false
  const words = enText
    .replace(/\{[^{}]*\}|%(\d+\$)?[@a-z]+/g, ' ')
    .match(/[A-Za-z][A-Za-z'’-]*/g)
  return (words?.length ?? 0) >= 3
}
