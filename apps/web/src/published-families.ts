/** The closed published-consumer survey families; shared by routes without loading the builder. */
export const publishedFamilies = ["ECC", "ENUT", "ENLEC", "ENPH", "ENTIC Hogares", "ECV", "EGIT", "EMICRON", "Multipurpose"] as const;
export type PublishedFamily = typeof publishedFamilies[number];
export const isPublishedFamily = (value: unknown): value is PublishedFamily => typeof value === "string" && (publishedFamilies as readonly string[]).includes(value);
