// Invented files for the journeys of records, built here so that no binary sample has to live in
// the repository.
import { createHash } from "node:crypto";
import { crc32, deflateRawSync, deflateSync } from "node:zlib";

export interface Sample {
  name: string;
  mimeType: string;
  buffer: Buffer;
}

const PDF = "application/pdf";
const WORD = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
const EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

/** A PDF with the lines of each page, in the encoding most programs use for Spanish. A page
 * without lines shows only a drawing, as a scanned one does. */
export function pdf(name: string, ...pages: string[][]): Sample {
  const first = 4;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    `<< /Type /Pages /Kids [${pages.map((_, page) => `${first + page * 2} 0 R`).join(" ")}] /Count ${pages.length} >>`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ...pages.flatMap((lines, page) => {
      const shown = lines.map((line) => `(${line.replace(/[\\()]/g, "\\$&")}) Tj T*`).join("\n");
      const content = lines.length ? `BT /F1 12 Tf 24 TL 72 720 Td\n${shown}\nET` : "0.8 g 72 400 468 320 re f";
      return [
        `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents ${first + 1 + page * 2} 0 R >>`,
        `<< /Length ${content.length} >>\nstream\n${content}\nendstream`,
      ];
    }),
  ];
  let file = "%PDF-1.7\n";
  const places = objects.map((object, index) => {
    const place = file.length;
    file += `${index + 1} 0 obj\n${object}\nendobj\n`;
    return `${String(place).padStart(10, "0")} 00000 n \n`;
  });
  const table = file.length;
  file += `xref\n0 ${places.length + 1}\n0000000000 65535 f \n${places.join("")}`;
  file += `trailer\n<< /Size ${places.length + 1} /Root 1 0 R >>\nstartxref\n${table}\n%%EOF\n`;
  return { name, mimeType: PDF, buffer: Buffer.from(file, "latin1") };
}

/** A photo of `side` by `side` points, each one of a colour that comes from its name. */
export function photo(name: string, side = 48): Sample {
  const part = (kind: string, content: Buffer) => {
    const body = Buffer.concat([Buffer.from(kind, "latin1"), content]);
    const [length, sum] = [Buffer.alloc(4), Buffer.alloc(4)];
    length.writeUInt32BE(content.length);
    sum.writeUInt32BE(crc32(body));
    return Buffer.concat([length, body, sum]);
  };
  const about = Buffer.alloc(13);
  about.writeUInt32BE(side, 0);
  about.writeUInt32BE(side, 4);
  about.set([8, 2], 8);
  const line = () => Buffer.concat([Buffer.alloc(1), createHash("shake256", { outputLength: side * 3 }).update(name).digest()]);
  const points = Buffer.concat(Array.from({ length: side }, line));
  const buffer = Buffer.concat([
    Buffer.from("\x89PNG\r\n\x1a\n", "latin1"),
    part("IHDR", about),
    part("IDAT", deflateSync(points)),
    part("IEND", Buffer.alloc(0)),
  ]);
  return { name, mimeType: "image/png", buffer };
}

/** The compressed folder inside Word and Excel files. */
function zip(parts: [name: string, content: string | Buffer][]): Buffer {
  const files: Buffer[] = [];
  const index: Buffer[] = [];
  let at = 0;
  for (const [name, content] of parts) {
    const raw = Buffer.from(content);
    const packed = deflateRawSync(raw, { level: 1 });
    // Method, moment, checksum, sizes and length of the name, the same in both places.
    const facts = Buffer.alloc(22);
    facts.writeUInt16LE(8, 0);
    facts.writeUInt32LE(crc32(raw), 6);
    facts.writeUInt32LE(packed.length, 10);
    facts.writeUInt32LE(raw.length, 14);
    facts.writeUInt16LE(Buffer.byteLength(name), 18);
    const place = Buffer.alloc(14);
    place.writeUInt32LE(at, 10);
    files.push(Buffer.from("PK\x03\x04\x14\0\0\0", "latin1"), facts, Buffer.from(name), packed);
    index.push(Buffer.from("PK\x01\x02\x14\0\x14\0\0\0", "latin1"), facts, place, Buffer.from(name));
    at += 30 + Buffer.byteLength(name) + packed.length;
  }
  const list = Buffer.concat(index);
  const end = Buffer.alloc(18);
  end.writeUInt16LE(parts.length, 4);
  end.writeUInt16LE(parts.length, 6);
  end.writeUInt32LE(list.length, 8);
  end.writeUInt32LE(at, 12);
  return Buffer.concat([...files, list, Buffer.from("PK\x05\x06", "latin1"), end]);
}

