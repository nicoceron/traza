import { Link } from "@tanstack/react-router";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { customerRequest } from "../customer-auth";
import { usePrivateWorkspace } from "./PrivateWorkspace";

const planSchema = z.object({enabled:z.boolean(),payments:z.boolean(),sandbox:z.boolean(),price:z.literal(9900),currency:z.literal("usd"),interval:z.literal("month")});
const statusSchema = z.object({status:z.enum(["managed","active","inactive","payment_required"]),access:z.boolean(),owner:z.boolean(),portal:z.boolean().optional(),period_end:z.string().nullable().optional(),canceling:z.boolean().optional()});
export function useSubscription() {
  const {session} = usePrivateWorkspace();
  const plan = useQuery({queryKey:["public-plan"], queryFn:async()=>planSchema.parse(await customerRequest("/v1/auth/plan")),staleTime:60000,refetchInterval:60000,retry:1});
  const status = useQuery({
    queryKey:["subscription",session?.principal.tenant_id,session?.principal.principal_id,session?.expiresAt],
    enabled:!!session && !session.token && plan.data?.enabled===true, gcTime:0, retry:1,
    queryFn:async()=>statusSchema.parse(await customerRequest("/v1/billing/status")),
    refetchInterval:60000,
  });
  const canEdit = !!session && (!!session.token || plan.data?.enabled === false ||
    (status.data?.access === true && !status.isError));
  return {session,plan,status,canEdit};
}

export function AccountNotice() {
  const {session,plan,status}=useSubscription();
  if (!session || session.token || !plan.data?.enabled || status.data?.access) return null;
  if (!status.data && !status.isError) return null;
  return <div className="plan-notice" role="status">
    {status.isError ? "No se pudo verificar la suscripción." : "Espacio de solo lectura. Activa la suscripción para guardar cambios."}
    <Link to="/suscripcion">Ver suscripción</Link>
  </div>;
}

