import { Link } from "@tanstack/react-router";
import { buyerChannelLabels, type BuyerChannel } from "../buyer-intent";
import { cellStatusLabels, cellTone, channelRow, evidenceClassLabels, relationLabels, resolutionLabels, reviewLabels, verdictLabels, type AnswerabilityCell, type IndustryMatch, type IndustryResolution, type MarketAnswerability, type SectorPack } from "../market-answerability";
import { Badge, CoverageNotice } from "./ui";

/** Each closed route opens the screen that answers that cell; nothing runs on navigation. */
export function AnswerabilityRoutes({ cell, here }: { cell: AnswerabilityCell; here?: "customers" }) {
  if (!cell.routes.length) return <span>Sin ruta: {cellStatusLabels[cell.status].toLowerCase()}.</span>;
  return <ul className="answerability-routes">{cell.routes.map(route => <li key={route}>{
    route === "customers_procurement" ? here === "customers" ? <span>En esta pantalla: una etapa SECOP por consulta.</span> : <Link to="/customers">Encontrar clientes · compras públicas</Link>
    : route === "published_consumer_builder" ? <ConsumerFamilyLinks families={cell.survey_families} />
    : route === "markets_territory_profile" ? <Link to="/markets" search={{ department: undefined, municipality: undefined }}>Perfil territorial en Mercados</Link>
    : route === "markets_sector_recipes" ? <Link to="/investigations" search={{ q: "", tab: "analysis" }}>Recetas sectoriales revisadas</Link>
    : route === "company_lookup" ? <Link to="/screening" search={{ q: "", entity: undefined, tab: "overview" }}>Buscar una empresa por nombre o NIT</Link>
    : <Link to="/scenarios" search={{}}>Escenario rotulado</Link>
  }</li>)}</ul>;
}

function ConsumerFamilyLinks({ families }: { families: AnswerabilityCell["survey_families"] }) {
  if (!families.length) return <Link to="/markets" search={{ department: undefined, municipality: undefined }}>Constructor de informes de consumo publicados</Link>;
  return <span>Constructor de consumo publicado: {families.map((family, index) => <span key={family}>{index ? " · " : ""}<Link to="/markets" search={{ department: undefined, municipality: undefined, consumer_family: family }} hash="consumo-publicado">{family}</Link></span>)}</span>;
}

export function AnswerabilityCells({ cells, here, caption }: { cells: AnswerabilityCell[]; here?: "customers"; caption: string }) {
  return <div className="table-scroll" role="region" aria-label={caption} tabIndex={0}><table className="data-table answerability-table"><caption className="sr-only">{caption}</caption>
    <thead><tr><th scope="col">Clase de evidencia</th><th scope="col">Estado</th><th scope="col">Qué se puede afirmar</th><th scope="col">Dónde se responde</th></tr></thead>
    <tbody>{cells.map(cell => <tr key={cell.evidence_class}><th scope="row">{evidenceClassLabels[cell.evidence_class]}</th><td><Badge tone={cellTone(cell.status)}>{cellStatusLabels[cell.status]}</Badge></td><td>{cell.statement}</td><td><AnswerabilityRoutes cell={cell} {...(here ? { here } : {})} /></td></tr>)}</tbody>
  </table></div>;
}

/** S43: per-channel answerability before any public query; procurement never stands in for another channel. */
export function ChannelAnswerability({ catalog, channel }: { catalog: MarketAnswerability; channel: BuyerChannel }) {
  const row = channelRow(catalog, channel);
  return <section className="stack" aria-label="Qué se puede responder por canal">
    <h3>Qué se puede responder para {buyerChannelLabels[channel].toLowerCase()}</h3>
    <p><Badge tone={row.verdict === "not_answerable_with_current_sources" ? "warning" : "info"}>{verdictLabels[row.verdict]}</Badge> {row.summary}</p>
    {row.reason ? <CoverageNotice>{row.reason}</CoverageNotice> : null}
    <AnswerabilityCells cells={row.cells} here="customers" caption={`Clases de evidencia para ${buyerChannelLabels[channel].toLowerCase()}`} />
    <details><summary>Comparar los tres canales</summary>
      <ul>{catalog.channels.map(item => <li key={item.buyer_channel}><strong>{buyerChannelLabels[item.buyer_channel]}</strong>: {verdictLabels[item.verdict]}. {item.summary}</li>)}</ul>
      <p>Las clases de evidencia son productos distintos y nunca se suman como una demanda total.</p>
    </details>
  </section>;
}

function MatchList({ title, items }: { title: string; items: IndustryMatch[] }) {
  if (!items.length) return null;
  return <div><h4>{title}</h4><ul>{items.map(item => <li key={item.relation_id}><strong>{item.target_label}</strong> · {item.target_scheme === "UNSPSC" ? `segmento ${item.target_code}` : item.target_code} · relación {relationLabels[item.relation]} · {reviewLabels[item.status]} · vía {item.via_level} {item.via_code}</li>)}</ul></div>;
}

/** The declared buyer industry's reviewed effects; a declaration never verifies membership. */
export function IndustryResolutionView({ resolution, packs, packsApply }: { resolution: IndustryResolution; packs?: SectorPack[]; packsApply: boolean }) {
  if (resolution.status !== "resolved") return <p><Badge tone="neutral">{resolutionLabels[resolution.status]}</Badge> {resolution.reason}</p>;
  const group = resolution.matches.filter(item => item.target_scheme === "DANE-PIB-ACTIVIDAD");
  const selected = resolution.matches.filter(item => item.selects_pack);
  const pendingPacks = resolution.matches.filter(item => item.target_scheme === "CPDI-PAQUETE-SECTORIAL" && !item.selects_pack);
  const unspsc = resolution.matches.filter(item => item.target_scheme === "UNSPSC");
  return <div className="stack industry-resolution">
    <p><Badge tone="info">{resolutionLabels.resolved}</Badge> {resolution.path.map(item => `${item.code} ${item.label}`).join(" › ")}</p>
    <p>{resolution.reason}</p>
    <MatchList title="Grupo de actividad del PIB departamental (contexto, no compras)" items={group} />
    {selected.length ? <div><h4>Paquete sectorial seleccionado por relación revisada</h4><ul>{selected.map(item => { const pack = packs?.find(value => value.code === item.target_code); return <li key={item.relation_id}><strong>{item.target_label}</strong> · relación {relationLabels[item.relation]}{pack ? <> · {pack.scope} {pack.limitations.join(" ")}</> : null}</li>; })}</ul>
      {packsApply ? <p>Aporta actividad sectorial observada; no compras ni intención de compra.</p> : <p>No aplica a este canal: la actividad sectorial no describe compras de entidades públicas ni de hogares.</p>}</div>
      : <p>Ningún paquete sectorial ejecutable tiene una relación revisada con esta clase.</p>}
    <MatchList title="Paquetes en hoja de ruta (pendientes de revisión, sin capacidad aprobada)" items={pendingPacks} />
    {unspsc.length ? <div><h4>Segmentos UNSPSC sugeridos · no aplicados</h4><p>Relación pendiente de revisión por dominio de actividad: no hay una correspondencia oficial CIIU-UNSPSC. No filtran la consulta pública ni indican qué compra este comprador.</p><MatchList title="Sugerencias" items={unspsc} /></div> : null}
    {!group.length ? <p>Sin grupo de actividad publicado en el PIB departamental para esta sección.</p> : null}
  </div>;
}