const PACKAGE = "http://schemas.openxmlformats.org/package/2006";
const OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";

/** What every Office file says about itself: its main part and the kind of each part. */
function office(main: string, kinds: Record<string, string>, parts: [string, string | Buffer][]): Buffer {
  const overrides = Object.entries(kinds)
    .map(([part, kind]) => `<Override PartName="/${part}" ContentType="application/vnd.openxmlformats-officedocument.${kind}+xml"/>`)
    .join("");
  return zip([
    ["[Content_Types].xml", `<Types xmlns="${PACKAGE}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>${overrides}</Types>`],
    ["_rels/.rels", `<Relationships xmlns="${PACKAGE}/relationships"><Relationship Id="r1" Type="${OFFICE}/officeDocument" Target="${main}"/></Relationships>`],
    ...parts,
  ]);
}

/** A sheet of Excel. An empty text leaves its cell out, as Excel does. */
export function excel(name: string, rows: (string | number)[][]): Sample {
  const cell = (value: string | number, place: string) => {
    if (value === "") return "";
    if (typeof value === "number") return `<c r="${place}"><v>${value}</v></c>`;
    return `<c r="${place}" t="inlineStr"><is><t>${value}</t></is></c>`;
  };
  const lines = rows.map((row, line) => {
    const cells = row.map((value, column) => cell(value, `${String.fromCharCode(65 + column)}${line + 1}`));
    return `<row r="${line + 1}">${cells.join("")}</row>`;
  });
  const space = "http://schemas.openxmlformats.org/spreadsheetml/2006/main";
  const buffer = office(
    "xl/workbook.xml",
    { "xl/workbook.xml": "spreadsheetml.sheet.main", "xl/worksheets/sheet1.xml": "spreadsheetml.worksheet" },
    [
      ["xl/workbook.xml", `<workbook xmlns="${space}" xmlns:r="${OFFICE}"><sheets><sheet name="Precios" sheetId="1" r:id="r1"/></sheets></workbook>`],
      ["xl/_rels/workbook.xml.rels", `<Relationships xmlns="${PACKAGE}/relationships"><Relationship Id="r1" Type="${OFFICE}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>`],
      ["xl/worksheets/sheet1.xml", `<worksheet xmlns="${space}"><sheetData>${lines.join("")}</sheetData></worksheet>`],
    ],
  );
  return { name, mimeType: EXCEL, buffer };
}

/** A Word document with one sentence and whatever else someone hid inside. */
export function word(name: string, sentence: string, hidden: [string, string | Buffer][] = []): Sample {
  const space = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const buffer = office("word/document.xml", { "word/document.xml": "wordprocessingml.document.main" }, [
    ["word/document.xml", `<w:document xmlns:w="${space}"><w:body><w:p><w:r><w:t>${sentence}</w:t></w:r></w:p></w:body></w:document>`],
    ...hidden,
  ]);
  return { name, mimeType: WORD, buffer };
}

/** A small file that would fill more than 200 MB once opened. */
export function endless(name: string): Sample {
  const part = Buffer.alloc(110 * 1024 * 1024, " ");
  return word(name, "Contrato", [["word/a.xml", part], ["word/b.xml", part]]);
}
