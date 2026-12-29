"use strict";
const fs = require("node:fs");
const { createHash } = require("node:crypto");
const hash = (value) => createHash("sha256").update(value, "utf8").digest("hex");
function failure(error) {
  const msg = String(error.message);
  const dependency = /Cannot find (?:module|package) ['"]([@a-zA-Z0-9_.\/-]+)/.exec(msg);
  if (dependency) return { error: "dependency", module: dependency[1] };
  return { error: ["TypeError", "RangeError", "SyntaxError", "Error", "ReferenceError"].includes(error.name) ? error.name : "other", detail: hash(msg), comment: /was not printed/.test(msg) };
}
(async function main() {
  const inputs = JSON.parse(fs.readFileSync(0));
  const engine = require("./");
  const results = [];
  for (const { input, options } of inputs) {
    try {
      const first = await engine.format(input, { ...options });
      let second;
      try {
        second = hash(await engine.format(first, { ...options }));
      } catch (e) {
        second = failure(e);
      }
      results.push({ first: hash(first), second });
    } catch (error) {
      results.push(failure(error));
    }
  }
  process.stdout.write(JSON.stringify(results));
})().catch((e) => process.stdout.write(JSON.stringify({ startup: failure(e) })));
