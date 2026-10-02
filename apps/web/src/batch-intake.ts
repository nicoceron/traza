import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { readUtf8CsvFile } from "./tabular-intake";

export const batchFileSchema = z.strictObject({
  csv_text: z.string().min(1).max(128 * 1024),
  delimiter: z.enum([",", ";", "\t"]),
  has_header: z.boolean(),
  case_id_column: z.number().int().min(0).max(19).nullable(),
});
const rowSchema = z.strictObject({
  row_id: z.string(),
  case_id: z.string(),
  error: z.string().nullable(),
  duplicate_of: z.string().nullable(),
});
const previewSchema = z.strictObject({
  input_sha256: z.string().regex(/^[a-f0-9]{64}$/),
  file_bytes: z.number().int().min(1).max(128 * 1024),
  columns: z.array(z.strictObject({
    index: z.number().int().min(0).max(19),
    header: z.string(),
    samples: z.array(z.string()).max(3),
  })).max(20),
  case_id_column: z.number().int().min(0).max(19).nullable(),
  mapping_confirmed: z.boolean(),
  rows: z.array(rowSchema).max(100),
  blockers: z.array(z.string()),
});
export type BatchFile = z.infer<typeof batchFileSchema>;
export type BatchFilePreview = z.infer<typeof previewSchema>;
export type BatchFileSelection = {
  import_file: BatchFile;
  rows: { row_id: string; case_id: string }[];
};

export const readBatchFile = (file: Blob) => readUtf8CsvFile(file, 128 * 1024, "BATCH");
export async function previewBatchFile(token: string, input: BatchFile, signal?: AbortSignal) {
  const body = batchFileSchema.parse(input);
  const result = previewSchema.parse(await privateCaseRequest(
    token, "/v1/batches/import/preview", body, crypto.randomUUID(), signal,
  ));
  if (
    result.input_sha256 !== await canonicalHash(body) ||
    result.mapping_confirmed !== (body.case_id_column !== null) ||
    (body.case_id_column !== null && result.case_id_column !== body.case_id_column)
  ) throw new Error("BATCH_FILE_PREVIEW_MISMATCH");
  return result;
}
export const batchIntakeErrors: Record<string, string> = {
  BATCH_IMPORT_TOO_LARGE: "El archivo supera 128 KiB o 100 filas de datos.",
  BATCH_ENCODING_INVALID: "El archivo debe ser UTF-8 válido, sin controles ocultos ni texto direccional.",
  BATCH_CSV_INVALID: "El archivo no es un CSV válido. Revisa las comillas y el separador.",
  BATCH_IMPORT_SHAPE_INVALID: "Cada fila admite hasta 20 columnas y 1.000 caracteres por celda.",
  BATCH_IMPORT_EMPTY: "El archivo no contiene filas de datos.",
  BATCH_MAPPING_INVALID: "Selecciona una columna que exista en el archivo.",
  BATCH_MAPPING_REQUIRED: "Selecciona la columna que contiene el ID completo del caso.",
  BATCH_MAPPING_CONFIRMATION_REQUIRED: "Confirma explícitamente la columna de ID de caso.",
  BATCH_IMPORT_INVALID_ROWS: "Corrige todas las filas con errores antes de preparar el lote.",
  BATCH_ROW_WIDTH_INVALID: "El número de columnas no coincide con la cabecera.",
  BATCH_FORMULA_REJECTED: "La fila contiene una fórmula; no se interpreta ni se ejecuta.",
  BATCH_CELL_CONTROL_REJECTED: "La celda contiene tabulaciones o saltos de línea no admitidos.",
  BATCH_CASE_ID_INVALID: "No es un ID completo de caso. No se aceptan nombres, NIT ni fórmulas como identidad.",
  BATCH_FILE_PREVIEW_MISMATCH: "La vista previa no corresponde al archivo y la asignación actuales. Vuelve a validarlos.",
};
