"use strict";
const { createConnection } = require("node:net");

// A successful mutation must reach storage before the browser sees success.
// A failed barrier leaves the existing idempotency/reconciliation path intact.
module.exports = async function checkpoint() {
  const socket = process.env.TRAZA_CHECKPOINT_SOCKET;
  if (!socket) return;
  await new Promise((resolve, reject) => {
    const client = createConnection(socket);
    let reply = "";
    client.setTimeout(25000, () =>
      client.destroy(new Error("CHECKPOINT_TIMEOUT")),
    );
    client.setEncoding("ascii");
    client.on("data", (chunk) => {
      reply += chunk;
    });
    client.once("error", reject);
    client.once("end", () =>
      reply === "OK" ? resolve() : reject(new Error("CHECKPOINT_FAILED")),
    );
  });
};
