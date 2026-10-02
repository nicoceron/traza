/** Strict UTF-8 decoding shared by private CSV workflows; no guessed encodings. */
export async function readUtf8CsvFile(file: Blob, maxBytes: number, errorPrefix: string) {
  if (file.size > maxBytes) throw new Error(`${errorPrefix}_IMPORT_TOO_LARGE`);
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (
    (bytes[0] === 0xff && bytes[1] === 0xfe) ||
    (bytes[0] === 0xfe && bytes[1] === 0xff)
  ) throw new Error(`${errorPrefix}_ENCODING_INVALID`);
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new Error(`${errorPrefix}_ENCODING_INVALID`);
  }
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  const first = text.split(/\r?\n/, 1)[0] ?? "";
  const delimiter = ([";", "\t", ","] as const).reduce(
    (best, next) => first.split(next).length > first.split(best).length ? next : best,
    "," as ";" | "\t" | ",",
  );
  return { text, delimiter };
}
