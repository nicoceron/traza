// Asks for the parts of the drawing: its tiles, its hexagons and which features were counted. The
// map would leave a hole where a part failed, as if nothing were there, so a failed part is asked
// again until it arrives or nobody needs it.

const PAUSE = 4000;

const pause = (signal) =>
  new Promise((done) => {
    const clock = setTimeout(done, PAUSE);
    signal.addEventListener("abort", () => (clearTimeout(clock), done()), { once: true });
  });

// What was found, or whether asking again is useless. With this header every refusal is written
// for a program and never as a page.
async function ask(address, read, signal) {
  const reply = await fetch(address, { signal, headers: { "x-traza": "map" } });
  if (reply.ok) return { found: await read(reply) };
  if (reply.status < 500) return { gone: reply.status !== 429 };
  return { gone: (await reply.json()).error.code.startsWith("CAPABILITY") };
}

// Counts the parts that are late and says if the layer is gone, calling `changed` every time.
export function parts(lib) {
  const state = { late: 0, gone: false, changed() {} };

  async function get(address, read, signal, needed = true) {
    let late = 0;
    const tell = (is) => {
      state.late += is - late;
      late = is;
      state.changed();
    };
    for (;;) {
      const { found, gone } = await ask(address, read, signal).catch(() => ({}));
      if (found || gone || signal.aborted) {
        state.gone ||= Boolean(gone && needed);
        tell(0);
        return found;
      }
      tell(1);
      await pause(signal);
    }
  }

  state.json = (address, signal) => get(address, (reply) => reply.json(), signal);
  // The drawing library asks here for addresses such as `layer://v1/geo/…`.
  const tiles = (needed) => async ({ url }, { signal }) => {
    const address = url.slice(url.indexOf(":/") + 2);
    return { data: await get(address, (reply) => reply.arrayBuffer(), signal, needed) };
  };
  lib.addProtocol("layer", tiles(true));
  lib.addProtocol("base", tiles(false));
  return state;
}
