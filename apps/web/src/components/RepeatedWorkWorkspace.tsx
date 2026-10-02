import { useEffect, useRef, useState } from "react";
import { z } from "zod";
import { privateCaseRequest } from "../private-cases";
import { canonicalJson } from "../opportunities";
import { type BatchFileSelection } from "../batch-intake";
import { usageAdmission } from "../usage";
import { BatchFileIntake } from "./BatchFileIntake";
import { BatchAdmission } from "./BatchAdmission";
import { defaultChangeFilters, readChangeInbox, type ChangeFilters } from "../change-inbox";
import { ChangeHistory } from "./ChangeHistory";
import {
  pageSchema as workflowPageSchema,
  type WorkSummary,
} from "../workflows";
import {
  batchRows,
  batchSchema,
  changeSchema,
  portfolioSchema,
  readBatchPreview,
  repeatLabels,
  repeatMutation,
  repeatPageSchema,
  repeatPending,
  repeatRead,
  repeatReconcile,
  usagePageSchema,
  watchSchema,
  type Batch,
  type BatchPreview,
  type Change,
  type Portfolio,
  type PortfolioMember,
  type RepeatScope,
  type RepeatedRecord,
  type Usage,
  type Watch,
} from "../repeated-work";
import {
  PrivateWorkspaceAccess,
  usePrivateWorkspace,
} from "./PrivateWorkspace";
import { EmptyState, Panel } from "./ui";
import { WorkField } from "./WorkFields";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";

type View = "portfolios" | "batches" | "watches" | "changes" | "usage";
const errorMessages: Record<string, string> = {
  REPEAT_RECONCILE_PENDING:
    "Hay una operación pendiente. Recupera su resultado antes de guardar una intención diferente.",
  REPEAT_OPERATION_NOT_FOUND:
    "La operación todavía no está confirmada. Conservamos la clave; puedes recuperar de nuevo o repetir el mismo guardado.",
  REPEAT_VERSION_CONFLICT:
    "El registro cambió. Recarga la versión actual antes de editar de nuevo.",
  BATCH_PREVIEW_CHANGED:
    "La evidencia cambió después de la vista previa. Valida las filas otra vez.",
  BATCH_PREVIEW_MISMATCH: "La respuesta no coincide con las filas solicitadas. Valida el alcance otra vez.",
  BATCH_ADMISSION_REQUIRED: "Consulta las cuotas y corrige los pendientes antes de confirmar este alcance.",
  BATCH_ROWS_LIMIT: "Incluye entre 1 y 100 IDs de caso, uno por línea.",
  BATCH_CASE_ID_INVALID:
    "Las filas deben contener IDs de caso completos. No se interpretan fórmulas ni nombres como identidades.",
  WATCH_SCOPE_INVALID:
    "Selecciona un caso de revisión con la misma versión de política guardada.",
  REPEATED_WORK_DISABLED:
    "El ejecutor no está disponible. La definición permanece guardada; esto no significa que se haya ejecutado.",
  REPEAT_LEASE_CONFLICT:
    "Otro proceso o una cancelación cambió esta ejecución. Recarga su estado conservado.",
};
const formatTime = (value: string | null) =>
  value ? new Date(value).toLocaleString("es-CO") : "Sin registro";
const can = (permissions: string[], permission: string) =>
  permissions.includes("*") || permissions.includes(permission);

