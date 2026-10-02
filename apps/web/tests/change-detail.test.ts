import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { ChangeDetailAccess } from "../src/screens/ChangeDetailScreen";
import { ChangeReadFailure } from "../src/components/ChangeDetailWorkspace";
import { PrivateRequestError } from "../src/private-cases";

const access = vi.hoisted(() => ({ session: null as null | { token: string; principal: { tenant_id: string; principal_id: string; permissions: string[] } } }));
vi.mock("@tanstack/react-router", () => ({ getRouteApi: () => ({}), Link: ({ children }: { children: unknown }) => children }));
vi.mock("../src/components/PrivateWorkspace", () => ({ usePrivateWorkspace: () => access, PrivateWorkspaceAccess: () => "Private sign-in control" }));
afterEach(() => { access.session = null; });
const render = (workspaceId = "tenant-a", changeId = "change-one") => renderToStaticMarkup(createElement(ChangeDetailAccess, { workspaceId, changeId }));
it("keeps direct addresses private until the matching workspace signs in", () => {
  expect(render()).toContain("Inicia sesión para abrir este cambio");
  access.session = { token: "isolated", principal: { tenant_id: "tenant-b", principal_id: "actor-b", permissions: ["*"] } };
  expect(render()).toContain("No se consultó el cambio con la sesión actual");
  expect(render()).not.toContain("Verificando el cambio");
});
it("rejects invalid route identifiers before rendering a private loader", () => {
  expect(render("tenant-a", "<script>")).toContain("Dirección de cambio no válida");
});
it.each([404, 403, 401, 503])("distinguishes access and service failure %s without inventing an empty inbox", status => {
  const html = renderToStaticMarkup(createElement(ChangeReadFailure, { error: new PrivateRequestError("PRIVATE_TEST", status), retry() {} }));
  expect(html).toContain(status === 404 ? "Cambio no disponible" : status === 403 ? "No se muestra contenido conservado" : status === 401 ? "Vuelve a iniciar sesión" : "Un fallo de conexión o integridad no significa que no exista");
  expect(html).not.toContain("Sin cambios");
  expect(html).toContain("Volver a consultar el cambio");
});
