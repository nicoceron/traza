import { api, publicReadOptions } from "./api";
import type { GeographyUnit, Page } from "./models";

export async function loadMunicipalities(parentGeographyId: string): Promise<Page<GeographyUnit>> {
  const items: GeographyUnit[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: Page<GeographyUnit> = await api.geographyList<Page<GeographyUnit>>(
      {
        schemes: ["DIVIPOLA"],
        levels: ["municipality"],
        parent_geography_id: parentGeographyId,
        limit: 100,
        ...(cursor ? { cursor } : {}),
      },
      publicReadOptions("public_territory_pilot"),
    );
    items.push(...page.items);
    cursor = page.next_cursor ?? null;
    pages += 1;
  } while (cursor && pages < 20);
  return { items, next_cursor: cursor };
}

