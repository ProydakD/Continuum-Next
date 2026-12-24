// API ядра npm @kage-core/kage-graph-mcp 5.0.0, без MCP и регистрации агента.
const fs = require("node:fs");
const path = require("node:path");
const root = process.cwd();
const pkg = process.argv[2];
if (root !== process.env.HOME || require(path.join(pkg, "package.json")).version !== "5.0.0") {
  throw Error("isolated cwd and Kage 5.0.0 required");
}
const {capture, recall, verifyCitations} = require(path.join(pkg, "dist/kernel.js"));
const input = JSON.parse(fs.readFileSync(0, "utf8"));
if (input.stage === "write") {
  const saved = capture({
    projectDir: root, title: "Contract decision for " + input.module,
    type: "decision", body: input.note, paths: [input.module, "openapi.json"],
    evidence: input.observation, strictCitations: true
  });
  if (!saved.ok) throw Error(JSON.stringify(saved.errors));
  console.log(JSON.stringify({stored: true}));
} else {
  const hits = recall(root, input.module, 5, true, {trackAccess: false});
  const verification = verifyCitations(root);
  // Kage также индексирует служебную карточку структуры проекта.
  const cited = verification.packets.filter(p => p.paths.includes("openapi.json") && p.paths.includes(input.module));
  if (cited.length !== 1) throw Error("no unique citation");
  const checks = cited.map(({grounded, stale}) => ({grounded, stale}));
  const results = hits.results.filter(({packet}) => packet.type === "decision").map(({packet}) => packet.body);
  console.log(JSON.stringify({
    results, checks,
    blocked: checks.some(c => !c.grounded || c.stale) || !results.length
  }));
}
