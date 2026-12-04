/** First non-blank line of a failure message: the part that says what broke. */
export function firstLine(message: string | null): string | null {
  const line = message?.split('\n').find((l) => l.trim());
  return line ? line.trim() : null;
}
