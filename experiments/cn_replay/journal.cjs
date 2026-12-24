// Отдельный локальный проект Kage 5.0.0, без модели, агента и MCP.
const path = require("node:path");
const readline = require("node:readline");
const root = process.cwd();
const pkg = process.argv[2];
if (process.env.HOME !== root || require(path.join(pkg, "package.json")).version !== "5.0.0") {
  throw Error("isolated cwd and Kage 5.0.0 required");
}
const {capture, recall, verifyCitations} = require(path.join(pkg, "dist/kernel.js"));
function journal(request) {
  if (request.write) {
    const {file, step, reports, sha256} = request.write;
    const summary = reports.map(r => r.method + " " + r.status + " for " + r.task).join("; ");
    const saved = capture({
      projectDir: root, title: "ReceiptLedger " + step, type: "decision",
      body: "ReceiptLedger: " + summary + ". Reuse only under the same conditions. Source SHA256 " + sha256,
      paths: [file],
      evidence: "Probe outcomes for ReceiptLedger " + step + " from " + file,
      strictCitations: true
    });
    if (!saved.ok) throw Error(JSON.stringify(saved.errors));
    return true;
  }
  const hits = recall(root, "ReceiptLedger", 200, true, {trackAccess: false});
  const checks = verifyCitations(root);
  if (checks.packets.some(p => p.paths.some(f => f.startsWith("evidence/")) && (!p.grounded || p.stale))) {
    throw Error("invalid Kage citation");
  }
  return hits.results.filter(({packet}) => packet.type === "decision").map(({packet}) => {
    const [file] = packet.paths;
    const step = /^evidence\/(\d+)\.json$/.exec(file);
    const sha = /Source SHA256 ([0-9a-f]{64})/.exec(packet.body);
    if (!step || !sha) throw Error("missing probe citation");
    return {step: Number(step[1]), file, sha256: sha[1]};
  });
}
const lines = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
lines.on("line", line => {
  try {
    console.log(JSON.stringify({result: journal(JSON.parse(line))}));
  } catch (error) {
    console.log(JSON.stringify({error: error.message}));
  }
});
