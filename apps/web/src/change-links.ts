const identifier = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/;
export const changeRoutePath = "/w/$workspaceId/changes/$changeId" as const;
export function validChangeAddress(workspaceId: string, changeId: string) {
  return identifier.test(workspaceId) && identifier.test(changeId);
}
export function changeLink(workspaceId: string, changeId: string) {
  return { to: changeRoutePath, params: { workspaceId, changeId } };
}
