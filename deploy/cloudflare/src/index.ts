import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  TRAZA_CONTAINER: DurableObjectNamespace<TrazaContainer>;
}

export class TrazaContainer extends Container<Env> {
  defaultPort = 3000;
  sleepAfter = "10m";
  enableInternet = true;

  override async fetch(request: Request): Promise<Response> {
    const state = await this.getState();
    if (state.status !== "healthy") {
      await this.startAndWaitForPorts(3000, {
        abort: request.signal,
        portReadyTimeoutMS: 60_000,
        instanceGetTimeoutMS: 30_000,
      });
    }
    return super.fetch(request);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const container = getContainer(env.TRAZA_CONTAINER, "demo-v1");
    return container.fetch(request);
  },
};