export function RepeatedWorkWorkspace({
  initialTab = "portfolios",
  onOpenCase,
}: {
  initialTab?: View;
  onOpenCase?: (caseId: string) => void;
}) {
  const { session } = usePrivateWorkspace();
  return (
    <section className="stack">
      <PrivateWorkspaceAccess />
      {session ? (
        <ConnectedRepeatedWork
          key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt])}
          token={session.token}
          scope={{
            tenant: session.principal.tenant_id!,
            principal: session.principal.principal_id,
          }}
          permissions={session.principal.permissions}
          initialTab={initialTab}
          onOpenCase={onOpenCase}
        />
      ) : null}
    </section>
  );
}
function ConnectedRepeatedWork({
  token,
  scope,
  permissions,
  initialTab,
  onOpenCase,
}: {
  token: string;
  scope: RepeatScope;
  permissions: string[];
  initialTab: View;
  onOpenCase: ((caseId: string) => void) | undefined;
}) {
  const [tab, setTab] = useState<View>(initialTab);
  const [portfolios, setPortfolios] = useState<Portfolio[]>([]),
    [batches, setBatches] = useState<Batch[]>([]),
    [watches, setWatches] = useState<Watch[]>([]),
    [changes, setChanges] = useState<Change[]>([]),
    [usage, setUsage] = useState<Usage[]>([]);
  const [cursors, setCursors] = useState<Record<View, string | null>>({
    portfolios: null,
    batches: null,
    watches: null,
    changes: null,
    usage: null,
  });
  const [members, setMembers] = useState<string[]>([scope.principal]);
  const [cases, setCases] = useState<WorkSummary[]>([]),
    [caseCursor, setCaseCursor] = useState<string | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null),
    [portfolioTitle, setPortfolioTitle] = useState(""),
    [portfolioOwner, setPortfolioOwner] = useState(scope.principal),
    [portfolioMembers, setPortfolioMembers] = useState<PortfolioMember[]>([]);
  const [memberCase, setMemberCase] = useState(""),
    [relationship, setRelationship] = useState(""),
    [memberOwner, setMemberOwner] = useState(scope.principal),
    [memberTags, setMemberTags] = useState(""),
    [memberDue, setMemberDue] = useState("");
  const [batchTitle, setBatchTitle] = useState(""),
    [policy, setPolicy] = useState(""),
    [rowsText, setRowsText] = useState(""),
    [preview, setPreview] = useState<BatchPreview | null>(null),
    [batch, setBatch] = useState<Batch | null>(null);
  const [batchInputMode, setBatchInputMode] = useState<"manual" | "file">("manual");
  const [fileSelection, setFileSelection] = useState<BatchFileSelection | null>(null);
  const [admission, setAdmission] = useState<Awaited<ReturnType<typeof usageAdmission>> | null>(null);
  const [runAdmission, setRunAdmission] = useState<{ batchId: string; version: number; value: Awaited<ReturnType<typeof usageAdmission>> } | null>(null);
  const [watch, setWatch] = useState<Watch | null>(null),
    [watchTitle, setWatchTitle] = useState(""),
    [watchCase, setWatchCase] = useState(""),
    [watchOwner, setWatchOwner] = useState(scope.principal),
    [watchPolicy, setWatchPolicy] = useState(""),
    [intervalHours, setIntervalHours] = useState("24"),
    [freshnessHours, setFreshnessHours] = useState("48");
  const [change, setChange] = useState<Change | null>(null),
    [changeOwner, setChangeOwner] = useState(scope.principal),
    [receipt, setReceipt] = useState("");
  const [changeFilters, setChangeFilters] = useState<ChangeFilters>(defaultChangeFilters);
  const [draftChangeFilters, setDraftChangeFilters] = useState<ChangeFilters>(defaultChangeFilters);
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [pending, setPending] = useState(false),
    [loaded, setLoaded] = useState(false);
  const lock = useRef(false),
    generation = useRef(0);
  const writable = can(permissions, "case:write");
  const action = async (operation: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    const current = generation.current;
    try {
      await operation();
    } catch (failure) {
      if (generation.current === current) {
        const code =
          failure instanceof Error ? failure.message : "REPEAT_REQUEST_FAILED";
        setError(
          errorMessages[code] ??
            (/^[A-Z_0-9]+$/.test(code)
              ? code
              : "La respuesta no pudo verificarse. Recarga el estado o recupera la operación pendiente."),
        );
      }
    } finally {
      lock.current = false;
      if (generation.current === current) {
        setBusy(false);
        try {
          setPending(Boolean(repeatPending(scope)));
        } catch {
          setError(
            "No se puede leer la operación pendiente de este navegador.",
          );
        }
      }
    }
  };
  const load = async (view: View, after?: string, filters = changeFilters) => {
    const current = generation.current;
    const query = new URLSearchParams({
      limit: view === "usage" ? "50" : "20",
      ...(after ? { cursor: after } : {}),
    });
    let cursor: string | null = null;
    if (view === "portfolios") {
      const page = await repeatRead(
        token,
        scope,
        `/v1/portfolios?${query}`,
        repeatPageSchema(portfolioSchema),
      );
      setPortfolios((old) => (after ? [...old, ...page.items] : page.items));
      cursor = page.next_cursor;
    }
    if (view === "batches") {
      const page = await repeatRead(
        token,
        scope,
        `/v1/batches?${query}`,
        repeatPageSchema(batchSchema),
      );
      setBatches((old) => (after ? [...old, ...page.items] : page.items));
      cursor = page.next_cursor;
    }
    if (view === "watches") {
      const page = await repeatRead(
        token,
        scope,
        `/v1/watches?${query}`,
        repeatPageSchema(watchSchema),
      );
      setWatches((old) => (after ? [...old, ...page.items] : page.items));
      cursor = page.next_cursor;
    }
    if (view === "changes") {
      const page = await readChangeInbox(token, scope, filters, after);
      if (current !== generation.current) return;
      setChanges((old) => (after ? [...old, ...page.items] : page.items));
      setChangeFilters(filters);
      cursor = page.next_cursor;
    }
    if (view === "usage") {
      const page = await repeatRead(
        token,
        scope,
        `/v1/usage?${query}`,
        usagePageSchema,
      );
      setUsage((old) => (after ? [...old, ...page.items] : page.items));
      cursor = page.next_cursor;
    }
    setCursors((old) => ({ ...old, [view]: cursor }));
    setLoaded(true);
  };
  const loadCases = async (cursor?: string) => {
    const query = new URLSearchParams({
      kind: "relationship",
      limit: "50",
      ...(cursor ? { cursor } : {}),
    });
    const page = workflowPageSchema.parse(
      await privateCaseRequest(token, `/v1/workflows?${query}`),
    );
    setCases((old) => (cursor ? [...old, ...page.items] : page.items));
    setCaseCursor(page.next_cursor);
  };
  useEffect(() => {
    void action(async () => {
      const current = z
        .object({ items: z.array(z.object({ principal_id: z.string() })) })
        .parse(await privateCaseRequest(token, "/v1/workspace/members"));
      setMembers(current.items.map((item) => item.principal_id));
      await loadCases();
      await load(initialTab);
    });
    return () => {
      generation.current++;
    };
  }, []);
  const choosePortfolio = (value: Portfolio | null) => {
    setPortfolio(value);
    setPortfolioTitle(value?.title ?? "");
    setPortfolioOwner(value?.owner ?? scope.principal);
    setPortfolioMembers(structuredClone(value?.members ?? []));
  };
  const chooseWatch = (value: Watch | null) => {
    setWatch(value);
    setWatchTitle(value?.title ?? "");
    setWatchCase(value?.case_id ?? "");
    setWatchOwner(value?.owner ?? scope.principal);
    setWatchPolicy(value?.policy_version ?? "");
    setIntervalHours(String(value?.interval_hours ?? 24));
    setFreshnessHours(String(value?.freshness_hours ?? 48));
  };
  const chooseChange = (value: Change) => {
    setChange(value);
    setChangeOwner(value.owner);
    setReceipt(value.receipt ?? "");
  };
  const accept = (value: RepeatedRecord) => {
    if ("change_id" in value) {
      setTab("changes");
      chooseChange(value);
    } else if ("portfolio_id" in value) {
      setTab("portfolios");
      choosePortfolio(value);
    } else if ("batch_id" in value) {
      setTab("batches");
      setBatch(value);
    } else {
      setTab("watches");
      chooseWatch(value);
    }
  };
  const portfolioDirty = portfolio
    ? canonicalJson({
        title: portfolioTitle,
        owner: portfolioOwner,
        members: portfolioMembers,
      }) !==
      canonicalJson({
        title: portfolio.title,
        owner: portfolio.owner,
        members: portfolio.members,
      })
    : Boolean(portfolioTitle || portfolioMembers.length);
  const savePortfolio = async () => {
    const content = {
      title: portfolioTitle,
      owner: portfolioOwner,
      members: portfolioMembers,
    };
    const value = await repeatMutation(
      token,
      scope,
      portfolio ? `/v1/portfolios/${portfolio.portfolio_id}` : "/v1/portfolios",
      portfolio ? { expected_version: portfolio.version, content } : content,
      portfolioSchema,
    );
    choosePortfolio(value);
    await load("portfolios");
    setNotice("Portafolio guardado y leído de nuevo.");
  };
  const memberSelector = (
    label: string,
    value: string,
    changeValue: (value: string) => void,
  ) => (
    <label className="work-field">
      {label}
      <select
        value={value}
        onChange={(event) => changeValue(event.target.value)}
      >
        {members.map((member) => (
          <option value={member} key={member}>
            {member}
          </option>
        ))}
      </select>
    </label>
  );
  const caseSelector = (
    label: string,
    value: string,
    changeValue: (value: string) => void,
    disabled = false,
  ) => (
    <label className="work-field">
      {label}
      <select
        value={value}
        required
        disabled={disabled}
        onChange={(event) => changeValue(event.target.value)}
      >
        <option value="">Selecciona una revisión guardada</option>
        {value && !cases.some((item) => item.case_id === value) ? (
          <option value={value}>{value}</option>
        ) : null}
        {cases.map((item) => (
          <option key={item.case_id} value={item.case_id}>
            {item.title} · {item.case_id}
          </option>
        ))}
      </select>
    </label>
  );
  const viewCase = (id: string) =>
    onOpenCase ? (
      <button
        type="button"
        className="table-action"
        onClick={() => onOpenCase(id)}
      >
        Abrir revisión
      </button>
    ) : (
      <code>{id}</code>
    );
  const previewRows = async () => {
    setPreview(null); setAdmission(null);
    if (batchInputMode === "file" && !fileSelection) throw new Error("BATCH_ADMISSION_REQUIRED");
    const value = await readBatchPreview(token, {
      title: batchTitle, policy_version: policy,
      ...(batchInputMode === "file" ? fileSelection! : { rows: batchRows(rowsText) }),
    });
    setPreview(value);
    if (value.executable_items && !value.rows.some(row => row.error)) {
      setAdmission(await usageAdmission(token, value.executable_items, scope.tenant));
    }
  };
  const createBatch = async () => {
    if (!preview || !admission?.admitted || admission.units !== preview.executable_items) throw new Error("BATCH_ADMISSION_REQUIRED");
    const value = await repeatMutation(
      token,
      scope,
      "/v1/batches",
      { input: preview.input, preview_sha256: preview.preview_sha256 },
      batchSchema,
    );
    setBatch(value);
    setPreview(null);
    setAdmission(null);
    setFileSelection(null);
    setBatchInputMode("manual");
    setRowsText("");
    await load("batches");
    setNotice("Lote confirmado. Sus filas esperan una ejecución real.");
  };
  const batchCommand = async (command: "cancel" | "resume" | "execute") => {
    if (!batch) return;
    if (command === "execute") {
      if (runAdmission?.batchId !== batch.batch_id || runAdmission.version !== batch.version || !runAdmission.value.admitted) throw new Error("BATCH_ADMISSION_REQUIRED");
      const current = await usageAdmission(token, runAdmission.value.units, scope.tenant);
      setRunAdmission({ batchId: batch.batch_id, version: batch.version, value: current });
      if (!current.admitted) throw new Error("BATCH_ADMISSION_REQUIRED");
    }
    const path = `/v1/batches/${batch.batch_id}/${command}`;
    const value =
      command === "execute"
        ? await repeatMutation(token, scope, path, { expected_version: batch.version, max_items: runAdmission!.value.units }, batchSchema)
        : await repeatMutation(
            token,
            scope,
            path,
            { expected_version: batch.version },
            batchSchema,
          );
    if (value.tenant_id !== scope.tenant || value.batch_id !== batch.batch_id)
      throw new Error("REPEAT_SCOPE_MISMATCH");
    setBatch(value);
    setRunAdmission(null);
    await load("batches");
  };
  const watchContent = (enabled: boolean) => ({
    title: watchTitle,
    case_id: watchCase,
    owner: watchOwner,
    policy_version: watchPolicy,
    interval_hours: Number(intervalHours),
    freshness_hours: Number(freshnessHours),
    enabled,
  });
  const watchDirty = watch
    ? canonicalJson(watchContent(watch.enabled)) !==
      canonicalJson({
        title: watch.title,
        case_id: watch.case_id,
        owner: watch.owner,
        policy_version: watch.policy_version,
        interval_hours: watch.interval_hours,
        freshness_hours: watch.freshness_hours,
        enabled: watch.enabled,
      })
    : Boolean(watchTitle || watchCase || watchPolicy);
  const changeDirty = Boolean(
    change &&
    (receipt !== (change.receipt ?? "") || changeOwner !== change.owner),
  );
  const saveChange = async (state: "open" | "acknowledged") => {
    if (!change) return;
    const current = generation.current;
    const value = await repeatMutation(
      token,
      scope,
      `/v1/changes/${change.change_id}`,
      {
        expected_version: change.version,
        state,
        owner: changeOwner,
        receipt,
      },
      changeSchema,
      () => current === generation.current,
    );
    if (current !== generation.current) return;
    chooseChange(value);
    await load("changes");
  };
  const saveWatch = async () => {
    const content = watchContent(watch?.enabled ?? true);
    const value = await repeatMutation(
      token,
      scope,
      watch ? `/v1/watches/${watch.watch_id}` : "/v1/watches",
      watch ? { expected_version: watch.version, content } : content,
      watchSchema,
    );
    chooseWatch(value);
    await load("watches");
    setNotice(
      "Configuración guardada. La última ejecución satisfactoria y su vigencia indican la actividad real.",
    );
  };
  return (
    <>
      {pending ? (
        <Panel title="Operación pendiente">
          <p>
            Se conserva la clave de la operación para recuperar un guardado cuyo
            resultado no llegó al navegador.
          </p>
          <button
            className="button button-secondary"
            disabled={busy}
            onClick={() =>
              void action(async () => {
                accept(await repeatReconcile(token, scope));
                setNotice("Resultado recuperado y verificado.");
              })
            }
          >
            Recuperar operación
          </button>
        </Panel>
      ) : null}
      {error ? (
        <p className="work-message work-error" role="alert">
          {error}
        </p>
      ) : null}
      {notice ? (
        <p className="work-message" role="status">
          {notice}
        </p>
      ) : null}
      <Tabs
        value={tab}
        onValueChange={(value) => {
          if (!busy) {
            setTab(value as View);
            setLoaded(false);
            void action(() => load(value as View));
          }
        }}
      >
        <TabsList className="work-tabs" aria-label="Trabajo recurrente">
          <TabsTrigger value="portfolios">Portafolios</TabsTrigger>
          <TabsTrigger value="batches">Lotes</TabsTrigger>
          <TabsTrigger value="watches">Monitoreo</TabsTrigger>
          <TabsTrigger value="changes">Cambios</TabsTrigger>
          <TabsTrigger value="usage">Uso</TabsTrigger>
        </TabsList>
        <div className="action-row">
          <button
            className="button button-secondary"
            disabled={busy}
            onClick={() =>
              void action(async () => {
                await load(tab);
                if (batch && tab === "batches")
                  setBatch(
                    await repeatRead(
                      token,
                      scope,
                      `/v1/batches/${batch.batch_id}`,
                      batchSchema,
                    ),
                  );
                if (watch && tab === "watches" && !watchDirty)
                  chooseWatch(
                    await repeatRead(
                      token,
                      scope,
                      `/v1/watches/${watch.watch_id}`,
                      watchSchema,
                    ),
                  );
              })
            }
          >
            {busy ? "Consultando…" : "Actualizar estado"}
          </button>
          {cursors[tab] ? (
            <button
              className="button button-secondary"
              disabled={busy || (tab === "changes" && JSON.stringify(draftChangeFilters) !== JSON.stringify(changeFilters))}
              onClick={() => void action(() => load(tab, cursors[tab]!))}
            >
              Cargar siguientes
            </button>
          ) : null}
          {caseCursor ? (
            <button
              className="button button-secondary"
              disabled={busy}
              onClick={() => void action(() => loadCases(caseCursor))}
            >
              Cargar más casos disponibles
            </button>
          ) : null}
        </div>
        <TabsContent value="portfolios">
          <Panel
            title="Mis contrapartes"
            subtitle="La pertenencia, las etiquetas y las asignaciones son privadas del espacio."
          >
            {portfolios.length ? (
              <div className="work-list">
                {portfolios.map((value) => (
                  <button
                    className="work-list-item"
                    key={value.portfolio_id}
                    disabled={busy || portfolioDirty}
                    onClick={() => choosePortfolio(value)}
                  >
                    <span>
                      <strong>{value.title}</strong>
                      <small>
                        {value.members.length} revisiones · {value.owner} ·
                        versión {value.version}
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            ) : loaded ? (
              <EmptyState
                title="Sin portafolios"
                detail="Agrupa revisiones reales guardadas; ninguna empresa se agrega automáticamente."
              />
            ) : null}
            {writable ? (
              <button
                className="button button-secondary"
                disabled={busy}
                onClick={() => choosePortfolio(null)}
              >
                {portfolioDirty
                  ? "Descartar borrador y comenzar otro portafolio"
                  : "Nuevo portafolio"}
              </button>
            ) : null}
            {writable || portfolio ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void action(savePortfolio);
                }}
              >
                <fieldset disabled={busy || !writable} className="work-form">
                  <WorkField
                    label="Nombre del portafolio"
                    value={portfolioTitle}
                    onChange={setPortfolioTitle}
                    required
                  />
                  {memberSelector(
                    "Responsable del portafolio",
                    portfolioOwner,
                    setPortfolioOwner,
                  )}
                  <div className="work-wide table-scroll" role="region" aria-label="Relaciones incluidas en el portafolio" tabIndex={0}>
                    <table className="data-table">
                      <caption>
                        Relaciones incluidas · {portfolioMembers.length} de 100
                      </caption>
                      <thead>
                        <tr>
                          <th>Caso</th>
                          <th>Relación</th>
                          <th>Responsable</th>
                          <th>Etiquetas</th>
                          <th>Próxima revisión</th>
                          <th>Acción</th>
                        </tr>
                      </thead>
                      <tbody>
                        {portfolioMembers.map((member, index) => (
                          <tr key={member.case_id}>
                            <td>{viewCase(member.case_id)}</td>
                            <td>{member.relationship}</td>
                            <td>{member.owner}</td>
                            <td>{member.tags.join(", ") || "Sin etiquetas"}</td>
                            <td>{formatTime(member.next_review)}</td>
                            <td>
                              <button
                                className="table-action"
                                type="button"
                                onClick={() => {
                                  setMemberCase(member.case_id);
                                  setRelationship(member.relationship);
                                  setMemberOwner(member.owner);
                                  setMemberTags(member.tags.join(", "));
                                  setMemberDue(
                                    member.next_review
                                      ? member.next_review.slice(0, 16)
                                      : "",
                                  );
                                  setPortfolioMembers((old) =>
                                    old.filter((_, i) => i !== index),
                                  );
                                }}
                              >
                                Editar
                              </button>
                              <button
                                className="table-action"
                                type="button"
                                onClick={() =>
                                  setPortfolioMembers((old) =>
                                    old.filter((_, i) => i !== index),
                                  )
                                }
                              >
                                Quitar del portafolio
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <button
                    className="button button-primary"
                    type="submit"
                    disabled={Boolean(memberCase)}
                  >
                    Guardar portafolio
                  </button>
                </fieldset>
              </form>
            ) : null}
            {writable ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  if (
                    portfolioMembers.some(
                      (member) => member.case_id === memberCase,
                    )
                  ) {
                    setError("Este caso ya está incluido.");
                    return;
                  }
                  setPortfolioMembers((old) => [
                    ...old,
                    {
                      case_id: memberCase,
                      relationship: relationship.trim(),
                      owner: memberOwner,
                      tags: memberTags
                        .split(",")
                        .map((tag) => tag.trim())
                        .filter(Boolean),
                      next_review: memberDue
                        ? new Date(`${memberDue}Z`)
                            .toISOString()
                            .replace(".000Z", "Z")
                        : null,
                    },
                  ]);
                  setMemberCase("");
                  setRelationship("");
                  setMemberTags("");
                  setMemberDue("");
                }}
              >
                <fieldset
                  disabled={busy || portfolioMembers.length >= 100}
                  className="work-form"
                >
                  <legend>Añadir o editar relación</legend>
                  {caseSelector(
                    "Revisión de contraparte",
                    memberCase,
                    setMemberCase,
                  )}
                  <WorkField
                    label="Tipo de relación"
                    value={relationship}
                    onChange={setRelationship}
                    required
                  />
                  {memberSelector(
                    "Responsable de la relación",
                    memberOwner,
                    setMemberOwner,
                  )}
                  <WorkField
                    label="Etiquetas, separadas por comas"
                    value={memberTags}
                    onChange={setMemberTags}
                  />
                  <WorkField
                    label="Próxima revisión (UTC)"
                    value={memberDue}
                    onChange={setMemberDue}
                    type="datetime-local"
                  />
                  <button className="button button-secondary">
                    Añadir al borrador
                  </button>
                </fieldset>
              </form>
            ) : null}
          </Panel>
        </TabsContent>
        <TabsContent value="batches">
          <Panel
            title="Preparar un lote"
            subtitle="Una fila corresponde a un caso ya seleccionado. La vista previa conserva la numeración original."
          >
            {writable ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void action(previewRows);
                }}
              >
                <fieldset disabled={busy} className="work-form">
                  <WorkField
                    label="Nombre del lote"
                    value={batchTitle}
                    required
                    onChange={(value) => {
                      setBatchTitle(value);
                      setPreview(null);
                    }}
                  />
                  <WorkField
                    label="Versión de política de los casos"
                    value={policy}
                    required
                    onChange={(value) => {
                      setPolicy(value);
                      setPreview(null);
                    }}
                  />
                  <label className="work-field">Preparar filas desde<select value={batchInputMode} onChange={event => { setBatchInputMode(event.target.value as "manual" | "file"); setFileSelection(null); setPreview(null); setAdmission(null); }}><option value="manual">IDs de caso escritos o pegados</option><option value="file">Archivo CSV con asignación de columna</option></select></label>
                  {batchInputMode === "manual" ? <label className="work-field work-wide">
                    IDs de caso, uno por línea
                    <textarea
                      rows={6}
                      maxLength={17000}
                      value={rowsText}
                      required
                      onChange={(event) => {
                        setRowsText(event.target.value);
                        setPreview(null);
                      }}
                    />
                  </label> : <BatchFileIntake token={token} disabled={busy} onChange={selection => { setFileSelection(selection); setPreview(null); setAdmission(null); }} />}
                  <button className="button button-primary" disabled={batchInputMode === "file" && !fileSelection}>
                    Validar y ver alcance
                  </button>
                </fieldset>
              </form>
            ) : null}
            {preview ? (
              <>
                <p>
                  {preview.executable_items} revisiones independientes · hasta{" "}
                  {preview.maximum_source_calls} consultas de fuente, incluidos
                  los intentos limitados de recuperación. No se autorizan
                  proveedores de pago.
                </p>
                {admission ? <BatchAdmission value={admission} /> : <p role="status">Las cuotas todavía no están verificadas para este alcance. Corrige los errores o vuelve a validar antes de confirmar.</p>}
                <div className="table-scroll">
                  <table className="data-table">
                    <caption>
                      Vista previa; todavía no se ejecutó ninguna fila
                    </caption>
                    <thead>
                      <tr>
                        <th>Fila original</th>
                        <th>Caso y revisión</th>
                        <th>Identidades de fuente</th>
                        <th>Validación</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.rows.map((row) => (
                        <tr key={row.row_id}>
                          <td>{row.row_id}</td>
                          <td>
                            {row.case_id} ·{" "}
                            {row.case_revision ?? "Sin revisión"}
                          </td>
                          <td>
                            {row.source_identities.join(", ") ||
                              "Sin evidencia"}
                          </td>
                          <td>
                            {row.error ??
                              (row.duplicate_of
                                ? `Mismo caso que fila ${row.duplicate_of}`
                                : "Válida")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <button
                  className="button button-primary"
                  disabled={
                    busy || !admission?.admitted || preview.rows.some((row) => row.error !== null)
                  }
                  onClick={() => void action(createBatch)}
                >
                  Confirmar este alcance
                </button>
              </>
            ) : null}
          </Panel>
          <Panel title="Lotes conservados">
            {batches.length ? (
              <div className="work-list">
                {batches.map((value) => (
                  <button
                    className="work-list-item"
                    disabled={busy}
                    key={value.batch_id}
                    onClick={() => setBatch(value)}
                  >
                    <span>
                      <strong>{value.title}</strong>
                      <small>
                        {repeatLabels[value.state]} ·{" "}
                        {
                          value.items.filter(
                            (item) => item.state === "succeeded",
                          ).length
                        }{" "}
                        filas completadas de{" "}
                        {
                          value.items.filter(
                            (item) => item.state !== "duplicate",
                          ).length
                        }
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            ) : loaded ? (
              <EmptyState
                title="Sin lotes"
                detail="La ejecución comienza después de validar y confirmar filas reales."
              />
            ) : null}
            {batch ? (
              <>
                <h3>{batch.title}</h3>
                <p>
                  {repeatLabels[batch.state]} · versión {batch.version} ·{" "}
                  {formatTime(batch.updated_at)}
                </p>
                <div className="action-row">
                  {writable ? (
                    <>
                      <button
                        className="button button-primary"
                        disabled={
                          busy || !["queued", "running"].includes(batch.state)
                        }
                        onClick={() => void action(async () => {
                          const units = Math.min(10, batch.items.filter(item => item.state === "pending" || item.state === "running").length);
                          if (!units) throw new Error("BATCH_ADMISSION_REQUIRED");
                          setRunAdmission({ batchId: batch.batch_id, version: batch.version, value: await usageAdmission(token, units, scope.tenant) });
                        })}
                      >
                        Consultar cuotas para hasta 10 filas
                      </button>
                      <button
                        className="button button-secondary"
                        disabled={
                          busy || !["queued", "running"].includes(batch.state)
                        }
                        onClick={() =>
                          void action(() => batchCommand("cancel"))
                        }
                      >
                        Cancelar pendientes
                      </button>
                      <button
                        className="button button-secondary"
                        disabled={
                          busy ||
                          !["partial", "cancelled"].includes(batch.state)
                        }
                        onClick={() =>
                          void action(() => batchCommand("resume"))
                        }
                      >
                        Reanudar fallidas y canceladas
                      </button>
                    </>
                  ) : null}
                </div>
                {runAdmission?.batchId === batch.batch_id && runAdmission.version === batch.version ? <>
                  <BatchAdmission value={runAdmission.value} />
                  <button type="button" className="button button-primary" disabled={busy || !runAdmission.value.admitted || !["queued", "running"].includes(batch.state)} onClick={() => void action(() => batchCommand("execute"))}>Confirmar y procesar hasta {runAdmission.value.units} filas</button>
                </> : null}
                <div className="table-scroll">
                  <table className="data-table">
                    <caption>
                      Estado persistido por fila; una falla no borra las
                      completadas
                    </caption>
                    <thead>
                      <tr>
                        <th>Fila</th>
                        <th>Caso</th>
                        <th>Estado</th>
                        <th>Intentos</th>
                        <th>Resultado</th>
                      </tr>
                    </thead>
                    <tbody>
                      {batch.items.map((item) => (
                        <tr key={item.row_id}>
                          <td>{item.row_id}</td>
                          <td>{viewCase(item.case_id)}</td>
                          <td>
                            {repeatLabels[item.state]}
                            {item.duplicate_of
                              ? ` · fila ${item.duplicate_of}`
                              : ""}
                          </td>
                          <td>{item.attempts}</td>
                          <td>
                            {item.error_code ??
                              (item.result_revision
                                ? `Revisión ${item.result_revision}`
                                : "Sin resultado")}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : null}
          </Panel>
        </TabsContent>
        <TabsContent value="watches">
          <Panel
            title="Monitoreo"
            subtitle="Guardar una frecuencia no demuestra actividad. Aquí se muestran las ejecuciones y revisiones de fuente reales."
          >
            {watches.length ? (
              <div className="work-list">
                {watches.map((value) => (
                  <button
                    className="work-list-item"
                    key={value.watch_id}
                    disabled={busy || watchDirty}
                    onClick={() => chooseWatch(value)}
                  >
                    <span>
                      <strong>{value.title}</strong>
                      <small>
                        {repeatLabels[value.activity]} · próxima ejecución{" "}
                        {formatTime(value.next_due)}
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            ) : loaded ? (
              <EmptyState
                title="Sin monitoreos"
                detail="Define una revisión de relación, responsable, política y frecuencia."
              />
            ) : null}
            {writable ? (
              <button
                className="button button-secondary"
                disabled={busy}
                onClick={() => chooseWatch(null)}
              >
                {watchDirty
                  ? "Descartar borrador y crear monitoreo"
                  : "Nuevo monitoreo"}
              </button>
            ) : null}
            {writable || watch ? (
              <form
                onSubmit={(event) => {
                  event.preventDefault();
                  void action(saveWatch);
                }}
              >
                <fieldset disabled={busy || !writable} className="work-form">
                  <WorkField
                    label="Nombre del monitoreo"
                    value={watchTitle}
                    onChange={setWatchTitle}
                    required
                  />
                  {caseSelector(
                    "Caso a revisar",
                    watchCase,
                    setWatchCase,
                    Boolean(watch),
                  )}
                  {memberSelector("Responsable", watchOwner, setWatchOwner)}
                  <WorkField
                    label="Versión de política guardada"
                    value={watchPolicy}
                    onChange={setWatchPolicy}
                    required
                  />
                  <label className="work-field">
                    Frecuencia, horas
                    <input
                      type="number"
                      min={1}
                      max={8760}
                      step={1}
                      value={intervalHours}
                      required
                      onChange={(event) => setIntervalHours(event.target.value)}
                    />
                  </label>
                  <label className="work-field">
                    Vigencia máxima, horas
                    <input
                      type="number"
                      min={1}
                      max={8760}
                      step={1}
                      value={freshnessHours}
                      required
                      onChange={(event) =>
                        setFreshnessHours(event.target.value)
                      }
                    />
                  </label>
                  <button className="button button-primary">
                    Guardar monitoreo
                  </button>
                </fieldset>
              </form>
            ) : null}
            {watch ? (
              <>
                <p>
                  Estado: {repeatLabels[watch.activity]} · último intento{" "}
                  {formatTime(watch.last_attempt)} · último éxito{" "}
                  {formatTime(watch.last_success)} · próxima fecha{" "}
                  {formatTime(watch.next_due)}
                </p>
                {watch.last_error ? (
                  <p role="status">
                    La última comprobación no se completó: {watch.last_error}.
                    No equivale a un hallazgo adverso.
                  </p>
                ) : null}
                <dl>
                  {Object.entries(watch.source_revisions).map(
                    ([source, revision]) => (
                      <div key={source}>
                        <dt>{source}</dt>
                        <dd>{revision}</dd>
                      </div>
                    ),
                  )}
                </dl>
                {writable ? (
                  <div className="action-row">
                    <button
                      className="button button-primary"
                      disabled={
                        busy ||
                        !watch.enabled ||
                        watchDirty ||
                        Date.parse(watch.next_due) > Date.now()
                      }
                      onClick={() =>
                        void action(async () => {
                          const value = watchSchema.parse(
                            await privateCaseRequest(
                              token,
                              `/v1/watches/${watch.watch_id}/execute`,
                              {},
                              crypto.randomUUID(),
                            ),
                          );
                          if (
                            value.tenant_id !== scope.tenant ||
                            value.watch_id !== watch.watch_id
                          )
                            throw new Error("REPEAT_SCOPE_MISMATCH");
                          chooseWatch(value);
                          await load("watches");
                        })
                      }
                    >
                      Ejecutar revisión vencida
                    </button>
                    <button
                      className="button button-secondary"
                      disabled={busy || watchDirty}
                      onClick={() =>
                        void action(async () => {
                          const {
                            title,
                            case_id,
                            owner,
                            policy_version,
                            interval_hours,
                            freshness_hours,
                            enabled,
                          } = watch;
                          const value = await repeatMutation(
                            token,
                            scope,
                            `/v1/watches/${watch.watch_id}`,
                            {
                              expected_version: watch.version,
                              content: {
                                title,
                                case_id,
                                owner,
                                policy_version,
                                interval_hours,
                                freshness_hours,
                                enabled: !enabled,
                              },
                            },
                            watchSchema,
                          );
                          chooseWatch(value);
                          await load("watches");
                        })
                      }
                    >
                      {watch.enabled ? "Pausar monitoreo" : "Activar monitoreo"}
                    </button>
                  </div>
                ) : null}
              </>
            ) : null}
          </Panel>
        </TabsContent>
        <TabsContent value="changes">
          <Panel
            title="Cambios que requieren revisión"
            subtitle="Las ausencias parciales, fallas de fuente y cambios de alcance no prueban una eliminación."
          >
            <form className="work-form" onSubmit={event => { event.preventDefault(); void action(async () => { await load("changes", undefined, draftChangeFilters); setChange(null); }); }}>
              <fieldset disabled={busy || changeDirty}>
                <label>Estado<select value={draftChangeFilters.state} onChange={event => setDraftChangeFilters(value => ({ ...value, state: event.target.value as ChangeFilters["state"] }))}><option value="open">Sin reconocer</option><option value="acknowledged">Reconocidos</option><option value="all">Todos</option></select></label>
                <label>Responsable (vacío: todos)<input value={draftChangeFilters.owner} maxLength={160} onChange={event => setDraftChangeFilters(value => ({ ...value, owner: event.target.value.trim() }))} /></label>
                <label>Identificador de caso (vacío: todos)<input value={draftChangeFilters.case_id} maxLength={160} onChange={event => setDraftChangeFilters(value => ({ ...value, case_id: event.target.value.trim() }))} /></label>
                <button className="button button-secondary">Aplicar filtros de cambios</button>
              </fieldset>
            </form>
            <p>Orden de actividad conservada, más reciente primero. Cada consulta conserva su corte mientras cargas páginas. Actualiza el estado para incluir actividad nueva; al abrir un cambio se consulta su versión actual.</p>
            {changes.length ? (
              <div className="work-list">
                {changes.map((value) => (
                  <button
                    className="work-list-item"
                    key={value.change_id}
                    disabled={busy || changeDirty}
                    onClick={() => void action(async () => {
                      const current = generation.current;
                      const fresh = await repeatRead(token, scope, `/v1/changes/${value.change_id}`, changeSchema);
                      if (current === generation.current) chooseChange(fresh);
                    })}
                  >
                    <span>
                      <strong>
                        {repeatLabels[value.kind]} · {value.case_id}
                      </strong>
                      <small>
                        {repeatLabels[value.state]} · {value.owner} ·{" "}
                        {formatTime(value.created_at)}
                      </small>
                    </span>
                  </button>
                ))}
              </div>
            ) : loaded ? (
              <EmptyState
                title="Sin cambios para estos filtros"
                detail="No hay cambios que coincidan con esta consulta. Prueba otros filtros o actualiza el estado para incluir actividad nueva."
              />
            ) : null}
            {change ? (
              <>
                <p>
                  {viewCase(change.case_id)} · revisiones{" "}
                  {change.before.case_revision} → {change.after.case_revision}
                </p>
                <div className="table-scroll">
                  <table className="data-table">
                    <caption>Comparación conservada</caption>
                    <thead>
                      <tr>
                        <th>Tipo</th>
                        <th>Identidades de registro</th>
                      </tr>
                    </thead>
                    <tbody>
                      {[
                        ["Agregados", change.added],
                        ["Modificados", change.changed],
                        [
                          "Retirados en cobertura comparable completa",
                          change.removed,
                        ],
                        ["Ausencia o alcance desconocido", change.unknown],
                      ].map(([label, values]) => (
                        <tr key={label as string}>
                          <th>{label}</th>
                          <td>
                            {(values as string[]).join(", ") || "Ninguno"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <details>
                  <summary>
                    Revisiones de fuente y evidencia de comparación
                  </summary>
                  <pre className="work-json">
                    {JSON.stringify(
                      { before: change.before, after: change.after },
                      null,
                      2,
                    )}
                  </pre>
                </details>
                <p>
                  {change.acknowledged_by
                    ? `Reconocido por ${change.acknowledged_by} · ${formatTime(change.acknowledged_at)}`
                    : "Pendiente de revisión"}
                </p>
                <form
                  onSubmit={(event) => {
                    event.preventDefault();
                    void action(() =>
                      saveChange(
                        change.state === "open" ? "acknowledged" : "open",
                      ),
                    );
                  }}
                >
                  <fieldset className="work-form" disabled={busy || !writable}>
                    {changeDirty ? (
                      <button
                        type="button"
                        className="button button-secondary"
                        onClick={() => chooseChange(change)}
                      >
                        Descartar edición del cambio
                      </button>
                    ) : null}
                    {memberSelector("Asignar a", changeOwner, setChangeOwner)}
                    <WorkField
                      label="Constancia de revisión o motivo de reapertura"
                      value={receipt}
                      onChange={setReceipt}
                      multiline
                      required
                    />
                    <button
                      type="button"
                      className="button button-secondary"
                      disabled={!receipt.trim()}
                      onClick={() =>
                        void action(() => saveChange(change.state))
                      }
                    >
                      Guardar asignación y constancia
                    </button>
                    <button className="button button-primary">
                      {change.state === "open"
                        ? "Reconocer cambio"
                        : "Reabrir cambio"}
                    </button>
                  </fieldset>
                </form>
                <ChangeHistory key={`${change.change_id}:${change.version}`} token={token} scope={scope} changeId={change.change_id} caseId={change.case_id} />
              </>
            ) : null}
          </Panel>
        </TabsContent>
        <TabsContent value="usage">
          <Panel
            title="Uso registrado"
            subtitle="Las revisiones aceptadas cuentan una vez. Reutilización compartida, fallas, cancelaciones y resultados parciales consumen cero unidades."
          >
            <p>
              Las consultas de fuente completadas cuentan refrescos de una
              fuente; una fuente puede requerir varios archivos o intentos HTTP.
              No se infiere una factura ni un precio de proveedor.
            </p>
            {usage.length ? (
              <div className="table-scroll">
                <table className="data-table">
                  <caption>
                    Trabajo conservado; proveedores de pago deshabilitados
                  </caption>
                  <thead>
                    <tr>
                      <th>Caso</th>
                      <th>Fecha</th>
                      <th>Unidades</th>
                      <th>Reutilización</th>
                      <th>Consultas de fuente completadas</th>
                      <th>Costo externo registrado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {usage.map((item) => (
                      <tr key={item.operation_key}>
                        <td>
                          {viewCase(item.case_id)} · revisión{" "}
                          {item.case_revision}
                        </td>
                        <td>{formatTime(item.completed_at)}</td>
                        <td>{item.units}</td>
                        <td>{item.shared_reuse ? "Sí" : "No"}</td>
                        <td>{item.source_calls}</td>
                        <td>
                          {item.source_cost} {item.cost_currency}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : loaded ? (
              <EmptyState
                title="Sin uso registrado"
                detail="Crear una definición no consume una revisión completada."
              />
            ) : null}
          </Panel>
        </TabsContent>
      </Tabs>
    </>
  );
}
