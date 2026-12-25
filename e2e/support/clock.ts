/**
 * The made-up data is of one day. The program and the tests live in it whenever they run, so what
 * was true when a test was written stays true.
 */
const DAY = 86_400_000;
const TODAY = Date.parse("2026-12-25T00:00:00-05:00");
/** Days since then. The program reads the same name when it opens. */
process.env.TRAZA_DAYS_BACK ??= String(Math.max(0, Math.floor((Date.now() - TODAY) / DAY)));
const BACK = Number(process.env.TRAZA_DAYS_BACK);

/** Goes to some days after that one. A program that is open stays where it was. */
export const go = (days: number) => void (process.env.TRAZA_DAYS_BACK = String(BACK - days));

/** This moment, or one some days from it, as the program sees it. */
export const now = (days = 0) => new Date(Date.now() + (days - Number(process.env.TRAZA_DAYS_BACK)) * DAY);

/** A calendar date in Colombia, as a date field writes it. */
export const day = (days = 0) => now(days).toLocaleDateString("en-CA", { timeZone: "America/Bogota" });
