import { activity } from "../measurement";
import { Link } from "@tanstack/react-router";
import { useSubscription } from "../components/Subscription";
import { ArrowRight, Check, ExternalLink } from "lucide-react";
import { useEffect, useState } from "react";
import { z } from "zod";
import { customerRequest, startCustomerLogin } from "../customer-auth";
import { PageIntro, Panel } from "../components/ui";

export function SubscriptionScreen(){
  const {session,plan,status}=useSubscription();
  const [working,setWorking]=useState(false);
  const [message,setMessage]=useState("");
  const [accepted,setAccepted]=useState(false);
  const [returning,setReturning]=useState(()=>new URLSearchParams(location.search).get("retorno")==="1");
  const info=status.data;
  useEffect(()=>{
    if (!returning || !session || info?.access) return;
    let tries=0;
    const timer=setInterval(()=>{
      if (++tries>6) { clearInterval(timer);setReturning(false);return; }
      void status.refetch();
    },5500);
    return ()=>clearInterval(timer);
  },[returning,session,info?.access,status.refetch]);
  async function proceed(action:"signup"|"login"|"checkout"|"portal"){
    if(working)return;
    setWorking(true);setMessage("");
    try {
      if(action==="signup"||action==="login") return await startCustomerLogin({signup:action==="signup"});
      const payload=z.object({url:z.string().url()}).parse(await customerRequest("/v1/billing/"+action,{body:{},key:crypto.randomUUID()}));
      const target=new URL(payload.url);
      if(target.protocol!=="https:"||!["polar.sh","checkout.polar.sh","sandbox.polar.sh","sandbox-checkout.polar.sh"].includes(target.host)||target.username||target.password)throw new Error();
      if (action==="checkout") activity("checkout_redirect");
      location.assign(target.href);
    }catch(error){
      const code=error instanceof Error?error.message:"";
      setWorking(false);
      setMessage(code==="SUBSCRIPTION_EXISTS"?"Ya existe una suscripción. Gestiona tu pago desde Polar.":code==="CHECKOUT_PENDING"?"Hay un pago en curso. Espera dos minutos y verifica antes de reintentar.":"No se pudo confirmar la operación. Revisa el estado antes de intentarlo de nuevo.");
      if(session)void status.refetch();
    }
  }
  const end=info?.period_end ? new Date(info.period_end).toLocaleDateString("es-CO",{dateStyle:"long",timeZone:"America/Bogota"}) : "";
  return <>
    <PageIntro eyebrow="Traza · Suscripción" title="Del proceso publicado al seguimiento comercial" description="Encuentra compras públicas de Colombia, revisa la evidencia y coordina los próximos pasos con tu equipo."/>
    <div className="plan-columns">
      <section className="plan-offer">
        <h2>Traza para equipos</h2>
        <p><strong>US$99</strong> al mes por organización</p>
        <ul>{["Búsqueda de planes, procesos y contratos de SECOP II","Casos privados con evidencia, tareas y responsables","Listas de proveedores y revisión de empresas","Informes de casos en PDF y HTML","Acceso por roles y consulta del historial"].map(item=><li key={item}><Check size={17}/>{item}</li>)}</ul>
        <p>Adjunta documentos de hasta 10 MB por archivo. Solo los miembros autorizados de tu organización pueden revisar los documentos privados y descargar los informes del caso.</p>
        <p>Renovación mensual automática. Polar muestra los impuestos aplicables antes de confirmar el pago. Puedes cancelar la renovación en el portal de facturación.</p>
        <Link to="/customers">Explorar compras públicas <ArrowRight size={16}/></Link>
      </section>
      <Panel title={info?.access?"Tu organización":session?"Suscripción del espacio":"Empieza con tu cuenta"}>
        <div className="stack plan-actions">
          {plan.isLoading?<p role="status">Consultando disponibilidad…</p>:plan.isError?<button className="button button-secondary" onClick={()=>void plan.refetch()}>Volver a consultar el plan</button>:!plan.data?.enabled?<p>El registro de pago no está habilitado en este entorno. Puedes explorar las fuentes públicas.</p>:<>
            {!plan.data.payments && !info?.access ? <p role="status">La compra aún no está disponible. Puedes abrir tu espacio sin cargo y explorar las fuentes públicas. <Link to="/support">Contactar a soporte</Link></p> : null}
            {plan.data.sandbox?<p role="status">Pruebas de Polar · sin cargos reales</p>:null}
            {!session?<><p>Usa tu correo de trabajo en Google. Crear el espacio no genera un cobro. Solo pagarás si completas la compra en Polar.</p>
              <label className="plan-consent"><input type="checkbox" checked={accepted} onChange={e=>setAccepted(e.target.checked)}/><span>Acepto los <Link to="/terminos">términos</Link> y autorizo el tratamiento de mis datos según la <Link to="/privacidad">política de privacidad</Link>.</span></label>
              <button className="button button-primary" disabled={!accepted||working} onClick={()=>void proceed("signup")}>Crear mi espacio con Google</button>
              <button className="button button-secondary" disabled={working} onClick={()=>void proceed("login")}>Ya tengo una cuenta</button>
              <Link to="/cases">Entrar con una invitación</Link></>:session.token?<p>La suscripción se gestiona desde la cuenta de Google del titular. Cierra el acceso de operador para cambiar de cuenta.</p>:status.isLoading?<p>Verificando el estado en Polar…</p>:status.isError?<p role="alert">No pudimos comprobar el estado. No inicies otro pago hasta verificarlo.</p>:info?<><p>Organización <strong>{session.principal.tenant_id}</strong></p>
                {info.access?<><p role="status">{info.status==="managed"?"Acceso gestionado por el administrador.":info.canceling?"Renovación cancelada. Tienes acceso hasta el "+end+".":"Suscripción activa. Próxima renovación el "+end+"."}</p><Link className="button button-primary" to="/customers">Buscar oportunidades</Link><Link to="/team">Administrar mi equipo</Link></>:!info.owner?<p>El titular de la organización gestiona la suscripción.</p>:returning?<p role="status">Esperando confirmación de Polar. No vuelvas a pagar.</p>:<><p>Se conserva el acceso de lectura. Para guardar trabajo y añadir miembros, activa la suscripción de esta organización.</p>
                {info.status==="inactive"&&plan.data.payments?<button className="button button-primary" disabled={working} onClick={()=>void proceed("checkout")}>Suscribirme por US$99 al mes <ExternalLink size={16}/></button>:null}</>}
                {info.owner&&info.portal?<button className="button button-secondary" disabled={working} onClick={()=>void proceed("portal")}>Pagos, facturas y cancelación <ExternalLink size={16}/></button>:null}
              </>:null}
              {session&&!session.token?<button className="button button-secondary" disabled={status.isFetching||working} onClick={()=>void status.refetch()}>Actualizar estado</button>:null}
          </>}
          {message?<p role="alert">{message}</p>:null}
        </div>
      </Panel>
    </div>
    <section className="plan-fine"><h2>Alcance del servicio</h2>
      <p>Las búsquedas de SECOP II muestran hasta 10 páginas de 20 registros. Una página puede reutilizarse durante seis horas. No hay una cuota diaria de búsquedas. SECOP II puede limitar temporalmente las consultas.</p>
      <p>Desde un caso puedes registrar la decisión, generar el informe y adjuntar documentos en PDF, PNG o JPEG de hasta 10 MB por archivo. Traza analiza los archivos antes de permitir la descarga. Comparte las invitaciones con tu equipo mediante un enlace.</p>
      <p>La comparación de búsquedas se inicia manualmente. Las consultas dependen de la publicación y disponibilidad de las fuentes. El directorio empresarial tiene cobertura parcial. Las coincidencias no certifican identidad, solvencia ni cumplimiento. Confirma los plazos directamente en SECOP II.</p>
      <Link to="/terminos">Términos, cancelaciones y soporte</Link> · <Link to="/privacidad">Privacidad</Link></section>
  </>;
}
