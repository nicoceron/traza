/**
 * The service that says who people are, played by this computer. It follows the same published
 * protocol, so Traza runs exactly the code it runs in production, and it can also lie on purpose.
 */
import { createHash, createHmac, generateKeyPairSync, randomBytes, sign, type KeyObject } from "node:crypto";
import type { ServerResponse } from "node:http";
import { now } from "../support/clock.js";
import { json, listen, type Json } from "../support/server.js";

const base64 = (value: string | Buffer) => Buffer.from(value).toString("base64url");
export const token = () => randomBytes(24).toString("base64url");

export function page(response: ServerResponse, title: string, body: string) {
  response
    .writeHead(200, { "content-type": "text/html; charset=utf-8" })
    .end(`<!doctype html><html lang="es"><title>${title}</title><main><h1>${title}</h1>${body}</main></html>`);
}

const escape = (text: string) => text.replace(/[&<>"]/g, (sign) => `&#${sign.charCodeAt(0)};`);
const hidden = (fields: Record<string, string>) =>
  Object.entries(fields).map(([name, value]) => `<input type="hidden" name="${name}" value="${escape(value)}">`).join("");

export const CLIENT = { id: "traza-prueba", secret: `secreto-${token()}` };

interface Key {
  kid: string;
  private: KeyObject;
  public: Json;
}

function newKey(kid: string): Key {
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  return { kid, private: privateKey, public: { ...publicKey.export({ format: "jwk" }), kid, use: "sig", alg: "RS256" } };
}

/** What a dishonest or broken provider would do with the next person. */
export interface Lie {
  /** Changes what the statement says before it is signed. */
  claims?: Json;
  /** Replaces the header and signs as `signer` says. */
  header?: Json;
  signer?: "another key" | "nobody" | "public key as password";
  /** Changes the statement after it was signed. */
  after?: Json;
  /** Changes the address people come back to. */
  back?: (address: URL) => void;
}

export async function signInService() {
  let key = newKey("primera");
  const stranger = newKey("primera");
  const codes = new Map<string, { claims: Json; redirect: string; challenge: string }>();
  let lie: Lie = {};
  let answering = true;

  /** Writes a statement about someone, or a forged one. */
  function statement(claims: Json): string {
    const header = { alg: "RS256", kid: key.kid, typ: "JWT", ...lie.header };
    const said = `${base64(JSON.stringify(header))}.${base64(JSON.stringify({ ...claims, ...lie.claims }))}`;
    const signature = () => {
      if (lie.signer === "nobody") return Buffer.alloc(0);
      if (lie.signer === "public key as password") {
        return createHmac("sha256", JSON.stringify(key.public)).update(said).digest();
      }
      return sign("sha256", Buffer.from(said), lie.signer === "another key" ? stranger.private : key.private);
    };
    const [head, body] = said.split(".");
    const shown = lie.after ? base64(JSON.stringify({ ...claims, ...lie.claims, ...lie.after })) : body;
    return `${head}.${shown}.${base64(signature())}`;
  }

  const service = await listen(({ method, url, headers, body }, response) => {
    if (!answering) return response.writeHead(503).end();
    const form = new URLSearchParams(body);
    const asked = `${method} ${url.pathname}`;
    if (asked === "GET /.well-known/openid-configuration") {
      return json(response, 200, {
        issuer: service.origin,
        authorization_endpoint: `${service.origin}/entrar`,
        token_endpoint: `${service.origin}/token`,
        jwks_uri: `${service.origin}/claves`,
        response_types_supported: ["code"],
        subject_types_supported: ["public"],
        id_token_signing_alg_values_supported: ["RS256"],
        token_endpoint_auth_methods_supported: ["client_secret_basic"],
        code_challenge_methods_supported: ["S256"],
        authorization_response_iss_parameter_supported: true,
      });
    }
    if (asked === "GET /claves") return json(response, 200, { keys: [{ kty: "EC", kid: "otra" }, key.public] });
    if (asked === "GET /entrar") {
      const sent = Object.fromEntries(url.searchParams);
      const right =
        sent.client_id === CLIENT.id && sent.response_type === "code" && sent.code_challenge_method === "S256" &&
        sent.scope === "openid email profile" && sent.state && sent.nonce && sent.code_challenge;
      if (!right) return page(response, "Solicitud incorrecta", "");
      return page(
        response,
        "Tu cuenta de prueba",
        `<form method="post">${hidden(sent)}
          <label>Correo de la cuenta <input name="email" required></label>
          <label>Nombre de la cuenta <input name="name"></label>
          <button>Seguir</button> <button name="cancel" value="1" formnovalidate>Cancelar</button></form>`,
      );
    }
    if (asked === "POST /entrar") {
      const back = new URL(form.get("redirect_uri") ?? "");
      back.searchParams.set("state", form.get("state") ?? "");
      back.searchParams.set("iss", service.origin);
      if (form.get("cancel")) back.searchParams.set("error", "access_denied");
      else {
        const issued = Math.floor(now().getTime() / 1000);
        const email = form.get("email") ?? "";
        const code = token();
        const claims = {
          iss: service.origin,
          aud: CLIENT.id,
          sub: createHash("sha256").update(email.toLowerCase()).digest("hex").slice(0, 21),
          email,
          email_verified: true,
          name: form.get("name") || undefined,
          nonce: form.get("nonce"),
          iat: issued,
          exp: issued + 3600,
        };
        codes.set(code, {
          claims,
          redirect: form.get("redirect_uri") ?? "",
          challenge: form.get("code_challenge") ?? "",
        });
        back.searchParams.set("code", code);
      }
      lie.back?.(back);
      return response.writeHead(303, { location: back.href }).end();
    }
    if (asked === "POST /token") {
      const code = codes.get(form.get("code") ?? "");
      codes.delete(form.get("code") ?? "");
      const basic = `Basic ${Buffer.from(`${CLIENT.id}:${CLIENT.secret}`).toString("base64")}`;
      const verifier = createHash("sha256").update(form.get("code_verifier") ?? "").digest("base64url");
      if (headers.authorization !== basic) return json(response, 401, { error: "invalid_client" });
      if (!code || form.get("redirect_uri") !== code.redirect || verifier !== code.challenge) {
        return json(response, 400, { error: "invalid_grant" });
      }
      return json(response, 200, { access_token: token(), token_type: "Bearer", id_token: statement(code.claims) });
    }
    return response.writeHead(404).end();
  });

  return {
    ...service,
    /** The provider keeps lying until told otherwise. */
    lie: (next: Lie) => (lie = next),
    honest: () => (lie = {}),
    answers: (yes: boolean) => (answering = yes),
    /** Providers change their keys from time to time. */
    changeKey: () => (key = newKey(`otra-${token()}`)),
  };
}
