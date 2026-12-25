import { crc32, inflateRawSync } from "node:zlib";

/** What a cell holds: a number stays a number, and a formula keeps the result Excel last saw. */
export type Cell = string | number | null | { date: string } | { formula: string; value: string | number };
export type Sheet = { name: string; rows: Cell[][]; merged?: string[]; hidden?: boolean };

const escape = (text: string) => text.replace(/[&<>"]/g, (sign) => `&#${sign.codePointAt(0)};`);
const column = (at: number): string => (at < 26 ? "" : column(Math.floor(at / 26) - 1)) + String.fromCodePoint(65 + (at % 26));
/** Days since the date Excel counts from. */
const serial = (day: string) => Date.parse(`${day}T00:00:00Z`) / 86_400_000 + 25_569;

function cell(value: Cell, at: string): string {
  if (value === null) return "";
  if (typeof value === "number") return `<c r="${at}"><v>${value}</v></c>`;
  if (typeof value === "string") return `<c r="${at}" t="inlineStr"><is><t xml:space="preserve">${escape(value)}</t></is></c>`;
  if ("date" in value) return `<c r="${at}" s="1"><v>${serial(value.date)}</v></c>`;
  const kind = typeof value.value === "string" ? ' t="str"' : "";
  return `<c r="${at}"${kind}><f>${escape(value.formula)}</f><v>${escape(String(value.value))}</v></c>`;
}

const XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>';
const MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
const OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
const PACKAGE = "http://schemas.openxmlformats.org/package/2006";

/** An Excel workbook the way a person would have saved it. */
export function workbook(sheets: Sheet[]): Buffer {
  const files: Record<string, string> = {
    "[Content_Types].xml": `${XML}<Types xmlns="${PACKAGE}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>${sheets.map((_, at) => `<Override PartName="/xl/worksheets/sheet${at + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`).join("")}</Types>`,
    "_rels/.rels": `${XML}<Relationships xmlns="${PACKAGE}/relationships"><Relationship Id="r1" Type="${OFFICE}/officeDocument" Target="xl/workbook.xml"/></Relationships>`,
    "xl/workbook.xml": `${XML}<workbook xmlns="${MAIN}" xmlns:r="${OFFICE}"><sheets>${sheets.map((sheet, at) => `<sheet name="${escape(sheet.name)}" sheetId="${at + 1}"${sheet.hidden ? ' state="hidden"' : ""} r:id="s${at + 1}"/>`).join("")}</sheets></workbook>`,
    "xl/_rels/workbook.xml.rels": `${XML}<Relationships xmlns="${PACKAGE}/relationships">${sheets.map((_, at) => `<Relationship Id="s${at + 1}" Type="${OFFICE}/worksheet" Target="worksheets/sheet${at + 1}.xml"/>`).join("")}<Relationship Id="styles" Type="${OFFICE}/styles" Target="styles.xml"/></Relationships>`,
    "xl/styles.xml": `${XML}<styleSheet xmlns="${MAIN}"><fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts><fills count="1"><fill><patternFill patternType="none"/></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" xfId="0"/><xf numFmtId="14" applyNumberFormat="1" xfId="0"/></cellXfs></styleSheet>`,
  };
  sheets.forEach((sheet, at) => {
    const rows = sheet.rows.map((row, y) => `<row r="${y + 1}">${row.map((value, x) => cell(value, `${column(x)}${y + 1}`)).join("")}</row>`);
    const merged = sheet.merged?.length ? `<mergeCells count="${sheet.merged.length}">${sheet.merged.map((area) => `<mergeCell ref="${area}"/>`).join("")}</mergeCells>` : "";
    files[`xl/worksheets/sheet${at + 1}.xml`] = `${XML}<worksheet xmlns="${MAIN}"><sheetData>${rows.join("")}</sheetData>${merged}</worksheet>`;
  });
  return zip(files);
}

/** Files stored without compression, which every reader opens. */
function zip(files: Record<string, string>): Buffer {
  const body: Buffer[] = [];
  const index: Buffer[] = [];
  let offset = 0;
  for (const [name, text] of Object.entries(files)) {
    const [path, data] = [Buffer.from(name), Buffer.from(text)];
    const facts = Buffer.alloc(26);
    facts.writeUInt16LE(20, 0);
    facts.writeUInt16LE(0x21, 8);
    facts.writeUInt32LE(crc32(data), 10);
    facts.writeUInt32LE(data.length, 14);
    facts.writeUInt32LE(data.length, 18);
    facts.writeUInt16LE(path.length, 22);
    const place = Buffer.alloc(14);
    place.writeUInt32LE(offset, 10);
    body.push(Buffer.from("PK\x03\x04"), facts, path, data);
    index.push(Buffer.from("PK\x01\x02\x14\x00"), facts, place, path);
    offset += 30 + path.length + data.length;
  }
  const [files_, list] = [Object.keys(files).length, Buffer.concat(index)];
  const end = Buffer.alloc(18);
  end.writeUInt16LE(files_, 4);
  end.writeUInt16LE(files_, 6);
  end.writeUInt32LE(list.length, 8);
  end.writeUInt32LE(offset, 12);
  return Buffer.concat([...body, list, Buffer.from("PK\x05\x06"), end]);
}

/** The parts of a compressed file, by name. */
function unzip(file: Buffer): Map<string, string> {
  const parts = new Map<string, string>();
  const [short, long] = [(at: number) => file.readUInt16LE(at), (at: number) => file.readUInt32LE(at)];
  const end = file.lastIndexOf("PK\x05\x06");
  let at = long(end + 16);
  for (let left = short(end + 10); left > 0; left -= 1) {
    const place = long(at + 42);
    const start = place + 30 + short(place + 26) + short(place + 28);
    const body = file.subarray(start, start + long(at + 20));
    const name = file.toString("utf8", at + 46, at + 46 + short(at + 28));
    parts.set(name, (short(at + 10) === 8 ? inflateRawSync(body) : body).toString());
    at += 46 + short(at + 28) + short(at + 30) + short(at + 32);
  }
  return parts;
}

/** What a person reads in each cell of the first sheet. It refuses a workbook that calculates anything. */
export function sheet(file: Buffer): string[][] {
  const body = unzip(file).get("xl/worksheets/sheet1.xml") ?? "";
  if (/<f[ >/]/.test(body)) throw new Error("this workbook has a formula");
  const plain = (text: string) =>
    text.replace(/&(lt|gt|quot|amp);/g, (_, name: string) => ({ lt: "<", gt: ">", quot: '"', amp: "&" })[name]!);
  return [...body.matchAll(/<row [^>]*>(.*?)<\/row>/gs)].map(([, row]) => {
    const cells: string[] = [];
    for (const [, letters, style, content] of row!.matchAll(/<c r="([A-Z]+)\d+"([^>]*)>(.*?)<\/c>/gs)) {
      const at = [...letters!].reduce((sum, letter) => sum * 26 + letter.codePointAt(0)! - 64, 0) - 1;
      const text = plain(/<([tv])[^>]*>(.*?)<\/\1>/s.exec(content!)?.[2] ?? "");
      cells[at] = style!.includes('s="4"') ? new Date((Number(text) - 25_569) * 86_400_000).toISOString().slice(0, 10) : text;
    }
    return Array.from(cells, (cell) => cell ?? "");
  });
}
