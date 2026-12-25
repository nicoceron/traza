import { inflateRawSync } from "node:zlib";

/** The parts of a compressed file, by name. */
export function unzip(file: Buffer): Map<string, Buffer> {
  const parts = new Map<string, Buffer>();
  const [short, long] = [(at: number) => file.readUInt16LE(at), (at: number) => file.readUInt32LE(at)];
  const end = file.lastIndexOf("PK\x05\x06");
  let at = long(end + 16);
  for (let left = short(end + 10); left > 0; left -= 1) {
    const place = long(at + 42);
    const start = place + 30 + short(place + 26) + short(place + 28);
    const body = file.subarray(start, start + long(at + 20));
    const name = file.toString("utf8", at + 46, at + 46 + short(at + 28));
    parts.set(name, short(at + 10) === 8 ? inflateRawSync(body) : Buffer.from(body));
    at += 46 + short(at + 28) + short(at + 30) + short(at + 32);
  }
  return parts;
}
